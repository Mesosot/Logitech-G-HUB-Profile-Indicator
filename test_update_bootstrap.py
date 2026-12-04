"""Source-to-Windows update transactions in disposable files and a test registry key."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import uuid
import winreg

import startup
import update_bootstrap as bootstrap
import update_install as installer


class FakeProcesses:
    def __init__(self, parent_alive=False, target_alive=False):
        self.parent_alive = parent_alive
        self.target_alive = target_alive
        self.closed = []
        self.close_requested = False
        self.on_target_scan = None

    def collect(self, target, required_pid=None):
        if required_pid is not None:
            # Other Python instances remain alive. The installer must neither
            # wait for them nor close them; only its held parent handle matters.
            return [(required_pid, 11), (required_pid+1, 22)]
        if self.on_target_scan:
            action, self.on_target_scan = self.on_target_scan, None
            action()
        return [(999, 33)] if self.target_alive else []

    def alive(self, handle):
        return self.parent_alive if handle == 11 else self.target_alive if handle == 33 else True

    def close(self, handles):
        self.closed.extend(handles)

    def request_close(self, handles):
        self.close_requested = True


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='GHub source update test ')
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.staging = self.root/'updates'
        self.staged = self.staging/'download'/'GHubIndicator.exe'
        self.staged.parent.mkdir(parents=True)
        self.new = b'MZ-new-Windows-app'
        self.old = b'MZ-previous-Windows-app'
        self.staged.write_bytes(self.new)
        self.python = self.root/'Python'/'python.exe'
        self.python.parent.mkdir()
        self.python.write_bytes(b'MZ-real-Python-interpreter-fixture')
        self.pythonw = self.python.with_name('pythonw.exe')
        self.pythonw.write_bytes(b'MZ-windowed-Python-interpreter-fixture')
        self.script = self.root/'Source App'/'app.py'
        self.script.parent.mkdir()
        self.script.write_text('# source application stays untouched\n')
        self.checksum = installer._hash(self.staged)
        self.target = self.root/'app'/'GHubIndicator.exe'
        self.preferences = self.root/'config.json'
        self.preferences.write_text('{"x":12,"y":-40,"tray":true}')
        self.unchanged = {p: p.read_bytes() for p in (self.python, self.pythonw, self.script, self.preferences)}
        self.key = r'Software\GHubBootstrapTests_'+uuid.uuid4().hex
        original_startup_command = startup.startup_command
        for item in (patch.object(installer, 'UPDATE_ROOT', self.staging),
                     patch.object(bootstrap.sys, 'frozen', False, create=True),
                     patch.object(bootstrap.sys, 'executable', str(self.python)),
                     patch.object(installer, '_file_version', side_effect=self.version),
                     patch.object(startup, 'RUN_KEY', self.key),
                     patch.object(startup, 'startup_command', side_effect=lambda: original_startup_command(self.key))):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.clean_registry)

    def clean_registry(self):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.key)
        except FileNotFoundError:
            pass

    def version(self, path):
        return (1, 0, 7, 0) if Path(path).read_bytes() == self.new else (1, 0, 5, 0)

    def plan(self, version='1.0.6'):
        return bootstrap._prepare_job(self.staged, self.checksum, self.script, version,
                                      9011, self.root/'Custom Data'/'settings.db')

    def command(self, interpreter=None, script=None):
        return subprocess.list2cmdline([str(interpreter or self.python), str(script or self.script),
                                       '--port', '9012', '--startup'])

    def enable_source_startup(self, interpreter=None):
        command = self.command(interpreter)
        startup.set_enabled(True, command, self.key)
        return command

    def read_startup(self):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
            return winreg.QueryValueEx(key, startup.VALUE_NAME)[0]

    def assert_source_unchanged(self):
        for path, data in self.unchanged.items():
            self.assertEqual(path.read_bytes(), data, str(path))

    def launch_success(self, plan, calls, before_ack=None):
        def launch(path, args):
            calls.append((Path(path), list(args)))
            self.assertEqual(Path(path), self.target)
            self.assertEqual(self.target.read_bytes(), self.new)
            self.assertIn('--bootstrap-ready', args)
            if before_ack:
                before_ack()
            with patch.object(bootstrap.sys, 'frozen', True), patch.object(
                    bootstrap.sys, 'executable', str(self.target)):
                bootstrap.mark_started(plan.started_path)
            return SimpleNamespace(poll=lambda: None)
        return launch

    def test_fresh_install_launches_new_windows_app_and_never_changes_python_or_preferences(self):
        plan, calls = self.plan(), []
        processes = FakeProcesses()
        self.assertEqual(bootstrap._apply_plan(plan, processes=processes,
                         launch=self.launch_success(plan, calls)), 0)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertFalse(plan.backup.exists())
        self.assertEqual(calls[0][1][:5], ['--port', '9011', '--db', str(self.root/'Custom Data'/'settings.db'), '--startup'])
        self.assertEqual(installer.read_last_result()['status'], 'success')
        self.assertIn((plan.parent_pid+1, 22), processes.closed)
        self.assertFalse(processes.close_requested)
        self.assert_source_unchanged()

    def test_existing_managed_app_is_backed_up_before_replacement(self):
        self.target.parent.mkdir()
        self.target.write_bytes(self.old)
        plan, calls = self.plan(), []
        self.assertEqual(bootstrap._apply_plan(plan, processes=FakeProcesses(),
                         launch=self.launch_success(plan, calls)), 0)
        self.assertEqual(plan.backup.read_bytes(), self.old)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assert_source_unchanged()

    def test_failed_new_start_removes_fresh_app_and_relaunches_source(self):
        plan, calls = self.plan(), []
        def launch(path, args):
            calls.append((Path(path), list(args)))
            return SimpleNamespace(poll=lambda: 23)
        self.assertEqual(bootstrap._apply_plan(plan, processes=FakeProcesses(), launch=launch), 1)
        self.assertFalse(self.target.exists())
        self.assertEqual(calls[-1], (self.python, [str(self.script), *plan.restart_args]))
        self.assertEqual(installer.read_last_result()['status'], 'rolled_back')
        self.assert_source_unchanged()

    def test_failed_new_start_restores_existing_app_before_relaunching_source(self):
        self.target.parent.mkdir()
        self.target.write_bytes(self.old)
        plan, calls = self.plan(), []
        def launch(path, args):
            calls.append((Path(path), list(args)))
            if len(calls) == 2:
                self.assertEqual(self.target.read_bytes(), self.old)
            return SimpleNamespace(poll=lambda: 23)
        self.assertEqual(bootstrap._apply_plan(plan, processes=FakeProcesses(), launch=launch), 1)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(calls[-1][0], self.python)
        self.assert_source_unchanged()

    def test_begin_install_uses_only_verified_new_helper_and_hidden_bootstrap_flag(self):
        def launch(helper, args):
            self.assertEqual(installer._hash(helper), self.checksum)
            self.assertEqual(args[0], '--bootstrap-update')
            self.assertEqual(len(args), 2)
            manifest = installer._json(args[1])
            installer._write_json(Path(args[1]).parent/'helper-ready.json', {'token': manifest['token']})
            return SimpleNamespace(poll=lambda: None)
        with patch.object(installer, '_launch', side_effect=launch):
            job = bootstrap.begin_install(self.staged, self.checksum, source_script=self.script,
                                          current_version='1.0.6')
        self.assertEqual(job.job_dir.name[:10], 'bootstrap-')
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_helper_timeout_writes_cancel_marker_and_keeps_source_running(self):
        with patch.object(installer, '_launch', return_value=SimpleNamespace(poll=lambda: None)):
            with self.assertRaisesRegex(installer.InstallError, 'did not become ready'):
                bootstrap.begin_install(self.staged, self.checksum, source_script=self.script,
                                        current_version='1.0.6', ready_timeout=0)
        self.assertEqual(len(list(self.staging.glob('bootstrap-*/cancel.json'))), 1)
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_installed_runs_and_non_python_interpreters_cannot_use_source_installer(self):
        with patch.object(bootstrap.sys, 'frozen', True):
            with self.assertRaisesRegex(installer.InstallError, 'normal Windows app updater'):
                self.plan()
        wrong = self.root/'other.exe'
        wrong.write_bytes(b'MZ-other')
        with patch.object(bootstrap.sys, 'executable', str(wrong)):
            with self.assertRaisesRegex(installer.InstallError, 'interpreter'):
                self.plan()
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_bad_hash_outside_staging_and_same_or_older_versions_are_rejected(self):
        with self.assertRaises(installer.InstallError):
            bootstrap._prepare_job(self.staged, '0'*64, self.script, '1.0.6', 9010, None)
        outside = self.root/'outside.exe'
        outside.write_bytes(self.new)
        with self.assertRaisesRegex(installer.InstallError, 'outside'):
            bootstrap._prepare_job(outside, self.checksum, self.script, '1.0.6', 9010, None)
        for version in ('1.0.7', '2.0.0', 'broken'):
            with self.subTest(version=version), self.assertRaises(installer.InstallError):
                self.plan(version)
        self.target.parent.mkdir()
        self.target.write_bytes(self.new)
        with self.assertRaisesRegex(installer.InstallError, 'not newer'):
            self.plan()
        self.assert_source_unchanged()

    def test_manifest_cannot_target_python_other_executable_or_other_directory(self):
        for target in (self.python, self.root/'arbitrary.exe', self.root/'somewhere'/'GHubIndicator.exe'):
            with self.subTest(target=target):
                plan = self.plan()
                path = plan.directory/'manifest.json'
                record = installer._json(path)
                record['target'] = str(target)
                installer._write_json(path, record)
                with self.assertRaisesRegex(installer.InstallError, 'application path'):
                    bootstrap._load_plan(path, require_helper=False)
        self.assert_source_unchanged()

    def test_invalid_manifest_fields_are_rejected_before_any_install(self):
        cases = [('created', 0), ('parent_pid', True), ('parent_pid', 0),
                 ('restart_args', ['--port','9010','--startup','--unknown']),
                 ('new_version', [1,0,6,0]), ('mode', 'other')]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                plan = self.plan()
                path = plan.directory/'manifest.json'
                record = installer._json(path)
                record[field] = value
                installer._write_json(path, record)
                with self.assertRaises(installer.InstallError):
                    bootstrap._load_plan(path, require_helper=False)
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_changed_helper_staged_source_or_interpreter_invalidates_manifest(self):
        for changed in ('helper','staged','source_script','interpreter'):
            with self.subTest(changed=changed):
                plan = self.plan()
                path = getattr(plan, changed)
                original = path.read_bytes()
                try:
                    path.write_bytes(b'changed-after-verification')
                    with self.assertRaisesRegex(installer.InstallError, 'changed after verification'):
                        bootstrap._load_plan(plan.directory/'manifest.json', require_helper=False)
                finally:
                    path.write_bytes(original)
        self.assert_source_unchanged()

    def test_only_the_verified_frozen_helper_can_apply_the_plan(self):
        plan = self.plan()
        path = plan.directory/'manifest.json'
        with self.assertRaisesRegex(installer.InstallError, 'verified Windows helper'):
            bootstrap._load_plan(path)
        with patch.object(bootstrap.sys, 'frozen', True), patch.object(
                bootstrap.sys, 'executable', str(plan.helper)):
            loaded = bootstrap._load_plan(path)
        self.assertEqual(loaded.target, self.target)
        self.assert_source_unchanged()

    def test_unverified_parent_is_rejected_before_ready_ack_or_file_changes(self):
        plan = self.plan()
        processes = FakeProcesses()
        processes.collect = lambda target, required_pid=None: []
        with patch.object(bootstrap, '_relaunch_source') as relaunch:
            self.assertEqual(bootstrap._apply_plan(plan, processes=processes), 1)
            relaunch.assert_not_called()
        self.assertFalse(plan.ready_path.exists())
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_parent_timeout_does_not_replace_files_or_stop_any_python_process(self):
        plan = self.plan()
        processes = FakeProcesses(parent_alive=True)
        with patch.object(installer, '_launch') as launch:
            self.assertEqual(bootstrap._apply_plan(plan, processes=processes, wait_timeout=0), 1)
            launch.assert_not_called()
        self.assertTrue(plan.ready_path.exists())
        self.assertFalse(processes.close_requested)
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_source_is_relaunched_if_it_closed_but_another_managed_instance_keeps_running(self):
        plan, calls = self.plan(), []
        processes = FakeProcesses(target_alive=True)
        def launch(path,args):
            calls.append((Path(path),list(args)))
        self.assertEqual(bootstrap._apply_plan(plan, processes=processes, launch=launch, wait_timeout=0), 1)
        self.assertEqual(calls, [(self.python,[str(self.script),*plan.restart_args])])
        self.assertFalse(processes.close_requested)
        self.assertFalse(self.target.exists())
        self.assert_source_unchanged()

    def test_newly_appeared_target_is_not_overwritten_after_parent_closes(self):
        plan = self.plan()
        def appearance():
            self.target.parent.mkdir()
            self.target.write_bytes(b'new-user-file')
        processes = FakeProcesses()
        processes.on_target_scan = appearance
        calls=[]
        self.assertEqual(bootstrap._apply_plan(plan, processes=processes,
                         launch=lambda *args:calls.append(args)), 1)
        self.assertEqual(self.target.read_bytes(), b'new-user-file')
        self.assertEqual(calls[0][0], self.python)
        self.assert_source_unchanged()

    def test_matching_source_startup_moves_only_after_healthy_ack_and_preserves_options(self):
        original = self.enable_source_startup(self.pythonw)
        plan, calls = self.plan(), []
        self.assertEqual(plan.startup_command, original)
        def before_ack():
            self.assertEqual(self.read_startup(), original)
        self.assertEqual(bootstrap._apply_plan(plan, processes=FakeProcesses(),
                         launch=self.launch_success(plan,calls,before_ack)),0)
        args = startup._command_args(self.read_startup())
        self.assertEqual(Path(args[0]),self.target)
        self.assertEqual(args[1:],['--port','9012','--startup'])
        self.assert_source_unchanged()

    def test_missing_startup_registration_stays_disabled_without_creating_key(self):
        plan,calls=self.plan(),[]
        self.assertIsNone(plan.startup_command)
        self.assertEqual(bootstrap._apply_plan(plan,processes=FakeProcesses(),
                         launch=self.launch_success(plan,calls)),0)
        with self.assertRaises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER,self.key)
        self.assert_source_unchanged()

    def test_changed_or_removed_source_startup_is_not_overwritten_or_reenabled(self):
        for disabled in (False,True):
            with self.subTest(disabled=disabled):
                self.enable_source_startup()
                plan=self.plan()
                replacement='other-program.exe --option'
                if disabled:
                    startup.set_enabled(False,'',self.key)
                else:
                    startup.set_enabled(True,replacement,self.key)
                bootstrap._migrate_startup(plan)
                if disabled:
                    self.assertIsNone(startup.startup_command())
                else:
                    self.assertEqual(self.read_startup(),replacement)
        self.assert_source_unchanged()

    def test_startup_for_another_script_or_python_install_is_not_migrated(self):
        for command in (self.command(script=self.root/'another'/'app.py'),
                        self.command(interpreter=self.root/'Another Python'/'pythonw.exe')):
            with self.subTest(command=command):
                startup.set_enabled(True,command,self.key)
                plan=self.plan()
                self.assertIsNone(plan.startup_command)
                bootstrap._migrate_startup(plan)
                self.assertEqual(self.read_startup(),command)
        self.assert_source_unchanged()

    def test_failed_new_start_keeps_source_startup_registration(self):
        command=self.enable_source_startup()
        plan=self.plan()
        self.assertEqual(bootstrap._apply_plan(plan,processes=FakeProcesses(),
                         launch=lambda *_:SimpleNamespace(poll=lambda:1)),1)
        self.assertEqual(self.read_startup(),command)
        self.assert_source_unchanged()

    def test_started_ack_and_result_are_bound_to_installed_target_and_token(self):
        plan=self.plan()
        self.target.parent.mkdir()
        self.target.write_bytes(self.new)
        with self.assertRaisesRegex(installer.InstallError,'Only the installed Windows app'):
            bootstrap.mark_started(plan.started_path)
        with patch.object(bootstrap.sys,'frozen',True),patch.object(bootstrap.sys,'executable',str(self.target)):
            bootstrap.mark_started(plan.started_path)
        self.assertEqual(installer._json(plan.started_path)['token'],plan.token)
        installer._record(plan,'waiting','pending')
        self.assertIsNone(bootstrap.read_job_result(plan.started_path))
        installer._record(plan,'success','ready')
        self.assertEqual(bootstrap.read_job_result(plan.started_path)['status'],'success')
        record=installer._json(plan.result_path)
        record['token']='0'*32
        installer._write_json(plan.result_path,record)
        installer._write_json(installer.UPDATE_ROOT/'last-result.json',record)
        self.assertIsNone(bootstrap.read_job_result(plan.started_path))
        self.assert_source_unchanged()

    def dll_kernel(self, directory):
        def read_directory(length, buffer):
            buffer.value = str(directory)
            return len(buffer.value)
        return SimpleNamespace(GetDllDirectoryW=Mock(side_effect=read_directory),
                               SetDllDirectoryW=Mock(return_value=1))

    def test_source_python_launch_removes_only_helper_bundle_paths_and_restores_dll_directory(self):
        bundle = self.root/'_MEI-helper'
        ordinary = self.root/'Ordinary Runtime'
        sibling = self.root/'_MEI-helper-other'
        environment = {'PATH': os.pathsep.join((str(bundle), str(ordinary), '"'+str(bundle/'bin')+'"', str(sibling))),
                       'TCL_LIBRARY': str(bundle/'_tcl_data'), 'TK_LIBRARY': str(ordinary/'tk'),
                       'KEEP_SETTING': 'preserved', 'PYINSTALLER_RESET_ENVIRONMENT': '0'}
        kernel = self.dll_kernel(bundle)
        process = object()
        with patch.dict(os.environ, environment, clear=True), patch.object(
                bootstrap.sys, '_MEIPASS', str(bundle), create=True), patch.object(
                bootstrap.ctypes, 'WinDLL', return_value=kernel), patch.object(
                bootstrap.subprocess, 'Popen', return_value=process) as launch:
            before = dict(os.environ)
            self.assertIs(bootstrap._launch_source(self.python, [str(self.script), '--startup']), process)
            self.assertEqual(dict(os.environ), before)
        supplied = launch.call_args.kwargs['env']
        self.assertEqual(supplied['PATH'], os.pathsep.join((str(ordinary), str(sibling))))
        self.assertNotIn('TCL_LIBRARY', supplied)
        self.assertEqual(supplied['TK_LIBRARY'], str(ordinary/'tk'))
        self.assertEqual(supplied['KEEP_SETTING'], 'preserved')
        self.assertEqual(supplied['PYINSTALLER_RESET_ENVIRONMENT'], '1')
        self.assertEqual(launch.call_args.args[0], [str(self.python), str(self.script), '--startup'])
        self.assertFalse(launch.call_args.kwargs['shell'])
        self.assertEqual(kernel.SetDllDirectoryW.call_args_list, [call(None), call(str(bundle))])
        self.assert_source_unchanged()

    def test_source_environment_retains_unrelated_tcl_and_removes_bundled_tk(self):
        bundle = self.root/'_MEI-helper'
        ordinary = self.root/'System Tcl'
        environment = {'TCL_LIBRARY': str(ordinary), 'TK_LIBRARY': str(bundle/'tk'),
                       'OTHER': 'untouched'}
        with patch.dict(os.environ, environment, clear=True), patch.object(
                bootstrap.sys, '_MEIPASS', str(bundle), create=True):
            result = bootstrap._source_environment()
            self.assertEqual(dict(os.environ), environment)
        self.assertEqual(result['TCL_LIBRARY'], str(ordinary))
        self.assertNotIn('TK_LIBRARY', result)
        self.assertNotIn('PATH', result)
        self.assertEqual(result['OTHER'], 'untouched')

    def test_source_launch_failure_restores_helper_dll_path_and_parent_environment(self):
        bundle = self.root/'_MEI-helper'
        environment = {'PATH': str(bundle), 'TCL_LIBRARY': str(bundle/'tcl'), 'KEEP': 'unchanged'}
        kernel = self.dll_kernel(bundle)
        with patch.dict(os.environ, environment, clear=True), patch.object(
                bootstrap.sys, '_MEIPASS', str(bundle), create=True), patch.object(
                bootstrap.ctypes, 'WinDLL', return_value=kernel), patch.object(
                bootstrap.subprocess, 'Popen', side_effect=OSError('Python could not start')):
            with self.assertRaisesRegex(OSError, 'Python could not start'):
                bootstrap._launch_source(self.python, [str(self.script)])
            self.assertEqual(dict(os.environ), environment)
        self.assertEqual(kernel.SetDllDirectoryW.call_args_list, [call(None), call(str(bundle))])
        self.assert_source_unchanged()

    def test_real_source_recovery_uses_external_python_launcher_but_retains_test_injection(self):
        plan = self.plan()
        with patch.object(bootstrap, '_launch_source', return_value='external-python') as external:
            self.assertEqual(bootstrap._relaunch_source(plan, installer._launch), 'external-python')
        external.assert_called_once_with(self.python, [str(self.script), *plan.restart_args])
        injected = Mock(return_value='transaction-fixture')
        self.assertEqual(bootstrap._relaunch_source(plan, injected), 'transaction-fixture')
        injected.assert_called_once_with(self.python, [str(self.script), *plan.restart_args])
        self.assert_source_unchanged()


if __name__=='__main__':
    unittest.main()
