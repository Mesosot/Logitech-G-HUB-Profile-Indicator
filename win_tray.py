"""Native Windows notification-area icon, using the shared glass G artwork."""
import ctypes as c
from ctypes import wintypes as w
import threading
from app_info import APP_NAME
from icons import create_g_hicon, destroy_hicon

LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASS(c.Structure):
    _fields_ = [('style', w.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', c.c_int),
                ('cbWndExtra', c.c_int), ('hInstance', w.HINSTANCE), ('hIcon', w.HICON),
                ('hCursor', w.HANDLE), ('hbrBackground', w.HBRUSH),
                ('lpszMenuName', w.LPCWSTR), ('lpszClassName', w.LPCWSTR)]


class NOTIFYICONDATA(c.Structure):
    _fields_ = [('cbSize', w.DWORD), ('hWnd', w.HWND), ('uID', w.UINT),
                ('uFlags', w.UINT), ('uCallbackMessage', w.UINT), ('hIcon', w.HICON),
                ('szTip', w.WCHAR*128), ('dwState', w.DWORD), ('dwStateMask', w.DWORD),
                ('szInfo', w.WCHAR*256), ('uTimeoutOrVersion', w.UINT),
                ('szInfoTitle', w.WCHAR*64), ('dwInfoFlags', w.DWORD),
                ('guidItem', c.c_byte*16), ('hBalloonIcon', w.HICON)]


class Tray:
    def __init__(self, commands):
        self.commands = commands
        self.hwnd = None
        self.hicon = None
        self.data = None
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.thread = None
        self.start_lock = threading.Lock()
        self.error = None
        self.lock = threading.Lock()
        self.user = c.WinDLL('user32', use_last_error=True)
        self.shell = c.WinDLL('shell32', use_last_error=True)
        self.kernel = c.WinDLL('kernel32', use_last_error=True)
        self.user.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.user.DefWindowProcW.restype = LRESULT
        self.user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
            c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p]
        self.user.CreateWindowExW.restype = w.HWND
        self.user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.user.DestroyWindow.argtypes = [w.HWND]
        self.user.RegisterClassW.argtypes = [c.POINTER(WNDCLASS)]
        self.user.RegisterWindowMessageW.argtypes = [w.LPCWSTR]
        self.user.UnregisterClassW.argtypes = [w.LPCWSTR, w.HINSTANCE]
        self.user.GetMessageW.argtypes = [c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        self.user.TranslateMessage.argtypes = [c.POINTER(w.MSG)]
        self.user.DispatchMessageW.argtypes = [c.POINTER(w.MSG)]
        self.user.DispatchMessageW.restype = LRESULT
        self.shell.Shell_NotifyIconW.argtypes = [w.DWORD, c.POINTER(NOTIFYICONDATA)]
        self.kernel.GetModuleHandleW.argtypes = [w.LPCWSTR]
        self.kernel.GetModuleHandleW.restype = w.HMODULE
        self.callback = WNDPROC(self._proc)

    def run_detached(self):
        with self.start_lock:
            if self.thread is not None or self.stopping.is_set():
                raise RuntimeError('Tray instances can only be started once')
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        started = self.ready.wait(2)
        if not started or self.error or self.stopping.is_set():
            self.stop()
            self.thread.join(timeout=2)
            raise RuntimeError(self.error or ('Tray startup cancelled' if started
                                             else 'Tray startup timed out'))

    def _proc(self, hwnd, message, wp, lp):
        if message == 0x8001:
            if lp == 0x203:  # WM_LBUTTONDBLCLK
                self.commands.put('toggle')
            elif lp == 0x205:  # WM_RBUTTONUP
                self.commands.put('menu')
            return 0
        if message == getattr(self, 'taskbar_created', -1):
            with self.lock:
                if self.data is not None and self.hicon:
                    self.shell.Shell_NotifyIconW(0, c.byref(self.data))
            return 0
        if message == 0x10:
            self.user.DestroyWindow(hwnd)
            return 0
        if message == 2:
            with self.lock:
                if self.data is not None:
                    self.shell.Shell_NotifyIconW(2, c.byref(self.data))
                self.hwnd = None
            self.user.PostQuitMessage(0)
            return 0
        return self.user.DefWindowProcW(hwnd, message, wp, lp)

    def _run(self):
        name = 'GHubIndicatorTray' + str(id(self))
        instance = None
        registered = False
        try:
            instance = self.kernel.GetModuleHandleW(None)
            if not instance:
                raise c.WinError(c.get_last_error())
            self.taskbar_created = self.user.RegisterWindowMessageW('TaskbarCreated')
            if not self.taskbar_created:
                raise c.WinError(c.get_last_error())
            wc = WNDCLASS()
            wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self.callback, instance, name
            if not self.user.RegisterClassW(c.byref(wc)):
                raise OSError(c.get_last_error(), 'Tray class registration failed')
            registered = True
            self.hwnd = self.user.CreateWindowExW(0, name, name, 0, 0, 0, 0, 0,
                                                   None, None, instance, None)
            if not self.hwnd:
                raise OSError(c.get_last_error(), 'Tray window creation failed')
            self.data = NOTIFYICONDATA()
            self.data.cbSize = c.sizeof(self.data)
            self.data.hWnd, self.data.uID = self.hwnd, 1
            self.data.uFlags, self.data.uCallbackMessage = 7, 0x8001
            self.hicon = create_g_hicon(max(16, self.user.GetSystemMetrics(49)))
            self.data.hIcon = self.hicon
            self.data.szTip = APP_NAME
            # stop() can arrive while the worker is creating the window or icon.
            if self.stopping.is_set():
                return
            if not self.shell.Shell_NotifyIconW(0, c.byref(self.data)):
                raise OSError('Could not add notification-area icon')
            self.ready.set()
            msg = w.MSG()
            while self.user.GetMessageW(c.byref(msg), None, 0, 0) > 0:
                self.user.TranslateMessage(c.byref(msg))
                self.user.DispatchMessageW(c.byref(msg))
        except Exception as exc:
            self.error = str(exc)
        finally:
            if self.hwnd:
                # Also clean up if startup failed after creating the hidden tray window.
                self.user.DestroyWindow(self.hwnd)
            with self.lock:
                if self.hicon:
                    destroy_hicon(self.hicon)
                    self.hicon = None
            self.hwnd = None
            if registered:
                self.user.UnregisterClassW(name, instance)
            # Failed startup is reported only after releasing its native resources.
            self.ready.set()

    @property
    def title(self):
        with self.lock:
            return self.data.szTip if self.data is not None else APP_NAME

    @title.setter
    def title(self, text):
        with self.lock:
            if not self.hwnd or not self.hicon or self.stopping.is_set():
                return
            self.data.szTip = text[:127]
            self.data.uFlags = 7
            self.shell.Shell_NotifyIconW(1, c.byref(self.data))

    def notify(self, text, title):
        with self.lock:
            if not self.hwnd or not self.hicon or self.stopping.is_set():
                raise OSError('Tray notification unavailable')
            self.data.szInfo, self.data.szInfoTitle = text[:255], title[:63]
            self.data.dwInfoFlags, self.data.uFlags = 1, 0x10
            ok = self.shell.Shell_NotifyIconW(1, c.byref(self.data))
            self.data.uFlags = 7
            if not ok:
                raise OSError('Tray notification unavailable')

    def stop(self):
        self.stopping.set()
        with self.lock:
            hwnd = self.hwnd
            if hwnd:
                self.user.PostMessageW(hwnd, 0x10, 0, 0)
