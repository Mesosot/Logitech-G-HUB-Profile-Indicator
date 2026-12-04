"""Small Windows desktop overlay. Source run: python app.py"""
import argparse
import ctypes
from ctypes import wintypes
import json
import math
import os
import sys
from pathlib import Path
import queue
import threading
import time
import webbrowser
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox

from reader import Agent, DEFAULT_DB, read_catalog, sample
from app_info import APP_NAME, VERSION, OWNER, REPO_URL
import startup
import launcher
import updates
import update_install
import update_bootstrap

HOME = Path(os.environ.get('LOCALAPPDATA', '.')) / 'GHubIndicator'
CONFIG = HOME / 'config.json'
BG = '#202226'
COMPACT_SIZE = 46
COMPACT_DIMENSIONS = (200, 80)
EXPANDED_SIZE = (380, 122)
COLLAPSE_DELAY_MS = 10_000
PROFILE_CHANGE_DELAY_MS = 5_000
UPDATE_CHECK_INTERVAL_MS = 6*60*60*1000


def desktop_work_area(x, y):
    """Use the monitor containing the anchor, including monitors at negative coordinates."""
    class MonitorInfo(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                    ('work', wintypes.RECT), ('flags', wintypes.DWORD)]
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user.MonitorFromPoint.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    monitor = user.MonitorFromPoint(wintypes.POINT(round(x), round(y)), 2)
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    if not user.GetMonitorInfoW(monitor, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    return info.work.left, info.work.top, info.work.right, info.work.bottom


def load_config():
    try:
        value = json.loads(CONFIG.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


class Indicator:
    def __init__(self, args):
        self.args, self.config = args, load_config()
        self.events = queue.Queue(maxsize=32)
        self.update_events = queue.Queue()
        self.commands = queue.Queue()
        self.stop = threading.Event()
        self.tray = None
        self.previous = None
        self.current = None
        self.last_update = 0
        self.dpi_text = ''
        self.dpi_color = '#b5cade'
        self.update_release = None
        self.checking_updates = False
        self.installing_update = False
        self.update_check_job = None
        self.info_window = None
        self.info_update_button = None
        self.last_update_check = 0
        self.hidden = False
        self.drag = None
        self.drag_origin = None
        self.drag_moved = False
        self.ignore_release = False
        self.last_ghub_open = 0
        self.last_click = None
        self.double_click_seconds = 0.5
        self.expanded = False
        self.animating = False
        self.animation_job = None
        self.collapse_job = None
        self.collapse_delay_ms = COLLAPSE_DELAY_MS
        self.profile_change_pending = False
        self.pump_job = None
        self.glass_job = None
        self.glass_renderer = None
        self.glass_presenter = None
        self.glass_signature = None
        self.glass_art_key = None
        self.glass_artwork = None
        self.menu_open = False
        self.hover_locked = False
        self.island_size = COMPACT_DIMENSIONS
        self.next_display_check = time.monotonic()+2
        self.root = tk.Tk()
        self.update_status = tk.StringVar(master=self.root, value='Check GitHub for updates')
        self.root.withdraw()
        self.root.title(APP_NAME)
        from PIL import ImageTk
        from icons import render_g_icon
        # Keep the same identity in Windows previews/dialogs as in the notification area.
        self.window_icon = ImageTk.PhotoImage(render_g_icon(64), master=self.root)
        self.root.iconphoto(True, self.window_icon)
        self.root.configure(bg=BG)
        self.root.overrideredirect(not args.qa_window)
        self.root.attributes('-topmost', True)
        # Restore on the selected monitor; recover to the nearest monitor if it was removed.
        saved_anchor = (int(self.config.get('x', 40)), int(self.config.get('y', 80)))
        self.monitor_area = desktop_work_area(saved_anchor[0]+23, saved_anchor[1]+23)
        self.compact_anchor = self.visible_anchor(saved_anchor, self.monitor_area)
        # A missing/late monitor must not replace the user's remembered location.
        self.fallback_anchor = saved_anchor if self.compact_anchor != saved_anchor else None
        x, y = self.position_for_size(*COMPACT_DIMENSIONS)
        self.window_position = (x, y)
        self.root.geometry(f'{COMPACT_DIMENSIONS[0]}x{COMPACT_DIMENSIONS[1]}+{x}+{y}')
        self.frame = tk.Frame(self.root, bg=BG)
        self.frame.pack(fill='both', expand=True)
        self.heading = tk.Label(self.frame, text='G', fg='#32b9ef', bg=BG,
                                font=('Segoe UI', 15, 'bold'), anchor='center')
        self.button = tk.Label(self.frame, text='⋯', fg='#cbd0da', bg=BG, font=('Segoe UI', 18))
        self.button.place(x=337, y=3, width=30, height=28)
        self.info_button = tk.Label(self.frame, text='ⓘ', fg='#bed3e7', bg=BG,
                                    font=('Segoe UI', 12), cursor='hand2')
        self.update_button = tk.Label(self.frame, text='Update', fg='#5be1ff', bg=BG,
                                      font=('Segoe UI', 9, 'bold'), cursor='hand2')
        self.label = tk.Label(self.frame, text='Connecting…', fg='#f6f7fa', bg=BG,
                              font=('Segoe UI', 13, 'bold'), anchor='center', wraplength=336, justify='center')
        self.label.place(x=16, y=36, width=348, height=48)
        self.dpi_label = tk.Label(self.frame, text='', fg=self.dpi_color, bg=BG,
                                  font=('Segoe UI', 12, 'bold'))
        self.detail = tk.Label(self.frame, text='Reading directly from G HUB', fg='#a6aebb', bg=BG,
                               font=('Segoe UI', 9), anchor='center')
        self.detail.place(x=16, y=92, width=348)
        self.compact = tk.Frame(self.frame, bg=BG, cursor='hand2')
        self.compact_icon = tk.Label(self.compact, text='G', fg='#32b9ef', bg=BG,
                                     font=('Segoe UI', 15, 'bold'), cursor='hand2')
        self.compact_icon.place(relx=0.5, x=-COMPACT_SIZE//2, y=0,
                                width=COMPACT_SIZE, height=COMPACT_SIZE)
        self.caption_font = tkfont.Font(family='Segoe UI', size=9, weight='bold')
        self.compact_caption = tk.Label(self.compact, text='Connecting…', fg='#d7dce5', bg=BG,
                                        font=self.caption_font, cursor='hand2')
        self.compact_caption.place(relx=0.5, x=-COMPACT_DIMENSIONS[0]//2, y=48,
                                   width=COMPACT_DIMENSIONS[0], height=18)
        self.compact_dpi = tk.Label(self.compact, text='', fg=self.dpi_color, bg=BG,
                                    font=self.caption_font, cursor='hand2')
        self.compact.place(x=0, y=0, relwidth=1, relheight=1)
        self.compact.lift()
        self.layout_controls()
        self.notifications = tk.BooleanVar(value=bool(self.config.get('notifications', False)))
        self.tray_enabled = tk.BooleanVar(value=bool(self.config.get('tray', True)))
        self.auto_updates = tk.BooleanVar(value=bool(self.config.get('auto_updates', True)))
        try:
            startup_enabled = (startup.is_enabled() if getattr(args, 'startup', False)
                               else startup.refresh_registration(self.startup_command()))
        except (OSError, ValueError):
            startup_enabled = False
        self.startup_enabled = tk.BooleanVar(value=startup_enabled)
        self.menu = tk.Menu(self.root, tearoff=False)
        self.menu.add_command(label='Expand profile', command=self.expand)
        self.menu.add_command(label='Collapse now', command=self.collapse_from_menu)
        self.menu.add_command(label='Open Logitech G HUB', command=self.open_ghub)
        self.menu.bind('<Unmap>', self.menu_closed)
        self.menu.add_command(label='Show / hide overlay', command=self.toggle_overlay)
        self.menu.add_checkbutton(label='Notify when profile changes', variable=self.notifications, command=self.save)
        self.menu.add_checkbutton(label='Tray icon', variable=self.tray_enabled, command=self.toggle_tray)
        self.menu.add_checkbutton(label='Run at Windows startup', variable=self.startup_enabled, command=self.toggle_startup)
        self.menu.add_checkbutton(label='Check GitHub for updates automatically', variable=self.auto_updates,
                                  command=self.toggle_update_checks)
        self.menu.add_command(label='About / updates', command=self.about)
        self.menu.add_separator()
        self.menu.add_command(label='Connection details / limitations', command=self.connection_details)
        self.menu.add_command(label='Reset position', command=self.reset_position)
        self.menu.add_command(label='Quit', command=self.quit)
        for widget in (self.frame, self.heading, self.label, self.dpi_label, self.detail, self.compact,
                       self.compact_icon, self.compact_caption, self.compact_dpi):
            widget.bind('<ButtonPress-1>', self.start_drag)
            widget.bind('<B1-Motion>', self.move_drag)
            widget.bind('<ButtonRelease-1>', self.end_drag)
            widget.bind('<Double-Button-1>', self.double_click)
            widget.bind('<Button-3>', self.popup)
            widget.bind('<Enter>', self.hover_expand)
        self.button.bind('<Button-1>', self.popup)
        self.info_button.bind('<Button-1>', self.about)
        self.update_button.bind('<Button-1>', self.install_update)
        self.root.bind('<Escape>', lambda e: self.quit())
        self.root.bind('<Leave>', self.hover_leave)
        self.root.protocol('WM_DELETE_WINDOW', self.quit)
        self.root.update_idletasks()
        # Keep mouse clicks on this overlay from activating it and switching G HUB to Desktop.
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.GetParent.argtypes = [ctypes.c_void_p]
        user.GetParent.restype = ctypes.c_void_p
        user.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        hwnd = user.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        self.hwnd = hwnd
        self.user = user
        self.double_click_seconds = user.GetDoubleClickTime()/1000
        self.gdi = ctypes.WinDLL('gdi32', use_last_error=True)
        self.gdi.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        self.gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
        self.gdi.DeleteObject.argtypes = [ctypes.c_void_p]
        self.gdi.CombineRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        self.user.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
        if not args.qa_window:
            user.SetWindowLongW(hwnd, -20, user.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80)
            from glass import GlassRenderer, LayeredWindow
            self.glass_renderer = GlassRenderer()
            self.glass_presenter = LayeredWindow(hwnd)
            self.root.bind('<Configure>', lambda event: self.request_glass())
        self.root.deiconify()
        self.round_window(*self.island_size)
        self.toggle_tray(save=False)
        threading.Thread(target=self.worker, daemon=True).start()
        self.pump_job = self.root.after(100, self.pump)
        self.schedule_update_check(2500)
        if args.smoke_seconds:
            self.root.after(int(args.smoke_seconds*1000), self.quit)

    def emit(self, event):
        try:
            self.events.put_nowait(event)
        except queue.Full:
            pass

    def worker(self):
        agent = Agent(self.args.port)
        catalog, refreshed = {}, 0
        delay = 1
        try:
            while not self.stop.is_set():
                try:
                    if time.monotonic()-refreshed > 5:
                        try:
                            catalog = read_catalog(self.args.db)
                        except Exception:
                            catalog = {}  # Never use an old catalog as proof of active state.
                        refreshed = time.monotonic()
                    result = sample(agent, catalog)
                    self.emit(('profile', result, time.monotonic()))
                    delay = 1
                except Exception as exc:
                    self.emit(('error', type(exc).__name__ + ': ' + str(exc)[:180], time.monotonic()))
                    agent.close()
                    delay = min(5, delay+1)
                self.stop.wait(delay)
        finally:
            agent.close()

    def pump(self):
        if self.handle_update_events():
            return
        while True:
            try:
                command = self.commands.get_nowait()
            except queue.Empty:
                break
            if command == 'quit':
                self.quit()
                return
            if command == 'toggle':
                self.toggle_overlay()
            if command == 'menu':
                if self.hidden:
                    self.toggle_overlay()
                self.show_menu(self.root.winfo_pointerx(), self.root.winfo_pointery())
        while True:
            try:
                kind, value, stamp = self.events.get_nowait()
            except queue.Empty:
                break
            self.last_update = stamp
            if kind == 'error':
                self.current = None
                self.update_dpi(None)
                self.error = value
                self.label.config(text='Profile unavailable')
                self.heading.config(fg='#f2b66e')
                self.compact_icon.config(fg='#f2b66e')
                self.compact_caption.config(text='Unavailable', fg='#f2b66e')
                self.detail.config(text='Waiting for G HUB • retrying automatically')
                if self.tray:
                    self.tray.title = APP_NAME + ' — unavailable'
                continue
            self.current = value
            self.error = ''
            self.label.config(text=value['label'])
            self.update_dpi(value)
            self.heading.config(fg='#32b9ef')
            self.compact_icon.config(fg='#32b9ef')
            self.compact_caption.config(text=self.compact_text(value['label']), fg='#d7dce5')
            note = ('Onboard mode • software profile only' if value['onboard'] else
                    'No active device • software profile only' if not value['device_count'] else
                    'Live from G HUB • read-only')
            self.detail.config(text=note)
            if self.tray:
                suffix = ' · '+self.dpi_text if self.dpi_text else ''
                self.tray.title = (APP_NAME + ' — ' + value['label']+suffix)[:127]
            if self.previous is not None and self.previous != value['id']:
                self.show_profile_change()
                if self.notifications.get():
                    self.notify(value['label'])
            self.previous = value['id']
        if self.last_update and time.monotonic()-self.last_update > 7:
            self.current = None
            self.update_dpi(None)
            self.label.config(text='Profile unavailable')
            self.detail.config(text='Live response expired • retrying')
            self.compact_icon.config(fg='#f2b66e')
            self.compact_caption.config(text='Unavailable', fg='#f2b66e')
        self.check_display_position()
        self.request_glass()
        self.pump_job = self.root.after(100, self.pump)

    def schedule_update_check(self, delay=UPDATE_CHECK_INTERVAL_MS):
        if self.update_check_job:
            self.root.after_cancel(self.update_check_job)
            self.update_check_job = None
        if self.auto_updates.get() and not self.args.qa_window and not self.stop.is_set():
            self.update_check_job = self.root.after(delay, self.automatic_update_check)

    def automatic_update_check(self):
        self.update_check_job = None
        if self.auto_updates.get():
            self.check_updates()

    def toggle_update_checks(self):
        self.save()
        self.schedule_update_check(2500)

    def check_updates(self, manual=False):
        if self.checking_updates or self.installing_update:
            return
        if self.last_update_check and time.monotonic()-self.last_update_check < 60:
            self.refresh_update_controls()
            return
        self.checking_updates = True
        self.update_status.set('Checking GitHub…')
        self.refresh_update_controls()
        def check():
            try:
                release = updates.check_for_update(VERSION)
                self.update_events.put(('checked', release))
            except Exception as exc:
                self.update_events.put(('check_error', str(exc)))
        threading.Thread(target=check, daemon=True).start()

    def update_caption(self):
        return 'Updating…' if self.installing_update else 'Update' if self.update_release else ''

    def previous_update_result(self):
        try:
            result = update_install.consume_last_result()
        except (OSError, ValueError):
            return
        if result and result.get('status') != 'success':
            self.update_status.set(result.get('message', 'The update did not complete. Check GitHub and try again.'))
            self.about()

    def acknowledge_update(self, path, bootstrap=False):
        installer = update_bootstrap if bootstrap else update_install
        try:
            installer.mark_started(path)
        except Exception as exc:
            self.update_status.set('Update startup could not be verified. '+str(exc)[:160])
            return
        def result(attempt=0):
            try:
                record = installer.read_job_result(path)
            except (OSError, ValueError, update_install.InstallError):
                record = None
            if record:
                self.update_status.set(record.get('message', 'Update completed'))
                if record.get('status') != 'success':
                    self.about()
            elif attempt < 60 and not self.stop.is_set():
                self.root.after(500, lambda: result(attempt+1))
        result()

    def refresh_update_controls(self):
        self.update_button.config(text=self.update_caption() or 'Update')
        if self.info_update_button is not None:
            self.info_update_button.config(text=self.update_caption() or 'Update',
                state='normal' if self.update_release and not self.installing_update else 'disabled')
        if getattr(self, 'info_check_button', None) is not None:
            self.info_check_button.config(text='Checking…' if self.checking_updates else 'Check for updates',
                state='disabled' if self.checking_updates or self.installing_update else 'normal')
        self.layout_controls()
        self.request_glass()

    def install_update(self, event=None):
        if self.update_release is None or self.installing_update or self.checking_updates:
            return 'break'
        self.installing_update = True
        self.update_status.set('Downloading and verifying the update…')
        self.refresh_update_controls()
        release = self.update_release
        def stage():
            try:
                staged = updates.stage_update(release, cancel_event=self.stop)
                self.update_events.put(('staged', staged))
            except Exception as exc:
                self.update_events.put(('stage_error', str(exc)))
        threading.Thread(target=stage, daemon=True).start()
        return 'break'

    def handle_update_events(self):
        while True:
            try:
                kind, value = self.update_events.get_nowait()
            except queue.Empty:
                return False
            if kind == 'checked':
                self.checking_updates = False
                self.last_update_check = time.monotonic()
                self.update_release = value
                self.update_status.set('Update '+value.version+' is available' if value else "You're up to date")
                self.schedule_update_check()
            elif kind == 'check_error':
                self.checking_updates = False
                self.update_release = None
                self.update_status.set('Could not check for updates. '+value[:160])
                self.schedule_update_check()
            elif kind == 'stage_error':
                self.installing_update = False
                self.update_status.set('Update could not be downloaded. '+value[:160])
            elif kind == 'staged':
                self.update_status.set('Installing update and restarting…')
                def prepare(staged=value):
                    try:
                        db = self.args.db if self.args.db != DEFAULT_DB else None
                        if getattr(sys, 'frozen', False):
                            job = update_install.begin_install(staged.exe_path, staged.exe_sha256,
                                                               port=self.args.port, db=db)
                        else:
                            job = update_bootstrap.begin_install(staged.exe_path, staged.exe_sha256,
                                source_script=Path(__file__).resolve(), current_version=VERSION,
                                port=self.args.port, db=db)
                        self.update_events.put(('installer_ready', job))
                    except Exception as exc:
                        self.update_events.put(('install_error', str(exc)))
                threading.Thread(target=prepare, daemon=True).start()
            elif kind == 'install_error':
                self.installing_update = False
                self.update_status.set('Could not install the update. '+value[:160])
                messagebox.showerror('Update', value, parent=self.root)
            elif kind == 'installer_ready':
                self.quit()
                return True
            self.refresh_update_controls()

    def notify(self, text):
        if self.tray:
            try:
                self.tray.notify(text, APP_NAME)
                return
            except Exception:
                pass
        # Also works without a tray; no focus is requested.
        toast = tk.Toplevel(self.root)
        toast.overrideredirect(True)
        toast.attributes('-topmost', True)
        toast.configure(bg=BG)
        tk.Label(toast, text=APP_NAME + '\n' + text, font=('Segoe UI', 11),
                 fg='white', bg=BG, padx=20, pady=14, wraplength=320).pack()
        toast.geometry(f'+{max(0,self.root.winfo_screenwidth()-380)}+60')
        toast.after(2800, toast.destroy)

    def compact_text(self, label):
        suffix = self.compact_dpi.cget('text')
        reserved = self.caption_font.measure(suffix)+6 if suffix else 0
        available = COMPACT_DIMENSIONS[0]-10-reserved
        if self.caption_font.measure(label) <= available:
            return label
        text = label
        while text and self.caption_font.measure(text+'…') > available:
            text = text[:-1]
        return text+'…'

    def update_dpi(self, value):
        dpi = value.get('dpi') if value else None
        color = dpi.get('color') if isinstance(dpi, dict) else None
        if (not isinstance(color, str) or len(color) != 7 or not color.startswith('#') or
                any(c not in '0123456789abcdefABCDEF' for c in color[1:])):
            color = '#b5cade'
        if isinstance(dpi, dict) and type(dpi.get('value')) is int and dpi['value'] > 0:
            self.dpi_text = str(dpi['value'])+' DPI'
        elif value and 'dpi' in value and value.get('dpi_status') != 'no_mouse':
            self.dpi_text = 'DPI —'
        else:
            self.dpi_text = ''
        self.dpi_color = color
        self.dpi_label.config(text=self.dpi_text, fg=color)
        self.compact_dpi.config(text=self.dpi_text.removesuffix(' DPI'), fg=color)
        self.layout_controls()

    def show_profile_change(self):
        # Keep tray-hidden windows hidden; show only the latest name on restore.
        if self.hidden:
            return
        if self.menu_open or self.drag or self.info_window is not None:
            self.profile_change_pending = True
            return
        self.profile_change_pending = False
        if not self.expanded:
            self.animate_island(True)
        self.schedule_collapse(PROFILE_CHANGE_DELAY_MS)

    def toggle_tray(self, save=True):
        if self.tray_enabled.get() and self.tray is None:
            try:
                from win_tray import Tray
                self.tray = Tray(self.commands)
                self.tray.run_detached()
            except Exception:
                self.tray = None
                self.tray_enabled.set(False)
        elif not self.tray_enabled.get() and self.tray:
            self.tray.stop()
            self.tray = None
            if self.hidden:
                self.toggle_overlay()
        if save:
            self.save()

    def toggle_overlay(self):
        if not self.tray and not self.hidden:
            messagebox.showinfo('Tray icon needed', 'Enable the tray icon before hiding the overlay.', parent=self.root)
            return
        self.hidden = not self.hidden
        if self.hidden:
            self.root.withdraw()
        else:
            self.root.deiconify()
            if self.expanded:
                self.schedule_collapse()

    def popup(self, event):
        self.show_menu(event.x_root, event.y_root)

    def show_menu(self, x, y):
        try:
            self.startup_enabled.set(startup.refresh_registration(self.startup_command()))
        except (OSError, ValueError):
            pass
        self.menu_open = True
        if self.collapse_job:
            self.root.after_cancel(self.collapse_job)
            self.collapse_job = None
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def menu_closed(self, event=None):
        self.menu_open = False
        if self.info_window is not None:
            return
        if self.profile_change_pending:
            self.show_profile_change()
        elif self.expanded:
            self.schedule_collapse()

    def collapse_from_menu(self):
        self.profile_change_pending = False
        self.menu_open = False
        self.collapse()

    def round_window(self, width, height):
        if self.glass_renderer is not None:
            self.request_glass()
            return
        if self.args.qa_window:
            return
        if (width, height) == COMPACT_DIMENSIONS:
            left = (width-COMPACT_SIZE)//2
            region = self.gdi.CreateRoundRectRgn(left, 0, left+COMPACT_SIZE+1, COMPACT_SIZE+1,
                                                 COMPACT_SIZE, COMPACT_SIZE)
            caption = self.gdi.CreateRoundRectRgn(0, 48, width+1, height+1, 12, 12)
            if region and caption:
                self.gdi.CombineRgn(region, region, caption, 2)
            if caption:
                self.gdi.DeleteObject(caption)
        else:
            radius = min(height, 48)
            region = self.gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius, radius)
        if region and not self.user.SetWindowRgn(self.hwnd, region, True):
            self.gdi.DeleteObject(region)

    def request_glass(self):
        if self.glass_renderer is not None and self.glass_job is None and not self.stop.is_set():
            self.glass_job = self.root.after_idle(self.draw_glass)

    def draw_glass(self):
        self.glass_job = None
        if self.hidden or self.stop.is_set():
            return
        width, height = self.island_size
        progress = max(0, min(1, (width-COMPACT_DIMENSIONS[0])/(EXPANDED_SIZE[0]-COMPACT_DIMENSIONS[0])))
        label = self.label.cget('text')
        detail = self.detail.cget('text')
        dpi_color = tuple(int(self.dpi_color[i:i+2], 16) for i in (1, 3, 5))
        accent = (73, 210, 255) if self.compact_icon.cget('fg') == '#32b9ef' else (255, 184, 112)
        x, y = self.window_position
        center = self.glyph_position()
        mode = self.visual_layout()['mode']
        update_text = self.update_caption()
        signature = (width, height, label, detail, accent, self.dpi_text, dpi_color, update_text, center, mode, x, y)
        if signature == self.glass_signature:
            return
        art_key = (width, height, label, detail, accent, self.dpi_text, dpi_color, update_text, center, mode)
        if art_key != self.glass_art_key:
            self.glass_artwork = self.glass_renderer.render(width, height, progress, label, detail,
                                                           accent, circle_center=center, layout_mode=mode,
                                                           dpi_text=self.dpi_text, dpi_color=dpi_color,
                                                           update_text=update_text)
            self.glass_art_key = art_key
        self.glass_presenter.present(self.glass_artwork, x, y)
        self.glass_signature = signature

    def hover_expand(self, event=None):
        if not self.expanded and not self.animating and not self.drag and not self.hover_locked:
            self.expand()

    def hover_leave(self, event=None):
        px, py = self.root.winfo_pointerxy()
        x, y = self.window_position
        width, height = self.island_size
        if not (x <= px < x+width and y <= py < y+height):
            self.hover_locked = False

    def schedule_collapse(self, delay_ms=None):
        if delay_ms is not None:
            self.collapse_delay_ms = delay_ms
        if self.collapse_job:
            self.root.after_cancel(self.collapse_job)
        self.collapse_job = self.root.after(self.collapse_delay_ms, self.collapse)

    def expand(self):
        self.profile_change_pending = False
        if not self.expanded:
            self.animate_island(True)
        self.schedule_collapse(COLLAPSE_DELAY_MS)

    def collapse(self):
        if self.collapse_job:
            self.root.after_cancel(self.collapse_job)
        self.collapse_job = None
        if self.menu_open or self.drag:
            self.schedule_collapse()
            return
        if self.info_window is not None:
            return
        if self.expanded:
            self.hover_locked = True
            self.animate_island(False)

    def animate_island(self, expanding):
        if self.animation_job:
            self.root.after_cancel(self.animation_job)
        self.expanded = expanding
        self.animating = True
        start_w, start_h = self.island_size
        end_w, end_h = EXPANDED_SIZE if expanding else COMPACT_DIMENSIONS
        # Layout always comes from the user's saved compact anchor, never a pending
        # Tk geometry update or the temporarily clamped expanded window position.
        began = time.monotonic()
        self.compact.lift()

        def frame():
            progress = min(1.0, (time.monotonic()-began)/0.36)
            # Critically damped motion: soft acceleration and settling, without jitter or overshoot.
            eased = (1-(1+8*progress)*math.exp(-8*progress))/(1-9*math.exp(-8))
            width = round(start_w+(end_w-start_w)*eased)
            height = round(start_h+(end_h-start_h)*eased)
            x, y = self.position_for_size(width, height)
            self.island_size = (width, height)
            self.window_position = (x, y)
            self.layout_controls()
            self.root.geometry(f'{width}x{height}+{x}+{y}')
            self.round_window(width, height)
            if expanding and progress > 0.65:
                self.compact.place_forget()
            if progress < 1:
                self.animation_job = self.root.after(15, frame)
            else:
                self.animation_job = None
                self.animating = False
                self.layout_controls()
                if not expanding:
                    self.compact.place(x=0, y=0, relwidth=1, relheight=1)
                    self.compact.lift()
                    self.root.after_idle(self.hover_leave)
                self.save()

        if not expanding:
            self.compact.place(x=0, y=0, relwidth=1, relheight=1)
        frame()

    def reset_position(self):
        if self.animation_job:
            self.root.after_cancel(self.animation_job)
            self.animation_job = None
            self.animating = False
        width, height = EXPANDED_SIZE if self.expanded else COMPACT_DIMENSIONS
        self.island_size = (width, height)
        self.compact_anchor = (40, 80)
        self.fallback_anchor = None
        x, y = self.position_for_size(width, height)
        self.window_position = (x, y)
        self.layout_controls()
        self.root.geometry(f'{width}x{height}+{x}+{y}')
        self.round_window(width, height)
        self.save()

    def toggle_startup(self):
        enabled = self.startup_enabled.get()
        try:
            startup.set_enabled(enabled, self.startup_command())
            self.startup_enabled.set(startup.is_enabled())
        except (OSError, ValueError) as exc:
            self.startup_enabled.set(not enabled)
            messagebox.showerror('Windows startup', 'Could not update Windows startup:\n' + str(exc), parent=self.root)

    def startup_command(self):
        db = self.args.db if self.args.db != DEFAULT_DB else None
        return startup.launch_command(self.args.port, db)

    def start_drag(self, event):
        self.ignore_release = False
        if self.last_click is not None:
            stamp, x, y = self.last_click
            if (time.monotonic()-stamp <= self.double_click_seconds and
                    max(abs(event.x_root-x), abs(event.y_root-y)) <= 4):
                # The morph can move a different Tk child beneath the same screen
                # point; recognise the gesture across those child windows too.
                return self.double_click(event)
        if self.animation_job:
            self.root.after_cancel(self.animation_job)
            self.animation_job = None
            self.animating = False
        self.drag = (event.x_root-self.window_position[0], event.y_root-self.window_position[1])
        self.drag_origin = (event.x_root, event.y_root)
        self.drag_moved = False

    def move_drag(self, event):
        if self.drag:
            if self.drag_origin and max(abs(event.x_root-self.drag_origin[0]), abs(event.y_root-self.drag_origin[1])) > 4:
                self.drag_moved = True
            if not self.drag_moved:
                return
            x, y = event.x_root-self.drag[0], event.y_root-self.drag[1]
            old_x, old_y = self.window_position
            # Translate the glyph's anchor, preserving its offset even when the panel
            # has been clamped at a monitor edge or an animation was interrupted.
            ax, ay = self.compact_anchor
            self.compact_anchor = (ax+x-old_x, ay+y-old_y)
            self.fallback_anchor = None
            self.window_position = (x, y)
            self.root.geometry(f'+{x}+{y}')
            self.request_glass()

    def end_drag(self, event):
        if self.ignore_release:
            self.ignore_release = False
            return
        moved = self.drag_moved
        self.last_click = (None if moved else
                           (time.monotonic(), event.x_root, event.y_root))
        self.drag = None
        self.drag_origin = None
        # Settle an animation interrupted by dragging before the next transition.
        target = EXPANDED_SIZE if self.expanded else COMPACT_DIMENSIONS
        if self.island_size != target:
            self.animate_island(self.expanded)
        if self.profile_change_pending:
            self.show_profile_change()
        elif not moved:
            self.expand()
        elif self.expanded:
            self.schedule_collapse()
        self.save()

    def double_click(self, event):
        # A completed drag is never an instruction to open a different application.
        if self.drag_moved:
            self.start_drag(event)
            return 'break'
        self.last_click = None
        self.drag = None
        self.drag_origin = None
        self.ignore_release = True
        self.open_ghub()
        return 'break'

    def open_ghub(self):
        now = time.monotonic()
        if now-self.last_ghub_open < 1:
            return
        self.last_ghub_open = now
        try:
            launcher.open_ghub()
        except (launcher.LaunchError, OSError, ValueError) as exc:
            messagebox.showerror('Open Logitech G HUB', str(exc), parent=self.root)

    def save(self):
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            anchor = self.fallback_anchor or self.compact_anchor
            value = {'x': anchor[0], 'y': anchor[1],
                     'notifications': self.notifications.get(), 'tray': self.tray_enabled.get(),
                     'auto_updates': self.auto_updates.get()}
            temp = CONFIG.with_suffix('.tmp')
            temp.write_text(json.dumps(value), encoding='utf-8')
            temp.replace(CONFIG)
        except OSError:
            pass

    @staticmethod
    def visible_anchor(anchor, area):
        left, top, right, bottom = area
        ax, ay = anchor
        return (max(left, min(ax, right-COMPACT_SIZE)),
                max(top, min(ay, bottom-COMPACT_SIZE)))

    def check_display_position(self, force=False):
        now = time.monotonic()
        if not force and now < self.next_display_check:
            return
        self.next_display_check = now+2
        if self.drag or self.menu_open or self.animating:
            return
        preferred = self.fallback_anchor or self.compact_anchor
        try:
            area = desktop_work_area(preferred[0]+23, preferred[1]+23)
        except OSError:
            return  # Keep the current placement until Windows reports a monitor again.
        if area == self.monitor_area:
            return
        self.monitor_area = area
        self.compact_anchor = self.visible_anchor(preferred, area)
        self.fallback_anchor = preferred if self.compact_anchor != preferred else None
        width, height = self.island_size
        x, y = self.position_for_size(width, height, work_area=area)
        self.window_position = (x, y)
        self.layout_controls(work_area=area)
        self.root.geometry(f'{width}x{height}+{x}+{y}')
        self.round_window(width, height)

    def position_for_size(self, width, height, work_area=None):
        circle_x, top = self.compact_anchor
        left, monitor_top, right, bottom = (work_area if work_area is not None else
            desktop_work_area(circle_x+COMPACT_SIZE/2, top+COMPACT_SIZE/2))
        x = round(circle_x+COMPACT_SIZE/2-width/2)
        return (max(left, min(x, right-width)),
                max(monitor_top, min(top, bottom-height)))

    def glyph_position(self):
        """Local coordinates of the user's fixed screen-space G center."""
        ax, ay = self.compact_anchor
        x, y = self.window_position
        return ax+COMPACT_SIZE//2-x, ay+COMPACT_SIZE//2-y

    def layout_controls(self, work_area=None):
        """Keep Tk hit targets aligned with the layered artwork, including at edges."""
        width, height = self.island_size
        gx, gy = self.glyph_position()
        layout = self.visual_layout(work_area=work_area)
        menu_x, menu_y = layout['menu']
        caption_x, caption_y = layout['caption']
        half = layout['caption_half']
        self.heading.place(x=gx-23, y=gy-23, width=46, height=46)
        self.compact_icon.place(relx=0, x=gx-23, y=gy-23, width=46, height=46)
        suffix = self.compact_dpi.cget('text')
        dpi_width = self.caption_font.measure(suffix)+6 if suffix else 0
        self.compact_caption.place(relx=0, x=caption_x-half, y=caption_y-12,
                                   width=2*half-dpi_width, height=24)
        if suffix:
            self.compact_dpi.place(x=caption_x+half-dpi_width, y=caption_y-12, width=dpi_width, height=24)
        else:
            self.compact_dpi.place_forget()
        self.button.place(x=menu_x-15, y=menu_y-13, width=30, height=28)
        if self.expanded:
            ix, iy = layout['info']
            self.info_button.place(x=ix-11, y=iy-11, width=22, height=22)
        else:
            self.info_button.place_forget()
        if self.expanded and not self.animating and self.update_caption():
            ux, uy = layout['update']
            self.update_button.place(x=ux-38, y=uy-11, width=76, height=22)
        else:
            self.update_button.place_forget()
        text_left = layout['text_center']-layout['text_width']/2
        self.label.place(x=text_left, y=layout['title_y']-3, width=layout['text_width'],
                         height=22*layout['max_lines'])
        self.label.config(wraplength=max(1, layout['text_width']))
        if self.dpi_text:
            self.dpi_label.place(x=text_left, y=layout['title_y']+22*(layout['max_lines']-1),
                                 width=layout['text_width'], height=22)
        else:
            self.dpi_label.place_forget()
        self.detail.place(x=text_left, y=layout['detail_y']-3, width=layout['text_width'])

    def visual_layout(self, work_area=None):
        from glass import island_layout
        # Select the final expanded arrangement before the animation starts, so text
        # fades into a stable layout instead of jumping as the window grows.
        x, y = self.position_for_size(*EXPANDED_SIZE, work_area=work_area)
        ax, ay = self.compact_anchor
        mode = island_layout(*EXPANDED_SIZE, (ax+23-x, ay+23-y))['mode']
        return island_layout(*self.island_size, self.glyph_position(), mode=mode)

    def about(self, event=None):
        if self.info_window is not None:
            self.info_window.lift()
            return 'break'
        window = tk.Toplevel(self.root)
        self.info_window = window
        window.title('About / updates')
        window.configure(bg='#111c2b')
        window.attributes('-topmost', True)
        window.resizable(False, False)
        frame = tk.Frame(window, bg='#111c2b', padx=24, pady=20)
        frame.pack(fill='both', expand=True)
        def label(text, size=10, color='#d7e5f4', bold=False):
            item = tk.Label(frame, text=text, bg='#111c2b', fg=color,
                font=('Segoe UI', size, 'bold' if bold else 'normal'), wraplength=398, justify='left', anchor='w')
            item.pack(fill='x', pady=4)
            return item
        label(APP_NAME, 14, '#5bd9ff', True)
        label('Version '+VERSION+'  •  Created by '+OWNER)
        link = label('GitHub repository ↗', 11, '#5bd9ff')
        link.config(cursor='hand2')
        link.bind('<Button-1>', lambda e: webbrowser.open(REPO_URL))
        label('Live profile and DPI from Logitech G HUB.\nDouble-click the indicator to open G HUB.')
        tk.Frame(frame, height=1, bg='#344354').pack(fill='x', pady=12)
        tk.Label(frame, textvariable=self.update_status, bg='#111c2b', fg='#d7e5f4',
                 font=('Segoe UI', 10), wraplength=398, justify='left', anchor='w').pack(fill='x', pady=6)
        row = tk.Frame(frame, bg='#111c2b')
        row.pack(fill='x', pady=8)
        self.info_check_button = tk.Button(row, text='Check for updates',
            command=lambda: self.check_updates(manual=True), padx=10, pady=4)
        self.info_check_button.pack(side='left')
        self.info_update_button = tk.Button(row, text='Update', command=self.install_update, padx=10, pady=4)
        self.info_update_button.pack(side='left', padx=10)
        tk.Checkbutton(frame, text='Check GitHub automatically', variable=self.auto_updates,
            command=self.toggle_update_checks, bg='#111c2b', fg='#d7e5f4', selectcolor='#20334a',
            activebackground='#111c2b', activeforeground='#d7e5f4', font=('Segoe UI', 10)).pack(anchor='w', pady=4)
        label('Updates are installed only when you press Update.', 9, '#a7bbcf')
        tk.Button(frame, text='Connection details', command=self.connection_details).pack(anchor='w', pady=8)
        window.protocol('WM_DELETE_WINDOW', self.close_info)
        window.bind('<Escape>', lambda e: self.close_info())
        window.update_idletasks()
        width, height = max(446, window.winfo_reqwidth()), window.winfo_reqheight()
        ax, ay = self.compact_anchor
        left, top, right, bottom = desktop_work_area(ax+23, ay+23)
        x = max(left, min(ax+23-width//2, right-width))
        y = max(top, min(ay+40, bottom-height))
        window.geometry(f'{width}x{height}+{x}+{y}')
        self.refresh_update_controls()
        return 'break'

    def close_info(self):
        if self.info_window is None:
            return
        window = self.info_window
        self.info_window = None
        self.info_update_button = None
        self.info_check_button = None
        window.destroy()
        self.menu_closed()

    def connection_details(self):
        value = self.current
        text = (APP_NAME + ' ' + VERSION + '\n\nSource: G HUB agent, GET /profile/effective\n'
                'Transport: loopback WebSocket, port ' + str(self.args.port) + '\n'
                'Application names: read-only settings.db catalog\n\n'
                'This is a verified private interface, not an officially supported Logitech API. '
                'Updates can break it. No foreground-app prediction is used.\n\n'
                'Reports G HUB software state, not proof of the settings applied by a physical device. '
                'Onboard profiles, device-specific overrides and G-Shift are not displayed. '
                'Exclusive fullscreen games may cover the overlay.\n\n')
        if value:
            text += 'Reported profile: ' + value['label'] + '\nID: ' + value['id']
            dpi = value.get('dpi')
            if dpi:
                text += ('\nReported sensitivity: '+str(dpi['value'])+' DPI\nMouse: '+
                         dpi.get('device_name', 'Mouse')+'\nDPI is G HUB software state, not a sensor measurement.')
            elif 'dpi' in value:
                reason = {'no_mouse': 'No active mouse', 'multiple_mice': 'More than one active mouse',
                          'onboard': 'Mouse is using onboard memory',
                          'unavailable': 'G HUB did not report a usable sensitivity value'}
                text += '\nDPI unavailable: '+reason.get(value.get('dpi_status'), 'Unsupported sensitivity configuration')
            if value['onboard']:
                text += '\nOnboard devices: ' + ', '.join(value['onboard'])
        else:
            text += 'Last error: ' + getattr(self, 'error', 'Waiting for response')
        messagebox.showinfo(APP_NAME, text, parent=self.root)

    def quit(self):
        for job in (self.animation_job, self.collapse_job, self.pump_job, self.glass_job, self.update_check_job):
            if job:
                self.root.after_cancel(job)
        self.save()
        self.stop.set()
        if self.tray:
            self.tray.stop()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=APP_NAME + ': read the live profile directly from G HUB.')
    parser.add_argument('--version', action='version', version=APP_NAME + ' ' + VERSION)
    parser.add_argument('--port', type=int, default=9010)
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    parser.add_argument('--diagnose', type=Path, help='Write a minimal local live-read report and exit')
    parser.add_argument('--smoke-seconds', type=float, default=0, help=argparse.SUPPRESS)
    parser.add_argument('--qa-window', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--startup', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--apply-update', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--update-ready', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--bootstrap-update', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--bootstrap-ready', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.apply_update:
        raise SystemExit(update_install.apply_update(args.apply_update))
    if args.bootstrap_update:
        raise SystemExit(update_bootstrap.apply_update(args.bootstrap_update))
    if not 1 <= args.port <= 65535:
        parser.error('Port must be between 1 and 65535')
    if args.diagnose:
        agent = Agent(args.port)
        try:
            value = sample(agent, read_catalog(args.db))
            value.update(source='G HUB agent /profile/effective', read_only=True)
            args.diagnose.write_text(json.dumps(value, indent=2), encoding='utf-8')
        except Exception as exc:
            args.diagnose.write_text(json.dumps({'error': str(exc)}), encoding='utf-8')
            raise SystemExit(1)
        finally:
            agent.close()
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    # One overlay per Windows session. Keep the handle alive until exit.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, 'Local\\GHubIndicatorOverlayV1')
    if not handle:
        raise OSError(ctypes.get_last_error(), 'Could not create app mutex')
    if ctypes.get_last_error() == 183:
        ctypes.windll.user32.MessageBoxW(None, 'The indicator is already running. Check its tray icon.', APP_NAME, 0)
        return
    try:
        ui = Indicator(args)
        if args.update_ready:
            ui.root.after(250, lambda: ui.acknowledge_update(args.update_ready))
        elif args.bootstrap_ready:
            ui.root.after(250, lambda: ui.acknowledge_update(args.bootstrap_ready, bootstrap=True))
        elif not args.qa_window:
            ui.root.after(1200, ui.previous_update_result)
        ui.root.mainloop()
    finally:
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle(handle)


if __name__ == '__main__':
    main()
