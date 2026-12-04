"""Move a source run to the verified Windows app without replacing Python."""
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

import startup
import update_install as installer
from updates import _version, UpdateError

InstallError = installer.InstallError


@dataclass
class _Plan:
    directory: Path
    token: str
    staged: Path
    expected_sha256: str
    target: Path
    original_sha256: object
    helper: Path
    parent_pid: int
    interpreter: Path
    interpreter_sha256: str
    source_script: Path
    source_sha256: str
    restart_args: list
    current_version: tuple
    new_version: tuple
    startup_command: object

    @property
    def result_path(self): return self.directory/'result.json'
    @property
    def ready_path(self): return self.directory/'helper-ready.json'
    @property
    def started_path(self): return self.directory/'started.json'
    @property
    def cancel_path(self): return self.directory/'cancel.json'
    @property
    def backup(self): return self.target.with_name('GHubIndicator.before-bootstrap-'+self.token+'.exe')
    @property
    def pending(self): return self.target.with_name('.GHubIndicator.bootstrap-'+self.token+'.exe')


def _target():
    # Validate the original path before resolving; a junction must not silently
    # redirect the fixed per-user installation directory somewhere else.
    root = installer._local_path(installer.UPDATE_ROOT)
    return _unlinked(root.parent)/'app'/'GHubIndicator.exe'


def _unlinked(path):
    """Reject reparse points in the managed app directory, including ancestors."""
    path = installer._local_path(path)
    for candidate in (path, *path.parents):
        if candidate.exists() or candidate.is_symlink():
            info = candidate.stat(follow_symlinks=False)
            if candidate.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise InstallError('Linked application files or folders are not supported.')
    return path.resolve()


def _source(value):
    path = _unlinked(installer._local_path(value))
    if path.name.lower() not in ('app.py', 'app.pyw') or not path.is_file():
        raise InstallError('The source application script could not be verified.')
    return path


def _interpreter(value):
    path = _unlinked(installer._local_path(value))
    if path.name.lower() not in ('python.exe', 'pythonw.exe') or not path.is_file():
        raise InstallError('The source Python interpreter could not be verified.')
    return path


def _matching_source_command(command, interpreter, script):
    if not isinstance(command, str):
        return False
    try:
        args = startup._command_args(command)
        if len(args) < 2:
            return False
        registered = Path(args[0]).resolve()
        names = {'python.exe', 'pythonw.exe'}
        same_python = (os.path.normcase(str(registered)) == os.path.normcase(str(interpreter)) or
                       (registered.name.lower() in names and interpreter.name.lower() in names and
                        registered.is_file() and
                        os.path.normcase(str(registered.parent)) == os.path.normcase(str(interpreter.parent))))
        return (same_python and
                os.path.normcase(str(Path(args[1]).resolve())) == os.path.normcase(str(script)))
    except (ValueError, OSError):
        return False


def _prepare_job(staged_exe, expected_sha256, source_script, current_version, port, db):
    if getattr(sys, 'frozen', False):
        raise InstallError('Use the normal Windows app updater for an installed executable.')
    if not isinstance(expected_sha256, str) or not installer.SHA256.fullmatch(expected_sha256):
        raise InstallError('The update SHA-256 checksum is invalid.')
    staged = installer._staged_path(staged_exe)
    if staged.suffix.lower() != '.exe' or installer._hash(staged) != expected_sha256.lower():
        raise InstallError('The staged Windows update could not be verified.')
    script, interpreter = _source(source_script), _interpreter(sys.executable)
    target = _unlinked(_target())
    if target in (script, interpreter, staged):
        raise InstallError('The managed application path is invalid.')
    try:
        current = _version(current_version)+(0,)
    except UpdateError as exc:
        raise InstallError('The source application version is invalid.') from exc
    new = installer._file_version(staged)
    if new <= current or (target.exists() and new <= installer._file_version(target)):
        raise InstallError('The downloaded executable is not newer than the current application.')
    original = installer._hash(target) if target.exists() else None
    command = startup.startup_command()
    command = command if _matching_source_command(command, interpreter, script) else None
    token = uuid.uuid4().hex
    root = installer._local_path(installer.UPDATE_ROOT).resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = root/('bootstrap-'+token)
    directory.mkdir()
    helper = directory/'installer.exe'
    shutil.copyfile(staged, helper)
    if installer._hash(helper) != expected_sha256.lower():
        raise InstallError('The bootstrap helper copy could not be verified.')
    plan = _Plan(directory, token, staged, expected_sha256.lower(), target, original, helper,
                 os.getpid(), interpreter, installer._hash(interpreter), script,
                 installer._hash(script), installer._restart_args(port, db), current, new, command)
    installer._write_json(directory/'manifest.json', {
        'schema': 1, 'mode': 'source-bootstrap', 'token': token, 'created': time.time(),
        'staged': str(staged), 'expected_sha256': plan.expected_sha256, 'target': str(target),
        'original_sha256': original, 'helper': str(helper), 'parent_pid': plan.parent_pid,
        'interpreter': str(interpreter), 'interpreter_sha256': plan.interpreter_sha256,
        'source_script': str(script), 'source_sha256': plan.source_sha256,
        'restart_args': plan.restart_args, 'current_version': list(current),
        'new_version': list(new), 'startup_command': command})
    return plan


def begin_install(staged_exe, expected_sha256, *, source_script, current_version,
                  port=9010, db=None, ready_timeout=15):
    try:
        plan = _prepare_job(staged_exe, expected_sha256, source_script, current_version, port, db)
        process = installer._launch(plan.helper, ['--bootstrap-update', str(plan.directory/'manifest.json')])
        deadline = time.monotonic()+ready_timeout
        while time.monotonic() < deadline:
            if plan.ready_path.exists() and installer._json(plan.ready_path).get('token') == plan.token:
                return installer.InstallJob(process, plan.result_path, plan.directory)
            if process.poll() is not None:
                reason = installer._json(plan.result_path).get('message') if plan.result_path.exists() else None
                raise InstallError(reason or 'The Windows app installer could not start. The current app is still running.')
            time.sleep(.05)
        installer._write_json(plan.cancel_path, {'token': plan.token})
        raise InstallError('The installer did not become ready. The current app is still running.')
    except InstallError:
        raise
    except (OSError, ValueError) as exc:
        raise InstallError('Could not prepare the Windows application: '+str(exc)) from exc


def _load_plan(manifest_path, *, require_helper=True):
    path = installer._staged_path(manifest_path)
    value = installer._json(path)
    token = value.get('token')
    if (value.get('schema') != 1 or value.get('mode') != 'source-bootstrap' or
            not isinstance(token, str) or not installer.TOKEN.fullmatch(token) or
            path.name != 'manifest.json' or path.parent.name != 'bootstrap-'+token or
            path.parent.parent != installer.UPDATE_ROOT.resolve()):
        raise InstallError('The source update manifest is invalid.')
    created = value.get('created')
    if type(created) not in (int, float) or not 0 <= time.time()-created <= 3600:
        raise InstallError('This source update request has expired.')
    staged = installer._staged_path(value.get('staged'))
    helper = installer._staged_path(value.get('helper'))
    target = _unlinked(installer._local_path(value.get('target')))
    if target != _target() or helper != path.parent/'installer.exe' or staged.suffix.lower() != '.exe':
        raise InstallError('The source update contains an invalid application path.')
    interpreter, script = _interpreter(value.get('interpreter')), _source(value.get('source_script'))
    hashes = [value.get(name) for name in ('expected_sha256', 'interpreter_sha256', 'source_sha256')]
    original = value.get('original_sha256')
    if any(not isinstance(h, str) or not installer.SHA256.fullmatch(h) for h in hashes):
        raise InstallError('The source update contains an invalid checksum.')
    if original is not None and (not isinstance(original, str) or not installer.SHA256.fullmatch(original)):
        raise InstallError('The previous application checksum is invalid.')
    expected, interpreter_hash, source_hash = [h.lower() for h in hashes]
    if (installer._hash(helper) != expected or installer._hash(staged) != expected or
            installer._hash(interpreter) != interpreter_hash or installer._hash(script) != source_hash):
        raise InstallError('A source update file changed after verification.')
    parent = value.get('parent_pid')
    if type(parent) is not int or parent <= 0:
        raise InstallError('The source application process is invalid.')
    args = value.get('restart_args')
    if not isinstance(args, list) or len(args) not in (3, 5) or any(not isinstance(s, str) for s in args):
        raise InstallError('The source update restart options are invalid.')
    try:
        valid_args = installer._restart_args(int(args[1]), args[3] if len(args) == 5 else None)
    except (IndexError, ValueError):
        raise InstallError('The source update restart options are invalid.')
    if args != valid_args:
        raise InstallError('The source update restart options are invalid.')
    versions = [value.get(name) for name in ('current_version', 'new_version')]
    if any(not isinstance(v, list) or len(v) != 4 or
           any(type(n) is not int or not 0 <= n <= 65535 for n in v) for v in versions):
        raise InstallError('The source update version record is invalid.')
    current, new = map(tuple, versions)
    if new <= current or installer._file_version(staged) != new:
        raise InstallError('The downloaded executable is not the expected newer version.')
    command = value.get('startup_command')
    if command is not None and not _matching_source_command(command, interpreter, script):
        raise InstallError('The source startup registration is invalid.')
    if require_helper and (not getattr(sys, 'frozen', False) or Path(sys.executable).resolve() != helper):
        raise InstallError('The source update must run through its verified Windows helper.')
    return _Plan(path.parent, token, staged, expected, target,
                 original.lower() if original is not None else None, helper, parent,
                 interpreter, interpreter_hash, script, source_hash, args, current, new, command)


def _migrate_startup(plan):
    if plan.startup_command is None:
        return
    access = startup.winreg.KEY_QUERY_VALUE | startup.winreg.KEY_SET_VALUE
    try:
        with startup.winreg.OpenKey(startup.winreg.HKEY_CURRENT_USER, startup.RUN_KEY, 0, access) as key:
            if startup._stored_command(key) != plan.startup_command:
                return
            replacement = subprocess.list2cmdline([str(plan.target), *plan.restart_args])
            command = startup._moved_command(plan.startup_command, replacement)
            startup._validate_command(command)
            startup.winreg.SetValueEx(key, startup.VALUE_NAME, 0, startup.winreg.REG_SZ, command)
    except FileNotFoundError:
        pass


def _relaunch_source(plan, launch):
    if (installer._hash(plan.interpreter) != plan.interpreter_sha256 or
            installer._hash(plan.source_script) != plan.source_sha256):
        raise InstallError('The source application changed and was not relaunched.')
    # A real system Python must not inherit the helper's temporary DLL/Tk paths.
    # Keep the normal injected launch callback available to transaction fixtures.
    source_launch = _launch_source if launch is installer._launch else launch
    return source_launch(plan.interpreter, [str(plan.source_script), *plan.restart_args])


def _source_environment():
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    temporary = getattr(sys, '_MEIPASS', None)
    if not isinstance(temporary, str) or not temporary:
        return environment
    bundle = Path(temporary).resolve()

    def bundled(value):
        if not value:
            return False
        try:
            return installer._inside(Path(value.strip('"')).resolve(), bundle)
        except (OSError, ValueError):
            return False

    if 'PATH' in environment:
        environment['PATH'] = os.pathsep.join(part for part in environment['PATH'].split(os.pathsep)
                                                if not bundled(part))
    for name in ('TCL_LIBRARY', 'TK_LIBRARY'):
        if name in environment and bundled(environment[name]):
            del environment[name]
    return environment


def _launch_source(executable, args):
    """Launch external Python with its own DLL/Tcl runtime, restoring our DLL path."""
    environment = _source_environment()
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetDllDirectoryW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
    kernel.GetDllDirectoryW.restype = wintypes.DWORD
    kernel.SetDllDirectoryW.argtypes = [wintypes.LPCWSTR]
    kernel.SetDllDirectoryW.restype = wintypes.BOOL
    previous = ctypes.create_unicode_buffer(32768)
    count = kernel.GetDllDirectoryW(len(previous), previous)
    if count >= len(previous):
        raise InstallError('The helper DLL directory could not be read safely.')
    if not kernel.SetDllDirectoryW(None):
        raise InstallError('Windows could not prepare the source Python runtime.')
    try:
        return subprocess.Popen([str(executable), *args], cwd=str(Path(executable).parent),
                                shell=False, close_fds=True, startupinfo=info, env=environment)
    finally:
        if not kernel.SetDllDirectoryW(previous.value if count else None):
            raise InstallError('Windows could not restore the update helper DLL directory.')


def _apply_plan(plan, *, processes=None, launch=None, wait_timeout=30, launch_timeout=20):
    processes, launch = processes or installer.WindowsProcesses(), launch or installer._launch
    handles, replaced, parent_exited = [], False, False
    try:
        _unlinked(plan.target)
        if plan.cancel_path.exists():
            raise InstallError('The source update was cancelled before installation.')
        if installer._hash(plan.staged) != plan.expected_sha256:
            raise InstallError('The staged Windows application changed after verification.')
        all_python = processes.collect(plan.interpreter, required_pid=plan.parent_pid)
        parents = [(pid, handle) for pid, handle in all_python if pid == plan.parent_pid]
        handles = list(parents)
        processes.close([(pid, handle) for pid, handle in all_python if pid != plan.parent_pid])
        if not handles:
            raise InstallError('The source application process could not be verified.')
        handles.extend(processes.collect(plan.target))
        installer._record(plan, 'waiting', 'Waiting for the source indicator to close.')
        installer._write_json(plan.ready_path, {'token': plan.token})
        deadline = time.monotonic()+wait_timeout
        while True:
            parent_exited = not any(processes.alive(handle) for _, handle in parents)
            if plan.cancel_path.exists():
                raise InstallError('The source update was cancelled before installation.')
            if not any(processes.alive(handle) for _, handle in handles):
                more = processes.collect(plan.target)
                if not more:
                    break
                handles.extend(more)
            if time.monotonic() >= deadline:
                raise InstallError('The current indicator did not close. No application files were changed.')
            time.sleep(.1)
        _unlinked(plan.target)
        if plan.original_sha256 is None:
            if plan.target.exists():
                raise InstallError('An application appeared in the installation folder; no files were replaced.')
        elif not plan.target.is_file() or installer._hash(plan.target) != plan.original_sha256:
            raise InstallError('The previous Windows application changed while the update was waiting.')
        plan.target.parent.mkdir(parents=True, exist_ok=True)
        if plan.original_sha256 is not None:
            installer._copy_verified(plan.target, plan.backup, plan.original_sha256)
        installer._copy_verified(plan.staged, plan.pending, plan.expected_sha256)
        os.replace(plan.pending, plan.target)
        replaced = True
        process = launch(plan.target, plan.restart_args+['--bootstrap-ready', str(plan.started_path)])
        installer._await_started(plan, process, launch_timeout)
        note = ''
        try:
            _migrate_startup(plan)
        except (OSError, ValueError):
            note = ' The enabled source startup entry could not be moved; check the startup option.'
        installer._record(plan, 'success', 'The Windows app was installed and restarted.'+note,
                          backup=str(plan.backup) if plan.original_sha256 else None)
        return 0
    except Exception as exc:
        message = str(exc)
        if replaced:
            try:
                current = processes.collect(plan.target)
                try:
                    if current:
                        processes.request_close(current)
                        end = time.monotonic()+5
                        while any(processes.alive(h) for _, h in current) and time.monotonic() < end:
                            time.sleep(.1)
                        if any(processes.alive(h) for _, h in current):
                            installer._record(plan, 'needs_attention', message+' The new app is still running; previous files were retained.')
                            return 1
                finally:
                    processes.close(current)
                if installer._hash(plan.target) != plan.expected_sha256:
                    raise InstallError('The new application changed and was not removed.')
                if plan.original_sha256 is not None:
                    if installer._hash(plan.backup) != plan.original_sha256:
                        raise InstallError('The previous Windows app backup could not be verified.')
                    os.replace(plan.backup, plan.target)
                else:
                    plan.target.unlink()
                _relaunch_source(plan, launch)
                installer._record(plan, 'rolled_back', message+' The source app has been relaunched.')
                return 1
            except Exception as rollback:
                installer._record(plan, 'needs_attention', message+' Could not finish recovery: '+str(rollback))
                return 1
        installer._record(plan, 'failed', message)
        if parent_exited:
            try:
                _relaunch_source(plan, launch)
            except (OSError, InstallError):
                pass
        return 1
    finally:
        processes.close(handles)


def apply_update(manifest_path):
    try:
        return _apply_plan(_load_plan(manifest_path))
    except (OSError, ValueError, InstallError):
        return 1


def mark_started(path):
    path = installer._staged_path(path, exists=False)
    if path.name != 'started.json':
        raise InstallError('The source update acknowledgement path is invalid.')
    plan = _load_plan(path.parent/'manifest.json', require_helper=False)
    if not getattr(sys, 'frozen', False) or Path(sys.executable).resolve() != plan.target:
        raise InstallError('Only the installed Windows app can confirm source migration.')
    if installer._hash(plan.target) != plan.expected_sha256:
        raise InstallError('The installed Windows app checksum does not match.')
    installer._write_json(path, {'token': plan.token, 'pid': os.getpid(), 'sha256': plan.expected_sha256})


def read_job_result(path):
    path = installer._staged_path(path, exists=False)
    if path.name != 'started.json':
        raise InstallError('The source update acknowledgement path is invalid.')
    plan = _load_plan(path.parent/'manifest.json', require_helper=False)
    return installer._job_result(plan)
