"""Exercise the real registry in an isolated test key, never the Windows Run key."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import winreg

import startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.key = r'Software\GHubIndicatorTests_' + uuid.uuid4().hex

    def tearDown(self):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.key)
        except FileNotFoundError:
            pass

    def test_enable_disable_and_preserve_unrelated_values(self):
        self.assertFalse(startup.is_enabled(self.key))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            winreg.SetValueEx(key, 'UnrelatedApp', 0, winreg.REG_SZ, 'unchanged')
        command = r'"C:\My Apps\GHubIndicator.exe" --port 9010'
        startup.set_enabled(True, command, self.key)
        self.assertTrue(startup.is_enabled(self.key))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            self.assertEqual(winreg.QueryValueEx(key, startup.VALUE_NAME)[0], command)
        startup.set_enabled(False, command, self.key)
        startup.set_enabled(False, command, self.key)
        self.assertFalse(startup.is_enabled(self.key))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            self.assertEqual(winreg.QueryValueEx(key, 'UnrelatedApp')[0], 'unchanged')

    def test_missing_key_disable_is_safe(self):
        startup.set_enabled(False, '', self.key)
        self.assertFalse(startup.is_enabled(self.key))

    def test_packaged_command_quotes_paths_and_preserves_options(self):
        with patch.object(startup.sys, 'frozen', True, create=True), patch.object(
                startup.sys, 'executable', r'C:\My Apps\GHubIndicator.exe'):
            command = startup.launch_command(9011, r'C:\My Data\settings.db')
        self.assertEqual(command, r'"C:\My Apps\GHubIndicator.exe" --port 9011 --db "C:\My Data\settings.db" --startup')

    def test_source_command_uses_pythonw_and_absolute_script(self):
        with tempfile.TemporaryDirectory() as folder:
            interpreter = Path(folder) / 'python.exe'
            interpreter.touch()
            interpreter.with_name('pythonw.exe').touch()
            with patch.object(startup.sys, 'frozen', False, create=True), patch.object(
                    startup.sys, 'executable', str(interpreter)):
                command = startup.launch_command()
            self.assertIn('pythonw.exe', command)
            self.assertIn(str(Path(startup.__file__).resolve().with_name('app.py')), command)
            self.assertTrue(command.endswith('--port 9010 --startup'))

    def test_too_long_command_does_not_register(self):
        with self.assertRaises(ValueError):
            startup.set_enabled(True, 'x'*261, self.key)
        self.assertFalse(startup.is_enabled(self.key))

    def test_refresh_replaces_moved_executable_and_preserves_unrelated_values(self):
        old = r'D:\OldInstall\GHubIndicator\GHubIndicator.exe --port 9010'
        current = r'"D:\Example Apps\GHubIndicator\GHubIndicator.exe" --port 9010'
        startup.set_enabled(True, old, self.key)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, 'UnrelatedApp', 0, winreg.REG_SZ, 'unchanged')
        self.assertEqual(startup.startup_command(self.key), old)
        self.assertTrue(startup.refresh_registration(current, self.key))
        self.assertEqual(startup.startup_command(self.key), current)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            self.assertEqual(winreg.QueryValueEx(key, 'UnrelatedApp')[0], 'unchanged')

    def test_refresh_missing_registration_preserves_opt_out_without_creating_key(self):
        self.assertIsNone(startup.startup_command(self.key))
        self.assertFalse(startup.refresh_registration('current.exe --port 9010', self.key))
        with self.assertRaises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            winreg.SetValueEx(key, 'UnrelatedApp', 0, winreg.REG_SZ, 'unchanged')
        self.assertFalse(startup.refresh_registration('current.exe --port 9010', self.key))
        self.assertIsNone(startup.startup_command(self.key))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            with self.assertRaises(FileNotFoundError):
                winreg.QueryValueEx(key, startup.VALUE_NAME)

    def test_refresh_unchanged_command_does_not_write_registry(self):
        command = r'"C:\My Apps\GHubIndicator.exe" --port 9010'
        startup.set_enabled(True, command, self.key)
        with patch.object(startup.winreg, 'SetValueEx') as write:
            self.assertTrue(startup.refresh_registration(command, self.key))
        write.assert_not_called()

    def test_refresh_preserves_empty_or_unsupported_registration(self):
        entries = [(winreg.REG_SZ, ''), (winreg.REG_SZ, '  \t'),
                   (winreg.REG_EXPAND_SZ, r'%LOCALAPPDATA%\GHubIndicator.exe'),
                   (winreg.REG_BINARY, b'old command'), (winreg.REG_DWORD, 1)]
        for kind, value in entries:
            with self.subTest(kind=kind, value=value):
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key) as key:
                    winreg.SetValueEx(key, startup.VALUE_NAME, 0, kind, value)
                self.assertIsNone(startup.startup_command(self.key))
                self.assertFalse(startup.is_enabled(self.key))
                self.assertFalse(startup.refresh_registration('current.exe', self.key))
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
                    self.assertEqual(winreg.QueryValueEx(key, startup.VALUE_NAME), (value, kind))

    def test_invalid_replacement_does_not_overwrite_existing_registration(self):
        old = 'old.exe --port 9010'
        startup.set_enabled(True, old, self.key)
        for invalid in ('', '  ', 'x'*261, 'app.exe\0ignored.exe', None):
            with self.subTest(command=invalid):
                with self.assertRaises(ValueError):
                    startup.refresh_registration(invalid, self.key)
                self.assertEqual(startup.startup_command(self.key), old)
                with self.assertRaises(ValueError):
                    startup.set_enabled(True, invalid, self.key)
                self.assertEqual(startup.startup_command(self.key), old)

    def test_command_length_boundary_is_260_characters(self):
        startup.set_enabled(True, 'x'*260, self.key)
        self.assertEqual(startup.startup_command(self.key), 'x'*260)
        self.assertTrue(startup.refresh_registration('y'*260, self.key))
        self.assertEqual(startup.startup_command(self.key), 'y'*260)

    def test_move_preserves_custom_port_database_and_adds_startup_marker(self):
        old = r'C:\Old\GHubIndicator.exe --port 9011 --db "C:\Custom Data\settings.db"'
        replacement = r'"D:\Example Apps\GHubIndicator.exe" --port 9010 --startup'
        expected = r'"D:\Example Apps\GHubIndicator.exe" --port 9011 --db "C:\Custom Data\settings.db" --startup'
        startup.set_enabled(True, old, self.key)
        self.assertTrue(startup.refresh_registration(replacement, self.key))
        self.assertEqual(startup.startup_command(self.key), expected)
        # Reopening the menu with default arguments must not rewrite custom options.
        with patch.object(startup.winreg, 'SetValueEx') as write:
            self.assertTrue(startup.refresh_registration(replacement, self.key))
        write.assert_not_called()

    def test_source_and_frozen_conversions_preserve_stored_options(self):
        options = r' --port 9011 --db "C:\Custom Data\settings.db"'
        cases = [
            (r'"C:\Old Python\pythonw.exe" "C:\Old Source\app.py"',
             r'"D:\New App\GHubIndicator.exe"'),
            (r'C:\Old\GHubIndicator.exe',
             r'"D:\New Python\pythonw.exe" "D:\New Source\app.py"'),
            (r'"C:\Old Python\python.exe" "C:\Old Source\app.py"',
             r'"D:\New Python\pythonw.exe" "D:\New Source\app.py"')]
        for old_prefix, new_prefix in cases:
            with self.subTest(old_prefix=old_prefix, new_prefix=new_prefix):
                startup.set_enabled(True, old_prefix+options, self.key)
                replacement = new_prefix+' --port 9010 --startup'
                self.assertTrue(startup.refresh_registration(replacement, self.key))
                self.assertEqual(startup.startup_command(self.key),
                                 new_prefix+options+' --startup')

    def test_registration_without_options_uses_replacement_defaults(self):
        startup.set_enabled(True, r'C:\Old\GHubIndicator.exe', self.key)
        replacement = r'"D:\New App\GHubIndicator.exe" --port 9011 --db "D:\Data Files\settings.db" --startup'
        self.assertTrue(startup.refresh_registration(replacement, self.key))
        self.assertEqual(startup.startup_command(self.key), replacement)

    def test_leading_whitespace_does_not_become_an_empty_executable(self):
        startup.set_enabled(True, ' \t"C:\\Old Apps\\GHubIndicator.exe" --port 9011', self.key)
        replacement = r'"D:\New App\GHubIndicator.exe" --port 9010 --startup'
        self.assertTrue(startup.refresh_registration(replacement, self.key))
        self.assertEqual(startup.startup_command(self.key),
                         r'"D:\New App\GHubIndicator.exe" --port 9011 --startup')

    def test_repaired_combined_command_is_validated_before_replacing(self):
        old = 'old.exe --port 9011 --db '+('x'*190)
        startup.set_enabled(True, old, self.key)
        replacement = '"C:\\'+('New App Folder\\'*4)+'GHubIndicator.exe" --port 9010 --startup'
        self.assertLessEqual(len(old), 260)
        self.assertLessEqual(len(replacement), 260)
        with self.assertRaises(ValueError):
            startup.refresh_registration(replacement, self.key)
        self.assertEqual(startup.startup_command(self.key), old)

    def test_explicit_enable_replaces_existing_options(self):
        startup.set_enabled(True, 'old.exe --port 9011 --db old.db', self.key)
        startup.set_enabled(True, 'new.exe --port 9010 --startup', self.key)
        self.assertEqual(startup.startup_command(self.key), 'new.exe --port 9010 --startup')

    def test_query_and_refresh_do_not_hide_registry_permission_errors(self):
        with patch.object(startup.winreg, 'OpenKey', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                startup.startup_command(self.key)
            with self.assertRaises(PermissionError):
                startup.refresh_registration('current.exe', self.key)


if __name__ == '__main__':
    unittest.main()
