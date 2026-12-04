"""Updater transaction checks in disposable folders; never update a live app."""
import json
import itertools
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import update_install as install


class FakeProcesses:
    def __init__(self, old_alive=False):
        self.old_alive = old_alive
        self.closed = []
        self.close_requested = False
        self.on_rescan = None

    def collect(self, target, required_pid=None):
        if required_pid is not None:
            return [(required_pid, 1)]
        if self.on_rescan:
            action, self.on_rescan = self.on_rescan, None
            action()
        return []

    def alive(self, handle):
        return self.old_alive

    def close(self, handles):
        self.closed.extend(handles)

    def request_close(self, handles):
        self.close_requested = True


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix='GHub update test ')
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.staging = self.root/'updates'
        self.staging.mkdir()
        self.target = self.root/'Installed App'/'GHubIndicator.exe'
        self.target.parent.mkdir()
        self.target.write_bytes(b'MZ-old-application')
        self.staged = self.staging/'download'/'GHubIndicator.exe'
        self.staged.parent.mkdir()
        self.staged.write_bytes(b'MZ-new-application')
        self.old, self.new = self.target.read_bytes(), self.staged.read_bytes()
        self.checksum = install._hash(self.staged)
        for item in (patch.object(install, 'UPDATE_ROOT', self.staging),
                     patch.object(install.sys, 'frozen', True, create=True),
                     patch.object(install.sys, 'executable', str(self.target)),
                     patch.object(install, '_file_version', side_effect=self.version)):
            item.start()
            self.addCleanup(item.stop)

    def version(self, path):
        return (1, 0, 6, 0) if Path(path).read_bytes() == self.new else (1, 0, 5, 0)

    def plan(self):
        return install._prepare_job(self.staged, self.checksum, 9011, self.root/'My Data'/'settings.db')

    def success_launch(self, calls):
        def launch(target, args):
            calls.append((target, args))
            self.assertEqual(target.read_bytes(), self.new)
            marker = Path(args[args.index('--update-ready')+1])
            manifest = install._json(marker.parent/'manifest.json')
            install._write_json(marker, {'token': manifest['token'], 'sha256': self.checksum, 'pid': 123})
            return SimpleNamespace(poll=lambda: None)
        return launch

    def test_success_replaces_real_file_retains_verified_backup_and_restart_options(self):
        plan, calls = self.plan(), []
        preferences = self.root/'config.json'
        preferences.write_text('{"x": 12, "y": -40, "tray": true}')
        state_before = preferences.read_bytes()
        processes = FakeProcesses()
        self.assertEqual(install._apply_plan(plan, processes=processes,
                         launch=self.success_launch(calls)), 0)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertEqual(plan.backup.read_bytes(), self.old)
        self.assertEqual(calls[0][1][:5], ['--port', '9011', '--db', str(self.root/'My Data'/'settings.db'), '--startup'])
        self.assertEqual(preferences.read_bytes(), state_before)
        self.assertEqual(install.read_last_result()['status'], 'success')
        self.assertTrue(processes.closed)

    def test_startup_crash_restores_old_bytes_and_relaunches_without_ready_marker(self):
        plan, calls = self.plan(), []
        def launch(target, args):
            calls.append(list(args))
            if '--update-ready' in args:
                self.assertEqual(target.read_bytes(), self.new)
                return SimpleNamespace(poll=lambda: 1)
            self.assertEqual(target.read_bytes(), self.old)
            return SimpleNamespace(poll=lambda: None)
        self.assertEqual(install._apply_plan(plan, processes=FakeProcesses(), launch=launch), 1)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(calls[-1], plan.restart_args)
        self.assertEqual(install.read_last_result()['status'], 'rolled_back')

    def test_spawn_error_rolls_back_and_relaunches_previous_version(self):
        plan, calls = self.plan(), []
        def launch(target, args):
            calls.append(args)
            if len(calls) == 1:
                raise OSError('Launch denied')
            self.assertEqual(target.read_bytes(), self.old)
            return object()
        self.assertEqual(install._apply_plan(plan, processes=FakeProcesses(), launch=launch), 1)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(len(calls), 2)
        self.assertEqual(install.read_last_result()['status'], 'rolled_back')

    def test_unresponsive_new_process_is_not_killed_and_backup_is_retained(self):
        plan = self.plan()
        class StuckNewProcess(FakeProcesses):
            new_started = False
            def collect(self, target, required_pid=None):
                if required_pid is not None:
                    return [(required_pid, 1)]
                return [(123, 2)] if self.new_started else []
            def alive(self, handle):
                return handle == 2
        processes = StuckNewProcess()
        def launch(target, args):
            processes.new_started = True
            return SimpleNamespace(poll=lambda: None)
        clock = itertools.count()
        with patch.object(install.time, 'monotonic', side_effect=lambda: next(clock)), \
                patch.object(install.time, 'sleep'):
            self.assertEqual(install._apply_plan(plan, processes=processes, launch=launch,
                             launch_timeout=0), 1)
        self.assertTrue(processes.close_requested)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertEqual(plan.backup.read_bytes(), self.old)
        self.assertEqual(install.read_last_result()['status'], 'needs_attention')

    def test_startup_timeout_can_close_new_window_gracefully_then_roll_back(self):
        plan, calls = self.plan(), []
        class NewProcess(FakeProcesses):
            new_started = False
            def collect(self, target, required_pid=None):
                if required_pid is not None:
                    return [(required_pid, 1)]
                return [(123, 2)] if self.new_started else []
            def alive(self, handle):
                return handle == 2 and self.new_started
            def request_close(self, handles):
                self.new_started = False
                self.close_requested = True
        processes = NewProcess()
        def launch(target, args):
            calls.append(args)
            if '--update-ready' in args:
                processes.new_started = True
            return SimpleNamespace(poll=lambda: None)
        self.assertEqual(install._apply_plan(plan, processes=processes, launch=launch,
                         launch_timeout=0), 1)
        self.assertTrue(processes.close_requested)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(calls[-1], plan.restart_args)
        self.assertEqual(install.read_last_result()['status'], 'rolled_back')

    def test_existing_process_timeout_does_not_change_files_or_kill_or_relaunch(self):
        plan = self.plan()
        with patch.object(install, '_launch') as launch:
            self.assertEqual(install._apply_plan(plan, processes=FakeProcesses(old_alive=True),
                             launch=launch, wait_timeout=0), 1)
            launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertFalse(plan.backup.exists())
        self.assertEqual(install.read_last_result()['status'], 'failed')

    def test_changed_source_is_rejected_before_wait_or_install(self):
        plan = self.plan()
        self.staged.write_bytes(b'MZ-tampered')
        with patch.object(install, '_launch') as launch:
            self.assertEqual(install._apply_plan(plan, processes=FakeProcesses(), launch=launch), 1)
            launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), self.old)

    def test_changed_source_during_wait_fails_copy_verification_and_restarts_old(self):
        plan, processes = self.plan(), FakeProcesses()
        processes.on_rescan = lambda: self.staged.write_bytes(b'MZ-tampered-after-initial-check')
        calls = []
        self.assertEqual(install._apply_plan(plan, processes=processes,
            launch=lambda target, args: calls.append((target.read_bytes(), args))), 1)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(calls, [(self.old, plan.restart_args)])

    def test_begin_passes_only_fixed_helper_flag_and_manifest_path(self):
        def launch(helper, args):
            self.assertEqual(helper.name, 'installer.exe')
            self.assertEqual(args[0], '--apply-update')
            manifest = install._json(Path(args[1]))
            self.assertEqual(helper.read_bytes(), self.old)
            install._write_json(helper.parent/'helper-ready.json', {'token': manifest['token']})
            return SimpleNamespace(poll=lambda: None)
        with patch.object(install, '_launch', side_effect=launch):
            job = install.begin_install(self.staged, self.checksum)
        self.assertEqual(job.result_path.parent, job.job_dir)
        self.assertEqual(self.target.read_bytes(), self.old)

    def test_begin_timeout_cancels_helper_and_keeps_original_running_file(self):
        with patch.object(install, '_launch', return_value=SimpleNamespace(poll=lambda: None)):
            with self.assertRaisesRegex(install.InstallError, 'did not become ready'):
                install.begin_install(self.staged, self.checksum, ready_timeout=0)
        self.assertEqual(len(list(self.staging.glob('install-*/cancel.json'))), 1)
        self.assertEqual(self.target.read_bytes(), self.old)

    def test_unfrozen_source_cannot_replace_its_interpreter(self):
        with patch.object(install.sys, 'frozen', False):
            with self.assertRaisesRegex(install.InstallError, 'Update the source'):
                install.begin_install(self.staged, self.checksum)

    def test_outside_staging_wrong_hash_and_same_or_older_versions_are_rejected(self):
        outside = self.root/'untrusted.exe'
        outside.write_bytes(self.new)
        for path, checksum in ((outside, self.checksum), (self.staged, '0'*64)):
            with self.subTest(path=path), self.assertRaises(install.InstallError):
                install.begin_install(path, checksum)
        with patch.object(install, '_file_version', return_value=(1, 0, 5, 0)):
            with self.assertRaisesRegex(install.InstallError, 'not newer'):
                install.begin_install(self.staged, self.checksum)
        self.assertEqual(self.target.read_bytes(), self.old)

    def test_manifest_and_ready_ack_are_tied_to_helper_target_and_new_hash(self):
        plan = self.plan()
        manifest = plan.directory/'manifest.json'
        with self.assertRaisesRegex(install.InstallError, 'own verified helper'):
            install._load_plan(manifest)
        with patch.object(install.sys, 'executable', str(plan.helper)):
            parsed = install._load_plan(manifest)
        self.assertEqual(parsed.target, self.target)
        with self.assertRaisesRegex(install.InstallError, 'checksum'):
            install.mark_started(plan.started_path)
        self.target.write_bytes(self.new)
        install.mark_started(plan.started_path)
        self.assertEqual(install._json(plan.started_path)['sha256'], self.checksum)
        with self.assertRaises(install.InstallError):
            install.mark_started(self.root/'started.json')

    def test_invalid_restart_args_expired_manifest_or_changed_helper_are_rejected(self):
        for change in ({'restart_args': ['--port', '9010', '--startup', '--other']},
                       {'created': 0}, {'target': str(self.staging/'download'/'GHubIndicator.exe')}):
            with self.subTest(change=change):
                plan = self.plan()
                path = plan.directory/'manifest.json'
                value = install._json(path)
                value.update(change)
                install._write_json(path, value)
                with self.assertRaises(install.InstallError):
                    install._load_plan(path, require_helper=False)
        plan = self.plan()
        plan.helper.write_bytes(b'changed helper')
        with self.assertRaisesRegex(install.InstallError, 'helper checksum'):
            install._load_plan(plan.directory/'manifest.json', require_helper=False)

    def test_result_consumption_does_not_touch_preference_files(self):
        plan = self.plan()
        install._record(plan, 'failed', 'Test failure')
        self.assertEqual(install.consume_last_result()['message'], 'Test failure')
        self.assertIsNone(install.read_last_result())
        self.assertTrue(plan.result_path.exists())

    def test_job_result_excludes_another_attempt_and_pending_status(self):
        plan = self.plan()
        self.assertIsNone(install.read_job_result(plan.started_path))
        install._record(plan, 'waiting', 'Waiting')
        self.assertIsNone(install.read_job_result(plan.started_path))
        install._record(plan, 'success', 'Installed')
        value = install.read_job_result(plan.started_path)
        self.assertEqual(value['status'], 'success')
        self.assertEqual(value['to_version'], [1, 0, 6, 0])
        wrong = install._json(plan.result_path)
        wrong['token'] = '0'*32
        install._write_json(plan.result_path, wrong)
        install._write_json(install.UPDATE_ROOT/'last-result.json', wrong)
        self.assertIsNone(install.read_job_result(plan.started_path))

    def test_restart_uses_matching_final_record_when_legacy_helper_left_job_status_pending(self):
        plan = self.plan()
        install._record(plan, 'success', 'Installed and restarted')
        install._write_json(plan.result_path, {'schema': 1, 'token': plan.token, 'status': 'waiting'})
        self.assertEqual(install.read_job_result(plan.started_path)['status'], 'success')
        wrong = install._json(install.UPDATE_ROOT/'last-result.json')
        wrong['token'] = '0'*32
        install._write_json(install.UPDATE_ROOT/'last-result.json', wrong)
        self.assertIsNone(install.read_job_result(plan.started_path))

    def test_atomic_status_write_recovers_from_temporary_windows_sharing_lock(self):
        path = self.root/'status.json'
        path.write_text('{"status":"waiting"}')
        actual_replace = os.replace
        attempts = []
        def replace(source, destination):
            attempts.append(destination)
            if len(attempts) < 3:
                raise PermissionError('temporary sharing lock')
            actual_replace(source, destination)
        with patch.object(install.os, 'replace', side_effect=replace), patch.object(install.time, 'sleep'):
            install._write_json(path, {'status': 'success'})
        self.assertEqual(install._json(path), {'status': 'success'})
        self.assertEqual(len(attempts), 3)
        self.assertEqual(list(self.root.glob('status.json.tmp-*')), [])

    def test_permanent_status_file_lock_is_bounded_and_preserves_previous_record(self):
        path = self.root/'status.json'
        path.write_text('{"status":"waiting"}')
        with patch.object(install.os, 'replace', side_effect=PermissionError('locked')), \
                patch.object(install.time, 'monotonic', side_effect=[0, 2]):
            with self.assertRaises(PermissionError):
                install._write_json(path, {'status': 'success'})
        self.assertEqual(install._json(path), {'status': 'waiting'})
        self.assertEqual(list(self.root.glob('status.json.tmp-*')), [])


class WindowsProcessTests(unittest.TestCase):
    def test_independent_restart_gets_fresh_runtime_without_changing_parent_environment(self):
        environment_before = dict(os.environ)
        with patch.object(install.subprocess, 'Popen') as launch:
            install._launch(Path(sys.executable), ['--startup'])
        child_environment = launch.call_args.kwargs['env']
        self.assertEqual(child_environment['PYINSTALLER_RESET_ENVIRONMENT'], '1')
        self.assertEqual(dict(os.environ), environment_before)
        self.assertEqual({key: value for key, value in child_environment.items()
                          if key != 'PYINSTALLER_RESET_ENVIRONMENT'},
                         {key: value for key, value in environment_before.items()
                          if key != 'PYINSTALLER_RESET_ENVIRONMENT'})

    def test_native_process_identity_collects_and_waits_current_process_without_killing(self):
        manager = install.WindowsProcesses()
        handles = manager.collect(Path(sys.executable), required_pid=os.getpid())
        try:
            current = [handle for pid, handle in handles if pid == os.getpid()]
            self.assertEqual(len(current), 1)
            self.assertTrue(manager.alive(current[0]))
        finally:
            manager.close(handles)

    def test_native_version_reader_accepts_windows_versioned_binary(self):
        executable = Path(os.environ.get('WINDIR', r'C:\Windows'))/'System32'/'notepad.exe'
        value = install._file_version(executable)
        self.assertEqual(len(value), 4)
        self.assertGreater(value, (0, 0, 0, 0))


if __name__ == '__main__':
    unittest.main()
