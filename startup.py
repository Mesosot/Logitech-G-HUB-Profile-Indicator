"""Opt-in Windows startup for the current user only; no administrator rights."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
import winreg

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
VALUE_NAME = 'GHubProfileIndicator'


def launch_command(port=9010, db=None):
    executable = Path(sys.executable).resolve()
    if getattr(sys, 'frozen', False):
        args = [str(executable)]
    else:
        pythonw = executable.with_name('pythonw.exe')
        args = [str(pythonw if pythonw.exists() else executable),
                str(Path(__file__).resolve().with_name('app.py'))]
    args += ['--port', str(port)]
    if db is not None:
        args += ['--db', str(Path(db).resolve())]
    # The app uses this marker to avoid repairing Run while processing logon.
    args.append('--startup')
    return subprocess.list2cmdline(args)


def _stored_command(key):
    value, kind = winreg.QueryValueEx(key, VALUE_NAME)
    if (kind == winreg.REG_SZ and isinstance(value, str) and value.strip()
            and '\0' not in value):
        return value
    return None


def startup_command(key_path=RUN_KEY):
    """Return the configured Run command, or None; no executable is launched.

    This reports our registration, not Windows' separate startup-app approval.
    It does not assume that a stored executable path still exists.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_QUERY_VALUE) as key:
            return _stored_command(key)
    except FileNotFoundError:
        return None


def is_enabled(key_path=RUN_KEY):
    """Whether this app has a nonempty Run registration for the current user."""
    return startup_command(key_path) is not None


def _validate_command(command):
    if not isinstance(command, str) or not command.strip():
        raise ValueError('The startup command must not be empty.')
    if '\0' in command:
        raise ValueError('The startup command contains an invalid null character.')
    if len(command) > 260:
        raise ValueError('The startup command is too long. Move the app to a shorter folder path and try again.')


def _command_args(command):
    """Parse Windows quoting without executing a command or invoking a shell."""
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    count = ctypes.c_int()
    # The API otherwise treats leading separators as an empty executable name.
    args = shell.CommandLineToArgvW(command.lstrip(' \t'), ctypes.byref(count))
    if not args:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [args[index] for index in range(count.value)]
    finally:
        kernel.LocalFree(ctypes.cast(args, ctypes.c_void_p))


def _prefix_length(args):
    # Source runs contain two paths. A frozen executable has just one.
    if (len(args) > 1 and Path(args[0]).name.lower() in ('python.exe', 'pythonw.exe')
            and Path(args[1]).name.lower() in ('app.py', 'app.pyw')):
        return 2
    return 1


def _moved_command(registered, replacement):
    previous = _command_args(registered)
    current = _command_args(replacement)
    old_options = previous[_prefix_length(previous):]
    new_prefix = current[:_prefix_length(current)]
    new_options = current[_prefix_length(current):]
    # An automatic move repair must not replace custom startup port/database options
    # with the defaults from an ordinary manual launch.
    options = old_options or new_options
    if '--startup' in new_options and '--startup' not in options:
        options = options + ['--startup']
    return subprocess.list2cmdline(new_prefix + options)


def refresh_registration(command, key_path=RUN_KEY):
    """Repair an enabled registration after moving the app; preserve opt-out.

    Missing, empty and unsupported registry values are left untouched. The
    Only the executable/script paths are replaced; stored launch arguments
    are preserved, using replacement defaults if no arguments were stored.
    The --startup marker is added when present on the replacement command.
    The complete result is validated before a write. Windows' independent
    startup-app approval is neither read nor changed by this module.
    Call this from a manual launch or user action, not from a Run logon launch.
    """
    try:
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, access) as key:
            registered = _stored_command(key)
            if registered is None:
                return False
            _validate_command(command)
            if registered == command:
                return True
            repaired = _moved_command(registered, command)
            _validate_command(repaired)
            if registered != repaired:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, repaired)
            return True
    except FileNotFoundError:
        return False


def set_enabled(enabled, command, key_path=RUN_KEY):
    if enabled:
        _validate_command(command)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
