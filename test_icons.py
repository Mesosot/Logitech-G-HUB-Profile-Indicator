import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from icons import create_g_hicon, destroy_hicon, render_g_icon, write_ico
from win_tray import NOTIFYICONDATA, Tray


class IconTests(unittest.TestCase):
    def test_small_icons_have_transparent_corners_and_cyan_letter(self):
        for size in (16, 20, 32, 64):
            with self.subTest(size=size):
                icon = render_g_icon(size)
                self.assertEqual(icon.mode, 'RGBA')
                self.assertEqual(icon.size, (size, size))
                self.assertEqual(icon.getpixel((0, 0))[3], 0)
                cyan = [(r, g, b, a) for r, g, b, a in icon.getdata()
                        if b > 180 and g > 150 and r < 120 and a > 200]
                self.assertGreater(len(cyan), size)

    def test_ico_contains_taskbar_and_explorer_sizes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ghub.ico'
            write_ico(path)
            with Image.open(path) as icon:
                self.assertEqual(icon.ico.sizes(),
                    {(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)})

    def test_native_icon_create_destroy_does_not_leak_gdi_or_user_objects(self):
        user = c.WinDLL('user32', use_last_error=True)
        kernel = c.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = w.HANDLE
        user.GetGuiResources.argtypes = [w.HANDLE, w.DWORD]
        user.GetGuiResources.restype = w.DWORD
        process = kernel.GetCurrentProcess()
        # Warm up Pillow/font and the Windows libraries before measuring handles.
        self.assertTrue(destroy_hicon(create_g_hicon(32)))
        before = tuple(user.GetGuiResources(process, flag) for flag in (0, 1))
        for _ in range(40):
            handle = create_g_hicon(32)
            self.assertTrue(handle)
            self.assertTrue(destroy_hicon(handle))
        after = tuple(user.GetGuiResources(process, flag) for flag in (0, 1))
        self.assertEqual(after, before)

    def test_explorer_restart_reuses_owned_custom_icon(self):
        tray = Tray.__new__(Tray)
        tray.lock = threading.Lock()
        tray.taskbar_created = 0xC123
        tray.hicon = 0x1234
        tray.data = NOTIFYICONDATA()
        tray.data.hIcon = tray.hicon
        tray.shell = Mock()
        self.assertEqual(tray._proc(1, tray.taskbar_created, 0, 0), 0)
        operation, data = tray.shell.Shell_NotifyIconW.call_args.args
        self.assertEqual(operation, 0)
        self.assertEqual(c.cast(data, c.POINTER(NOTIFYICONDATA)).contents.hIcon,
                         tray.hicon)

    def test_failed_startup_releases_hidden_window_before_reporting(self):
        tray = Tray(queue.Queue())
        with patch('win_tray.create_g_hicon', side_effect=OSError('test icon failure')):
            with self.assertRaisesRegex(RuntimeError, 'test icon failure'):
                tray.run_detached()
        self.assertFalse(tray.thread.is_alive())
        self.assertIsNone(tray.hwnd)
        self.assertIsNone(tray.hicon)

    def test_stop_during_icon_creation_cancels_startup_and_releases_icon(self):
        tray = Tray(queue.Queue())
        creating, resume = threading.Event(), threading.Event()
        errors = []

        def delayed_icon(size):
            creating.set()
            if not resume.wait(2):
                raise TimeoutError('test icon creation was not resumed')
            return create_g_hicon(size)

        def start():
            try:
                tray.run_detached()
            except RuntimeError as exc:
                errors.append(str(exc))

        with patch('win_tray.create_g_hicon', side_effect=delayed_icon):
            starter = threading.Thread(target=start)
            starter.start()
            try:
                self.assertTrue(creating.wait(2))
                tray.stop()
            finally:
                resume.set()
                starter.join(timeout=3)
        self.assertFalse(starter.is_alive())
        self.assertFalse(tray.thread.is_alive())
        self.assertEqual(errors, ['Tray startup cancelled'])
        self.assertIsNone(tray.hwnd)
        self.assertIsNone(tray.hicon)


if __name__ == '__main__':
    unittest.main()
