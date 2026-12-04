"""Replace this portable EXE using a verified copy of its own installer helper.

No shell, PowerShell policy changes, elevation, settings edits or process kills.
The UI starts begin_install(), then quits only after the helper is ready.
"""
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

UPDATE_ROOT = Path(os.environ.get('LOCALAPPDATA', '.'))/'GHubIndicator'/'updates'
FINAL_STATES = frozenset(('success', 'rolled_back', 'failed', 'needs_attention'))
SHA256 = re.compile(r'[0-9a-fA-F]{64}\Z')
TOKEN = re.compile(r'[0-9a-f]{32}\Z')


class InstallError(Exception):
    """A human-readable local installation failure."""


@dataclass
class InstallJob:
    process: object
    result_path: Path
    job_dir: Path


@dataclass
class _Plan:
    directory: Path
    token: str
    staged: Path
    expected_sha256: str
    target: Path
    original_sha256: str
    helper: Path
    parent_pid: int
    restart_args: list
    current_version: tuple
    new_version: tuple

    @property
    def result_path(self):
        return self.directory/'result.json'

    @property
    def ready_path(self):
        return self.directory/'helper-ready.json'

    @property
    def started_path(self):
        return self.directory/'started.json'

    @property
    def cancel_path(self):
        return self.directory/'cancel.json'

    @property
    def backup(self):
        return self.target.with_name(self.target.stem+'.before-update-'+self.token+'.exe')

    @property
    def pending(self):
        return self.target.with_name('.'+self.target.stem+'.update-'+self.token+'.exe')


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


class _VersionInfo(c.Structure):
    _fields_ = [(name, w.DWORD) for name in ('signature', 'structure', 'file_ms', 'file_ls',
        'product_ms', 'product_ls', 'flags_mask', 'flags', 'os', 'type', 'subtype', 'date_ms', 'date_ls')]


def _file_version(path):
    api = c.WinDLL('version', use_last_error=True)
    api.GetFileVersionInfoSizeW.argtypes = [w.LPCWSTR, c.POINTER(w.DWORD)]
    api.GetFileVersionInfoSizeW.restype = w.DWORD
    api.GetFileVersionInfoW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p]
    api.VerQueryValueW.argtypes = [c.c_void_p, w.LPCWSTR, c.POINTER(c.c_void_p), c.POINTER(w.UINT)]
    ignored = w.DWORD()
    size = api.GetFileVersionInfoSizeW(str(path), c.byref(ignored))
    if not size or size > 1024*1024:
        raise InstallError('The update executable does not contain usable Windows version information.')
    data = c.create_string_buffer(size)
    if not api.GetFileVersionInfoW(str(path), 0, size, data):
        raise InstallError('Windows could not read the update executable version.')
    value, length = c.c_void_p(), w.UINT()
    if not api.VerQueryValueW(data, '\\', c.byref(value), c.byref(length)) or length.value < c.sizeof(_VersionInfo):
        raise InstallError('The update executable version is invalid.')
    info = c.cast(value, c.POINTER(_VersionInfo)).contents
    if info.signature != 0xfeef04bd:
        raise InstallError('The update executable version is invalid.')
    return (info.file_ms >> 16, info.file_ms & 65535, info.file_ls >> 16, info.file_ls & 65535)


def _inside(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _local_path(value):
    if not isinstance(value, (str, Path)) or '\0' in str(value):
        raise InstallError('The update contains an invalid local path.')
    path = Path(value)
    if not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ':':
        raise InstallError('Updates require an absolute path on a local Windows drive.')
    return path


def _staged_path(value, *, exists=True):
    raw = _local_path(value)
    root = _local_path(UPDATE_ROOT).resolve()
    path = raw.resolve()
    if not _inside(path, root) or path == root:
        raise InstallError('The update file is outside the indicator staging folder.')
    # Do not follow links/junctions inside this app's staging directory.
    candidate = raw
    while True:
        if candidate.exists():
            info = candidate.stat(follow_symlinks=False)
            if candidate.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise InstallError('Linked update files or folders are not supported.')
        if candidate == root or candidate.parent == candidate:
            break
        candidate = candidate.parent
    if exists and not path.is_file():
        raise InstallError('The staged update file is missing.')
    return path


def _json(path):
    path = Path(path)
    if path.stat().st_size > 65536:
        raise InstallError('The local update record is too large.')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise InstallError('The local update record is invalid.')
    return value


def _write_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        deadline = time.monotonic()+1
        while True:
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                # A reader or scanner may briefly deny replacement on Windows.
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.025)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _restart_args(port, db):
    if type(port) is not int or not 1 <= port <= 65535:
        raise InstallError('The current G HUB port is invalid.')
    result = ['--port', str(port)]
    if db is not None:
        result += ['--db', str(_local_path(db).resolve())]
    return result+['--startup']


def _launch(executable, args):
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    # This process must outlive the current onefile runtime. Use PyInstaller's
    # public restart switch so it owns a fresh extraction directory.
    environment = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    return subprocess.Popen([str(executable), *args], cwd=str(Path(executable).parent),
                            shell=False, close_fds=True, startupinfo=info, env=environment)


def _record(plan, status, message, **extra):
    value = {'schema': 1, 'token': plan.token, 'status': status,
             'message': message, 'time': time.time(),
             'from_version': list(plan.current_version), 'to_version': list(plan.new_version), **extra}
    for path in ([plan.result_path, UPDATE_ROOT/'last-result.json'] if status in FINAL_STATES
                 else [plan.result_path]):
        try:
            _write_json(path, value)
        except OSError:
            pass  # Logging must never prevent restoring/restarting the previous app.
    return value


def read_last_result():
    try:
        value = _json(UPDATE_ROOT/'last-result.json')
        return value if value.get('schema') == 1 and value.get('status') in FINAL_STATES else None
    except (OSError, ValueError, InstallError):
        return None


def consume_last_result():
    value = read_last_result()
    if value is not None:
        try:
            (UPDATE_ROOT/'last-result.json').unlink()
        except FileNotFoundError:
            pass
    return value


def _prepare_job(staged_exe, expected_sha256, port, db):
    if not getattr(sys, 'frozen', False):
        raise InstallError('Automatic installation is available in the Windows app. Update the source from GitHub instead.')
    if not isinstance(expected_sha256, str) or not SHA256.fullmatch(expected_sha256):
        raise InstallError('The update SHA-256 checksum is invalid.')
    target = _local_path(sys.executable).resolve()
    if target.suffix.lower() != '.exe' or not target.is_file():
        raise InstallError('The currently running indicator executable could not be verified.')
    root = _local_path(UPDATE_ROOT).resolve()
    if _inside(target, root):
        raise InstallError('Run the installed indicator before updating it.')
    staged = _staged_path(staged_exe)
    if staged.suffix.lower() != '.exe' or staged == target:
        raise InstallError('The staged Windows update is invalid.')
    if _hash(staged) != expected_sha256.lower():
        raise InstallError('The staged update checksum does not match. Download the update again.')
    current_version, new_version = _file_version(target), _file_version(staged)
    if new_version <= current_version:
        raise InstallError('The downloaded executable is not newer than the installed version.')
    args = _restart_args(port, db)
    root.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    directory = root/('install-'+token)
    directory.mkdir()
    helper = directory/'installer.exe'
    original = _hash(target)
    shutil.copyfile(target, helper)
    if _hash(helper) != original:
        raise InstallError('The update helper copy could not be verified.')
    plan = _Plan(directory, token, staged, expected_sha256.lower(), target, original,
                 helper, os.getpid(), args, current_version, new_version)
    _write_json(directory/'manifest.json', {
        'schema': 1, 'token': token, 'created': time.time(),
        'staged': str(staged), 'expected_sha256': plan.expected_sha256,
        'target': str(target), 'original_sha256': original,
        'helper': str(helper), 'parent_pid': plan.parent_pid, 'restart_args': args,
        'current_version': list(current_version), 'new_version': list(new_version)})
    return plan


def begin_install(staged_exe, expected_sha256, *, port=9010, db=None, ready_timeout=15):
    """Start a detached helper and wait for its validation acknowledgement.

    Call from the update worker. Quit the UI only after this returns successfully.
    A timeout cancels the helper; it must never become a delayed surprise update.
    """
    try:
        plan = _prepare_job(staged_exe, expected_sha256, port, db)
        process = _launch(plan.helper, ['--apply-update', str(plan.directory/'manifest.json')])
        deadline = time.monotonic()+ready_timeout
        while time.monotonic() < deadline:
            if plan.ready_path.exists():
                ready = _json(plan.ready_path)
                if ready.get('token') == plan.token:
                    return InstallJob(process, plan.result_path, plan.directory)
            if process.poll() is not None:
                reason = _json(plan.result_path).get('message') if plan.result_path.exists() else None
                raise InstallError(reason or 'The update helper could not start. The current app is still running.')
            time.sleep(.05)
        _write_json(plan.cancel_path, {'token': plan.token})
        raise InstallError('The update helper did not become ready. The current app is still running.')
    except InstallError:
        raise
    except (OSError, ValueError) as exc:
        raise InstallError('Could not prepare the local update: '+str(exc)) from exc


def _load_plan(manifest_path, *, require_helper=True):
    path = _staged_path(manifest_path)
    value = _json(path)
    token = value.get('token')
    if (value.get('schema') != 1 or not isinstance(token, str) or not TOKEN.fullmatch(token)
            or path.name != 'manifest.json' or path.parent.name != 'install-'+token
            or path.parent.parent != UPDATE_ROOT.resolve()):
        raise InstallError('The local update manifest is invalid.')
    created = value.get('created')
    if type(created) not in (int, float) or not 0 <= time.time()-created <= 3600:
        raise InstallError('This local update request has expired.')
    staged = _staged_path(value.get('staged'))
    target = _local_path(value.get('target')).resolve()
    helper = _staged_path(value.get('helper'))
    if (target.suffix.lower() != '.exe' or _inside(target, UPDATE_ROOT.resolve()) or
            helper != path.parent/'installer.exe' or staged.suffix.lower() != '.exe'):
        raise InstallError('The update manifest contains an invalid application path.')
    expected, original = value.get('expected_sha256'), value.get('original_sha256')
    if not all(isinstance(s, str) and SHA256.fullmatch(s) for s in (expected, original)):
        raise InstallError('The update manifest checksum is invalid.')
    parent = value.get('parent_pid')
    if type(parent) is not int or parent <= 0:
        raise InstallError('The updater parent process is invalid.')
    args = value.get('restart_args')
    if not isinstance(args, list) or len(args) not in (3, 5) or any(not isinstance(s, str) for s in args):
        raise InstallError('The update restart options are invalid.')
    try:
        expected_args = _restart_args(int(args[1]), args[3] if len(args) == 5 else None)
    except (ValueError, IndexError):
        raise InstallError('The update restart options are invalid.')
    if args != expected_args:
        raise InstallError('The update restart options are invalid.')
    if require_helper and (not getattr(sys, 'frozen', False) or Path(sys.executable).resolve() != helper):
        raise InstallError('This update must be applied by its own verified helper.')
    if _hash(helper) != original.lower():
        raise InstallError('The update helper checksum does not match.')
    versions = [value.get(name) for name in ('current_version', 'new_version')]
    if any(not isinstance(v, list) or len(v) != 4 or
           any(type(n) is not int or not 0 <= n <= 65535 for n in v) for v in versions):
        raise InstallError('The update version record is invalid.')
    current_version, new_version = map(tuple, versions)
    if new_version <= current_version:
        raise InstallError('The downloaded executable is not newer than the installed version.')
    return _Plan(path.parent, token, staged, expected.lower(), target, original.lower(), helper,
                 parent, args, current_version, new_version)


def mark_started(path):
    """Acknowledge that the new app reached its initialized Windows overlay."""
    path = _staged_path(path, exists=False)
    if path.name != 'started.json':
        raise InstallError('The update acknowledgement path is invalid.')
    plan = _load_plan(path.parent/'manifest.json', require_helper=False)
    if not getattr(sys, 'frozen', False) or Path(sys.executable).resolve() != plan.target:
        raise InstallError('Only the installed updated app can confirm startup.')
    if _hash(plan.target) != plan.expected_sha256:
        raise InstallError('The installed update checksum does not match.')
    _write_json(path, {'token': plan.token, 'pid': os.getpid(), 'sha256': plan.expected_sha256})


def read_job_result(started_path):
    """Return this restart's final result, excluding any previous update attempt."""
    path = _staged_path(started_path, exists=False)
    if path.name != 'started.json':
        raise InstallError('The update acknowledgement path is invalid.')
    plan = _load_plan(path.parent/'manifest.json', require_helper=False)
    return _job_result(plan)


def _job_result(plan):
    # Older helpers can miss one of their two atomic status writes when Windows
    # briefly locks a file. Accept either final record only for this exact job.
    for path in (plan.result_path, UPDATE_ROOT/'last-result.json'):
        try:
            value = _json(path)
        except (OSError, ValueError, InstallError):
            continue
        if (value.get('schema') == 1 and value.get('token') == plan.token and
                value.get('status') in FINAL_STATES):
            return value
    return None


class _ProcessEntry(c.Structure):
    _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                ('heap', c.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                ('name', w.WCHAR*260)]


class WindowsProcesses:
    """Hold real process handles so PID reuse cannot turn a wait into another app."""
    def __init__(self):
        self.kernel = c.WinDLL('kernel32', use_last_error=True)
        k = self.kernel
        k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        k.CreateToolhelp32Snapshot.restype = w.HANDLE
        k.Process32FirstW.argtypes = [w.HANDLE, c.POINTER(_ProcessEntry)]
        k.Process32NextW.argtypes = [w.HANDLE, c.POINTER(_ProcessEntry)]
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.OpenProcess.restype = w.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.WaitForSingleObject.restype = w.DWORD
        k.CloseHandle.argtypes = [w.HANDLE]

    def collect(self, target, required_pid=None):
        target = os.path.normcase(str(Path(target).resolve()))
        snapshot = self.kernel.CreateToolhelp32Snapshot(2, 0)
        if snapshot == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        handles = []
        try:
            entry = _ProcessEntry()
            entry.size = c.sizeof(entry)
            more = self.kernel.Process32FirstW(snapshot, c.byref(entry))
            while more:
                if entry.name.lower() == Path(target).name.lower():
                    handle = self.kernel.OpenProcess(0x1000 | 0x100000, False, entry.pid)
                    if handle:
                        image, count = c.create_unicode_buffer(32768), w.DWORD(32768)
                        if (self.kernel.QueryFullProcessImageNameW(handle, 0, image, c.byref(count)) and
                                os.path.normcase(str(Path(image.value).resolve())) == target):
                            handles.append((entry.pid, handle))
                        else:
                            self.kernel.CloseHandle(handle)
                more = self.kernel.Process32NextW(snapshot, c.byref(entry))
        finally:
            self.kernel.CloseHandle(snapshot)
        if required_pid is not None and not any(pid == required_pid for pid, _ in handles):
            self.close(handles)
            raise InstallError('The running indicator process did not match the update target.')
        return handles

    def alive(self, handle):
        status = self.kernel.WaitForSingleObject(handle, 0)
        if status == 0xffffffff:
            raise c.WinError(c.get_last_error())
        return status == 258

    def close(self, handles):
        for _, handle in handles:
            self.kernel.CloseHandle(handle)

    def request_close(self, handles):
        pids = {pid for pid, _ in handles}
        user = c.WinDLL('user32', use_last_error=True)
        user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user.IsWindowVisible.argtypes = [w.HWND]
        callback_type = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        @callback_type
        def visit(hwnd, _):
            pid = w.DWORD()
            user.GetWindowThreadProcessId(hwnd, c.byref(pid))
            if pid.value in pids and user.IsWindowVisible(hwnd):
                user.PostMessageW(hwnd, 0x10, 0, 0)
            return True
        user.EnumWindows(visit, 0)


def _wait_existing(plan, processes, handles, deadline):
    while True:
        if plan.cancel_path.exists():
            raise InstallError('The update was cancelled before installation.')
        if not any(processes.alive(handle) for _, handle in handles):
            more = processes.collect(plan.target)
            if not more:
                return
            handles.extend(more)
        if time.monotonic() >= deadline:
            raise InstallError('The indicator did not close in time. No application files were changed.')
        time.sleep(.1)


def _copy_verified(source, destination, checksum):
    # Exclusive creation avoids overwriting a pre-existing backup or pending file.
    with Path(source).open('rb') as read, Path(destination).open('xb') as write:
        shutil.copyfileobj(read, write, 1024*1024)
        write.flush()
        os.fsync(write.fileno())
    if _hash(destination) != checksum:
        raise InstallError('The copied update file failed checksum verification.')


def _await_started(plan, process, timeout):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if plan.started_path.exists():
            value = _json(plan.started_path)
            if value.get('token') == plan.token and value.get('sha256') == plan.expected_sha256:
                return
        if process.poll() is not None:
            raise InstallError('The new version exited before its window was ready.')
        time.sleep(.1)
    raise InstallError('The new version did not confirm that its window was ready.')


def _apply_plan(plan, *, processes=None, launch=None, wait_timeout=30, launch_timeout=20):
    """Core operation, injectable for isolated tests; public entry validates context."""
    processes, launch = processes or WindowsProcesses(), launch or _launch
    handles, replaced, parent_exited = [], False, False
    try:
        if plan.cancel_path.exists():
            raise InstallError('The update was cancelled before installation.')
        if _hash(plan.staged) != plan.expected_sha256 or _hash(plan.target) != plan.original_sha256:
            raise InstallError('An application file changed since the update was prepared.')
        if (_file_version(plan.staged) != plan.new_version or
                _file_version(plan.target) != plan.current_version or plan.new_version <= plan.current_version):
            raise InstallError('The staged update version did not match the prepared newer version.')
        handles = processes.collect(plan.target, required_pid=plan.parent_pid)
        _record(plan, 'waiting', 'Waiting for the current indicator to close.')
        _write_json(plan.ready_path, {'token': plan.token})
        _wait_existing(plan, processes, handles, time.monotonic()+wait_timeout)
        parent_exited = True
        if _hash(plan.target) != plan.original_sha256:
            raise InstallError('The installed app changed while the update was waiting.')
        _copy_verified(plan.target, plan.backup, plan.original_sha256)
        _copy_verified(plan.staged, plan.pending, plan.expected_sha256)
        os.replace(plan.pending, plan.target)
        replaced = True
        if _hash(plan.target) != plan.expected_sha256:
            raise InstallError('The installed update failed checksum verification.')
        process = launch(plan.target, plan.restart_args+['--update-ready', str(plan.started_path)])
        _await_started(plan, process, launch_timeout)
        _record(plan, 'success', 'The update was installed and the indicator restarted.', backup=str(plan.backup))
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
                            _record(plan, 'needs_attention', message+' The new app is still running; the previous version is saved beside it.',
                                    backup=str(plan.backup))
                            return 1
                finally:
                    processes.close(current)
                if _hash(plan.backup) != plan.original_sha256:
                    raise InstallError('The previous-version backup could not be verified.')
                os.replace(plan.backup, plan.target)
                _record(plan, 'rolled_back', message+' The previous version has been restored.')
                launch(plan.target, plan.restart_args)
                return 1
            except Exception as rollback:
                _record(plan, 'needs_attention', message+' Could not finish restoring the previous version: '+str(rollback),
                        backup=str(plan.backup))
                return 1
        _record(plan, 'failed', message)
        if parent_exited:
            try:
                launch(plan.target, plan.restart_args)
            except OSError:
                pass
        return 1
    finally:
        processes.close(handles)


def apply_update(manifest_path):
    """Hidden helper entry point; call before the normal UI/single-instance mutex."""
    try:
        plan = _load_plan(manifest_path)
        return _apply_plan(plan)
    except (OSError, ValueError, InstallError):
        return 1
