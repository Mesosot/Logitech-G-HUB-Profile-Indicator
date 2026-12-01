"""G HUB opening checks; never launch a real vendor application from a test."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launcher


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='GHub launcher test ')
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def make_exe(self, relative):
        file = self.root/relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
        return file.resolve()

    def test_standard_install_wins_over_registered_path(self):
        installed = self.make_exe('Program Files/LGHUB/lghub.exe')
        registered = self.make_exe('Other App/lghub.exe')
        with patch.dict(os.environ, {'ProgramW6432': str(self.root/'Program Files')}, clear=True), \
                patch.object(launcher, '_app_path_candidates', return_value=iter([str(registered)])) as registered_paths:
            self.assertEqual(launcher.find_ghub(), installed)
            registered_paths.assert_not_called()

    def test_registered_custom_install_can_be_quoted(self):
        installed = self.make_exe('Custom Install/lghub.exe')
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(launcher, '_app_path_candidates', return_value=iter(['"'+str(installed)+'"'])):
            self.assertEqual(launcher.find_ghub(), installed)

    def test_missing_app_does_not_use_cwd_or_path(self):
        self.make_exe('lghub.exe')
        with patch.dict(os.environ, {'PATH': str(self.root)}, clear=True), \
                patch.object(launcher, '_app_path_candidates', return_value=iter([])), \
                patch.object(launcher.subprocess, 'Popen') as launch:
            with self.assertRaisesRegex(launcher.LaunchError, 'could not be found'):
                launcher.open_ghub()
            launch.assert_not_called()

    def test_invalid_registered_command_or_wrong_binary_is_not_executed(self):
        installed = self.make_exe('Registered/lghub.exe')
        wrong = self.make_exe('Registered/lghub_agent.exe')
        for candidate in ('lghub.exe', str(wrong), '"'+str(installed)+'" --background',
                          r'\\server\share\lghub.exe', str(installed.parent)):
            with self.subTest(candidate=candidate), patch.dict(os.environ, {}, clear=True), \
                    patch.object(launcher, '_app_path_candidates', return_value=iter([candidate])), \
                    patch.object(launcher.subprocess, 'Popen') as launch:
                with self.assertRaises(launcher.LaunchError):
                    launcher.open_ghub()
                launch.assert_not_called()

    def test_open_uses_literal_executable_with_no_flags_or_shell(self):
        installed = self.make_exe('My Programs/LGHUB/lghub.exe')
        with patch.object(launcher, 'find_ghub', return_value=installed), \
                patch.object(launcher.subprocess, 'Popen') as launch:
            result = launcher.open_ghub()
        launch.assert_called_once_with([str(installed)], cwd=str(installed.parent),
                                      shell=False, close_fds=True)
        self.assertIs(result, launch.return_value)

    def test_windows_launch_failure_has_a_human_readable_message(self):
        installed = self.make_exe('LGHUB/lghub.exe')
        with patch.object(launcher, 'find_ghub', return_value=installed), \
                patch.object(launcher.subprocess, 'Popen', side_effect=PermissionError('Access denied')):
            with self.assertRaisesRegex(launcher.LaunchError, 'Windows could not open Logitech G HUB'):
                launcher.open_ghub()


if __name__ == '__main__':
    unittest.main()
