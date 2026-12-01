"""Open the installed G HUB UI using its normal single-instance entry point."""
import os
from pathlib import Path
import subprocess
import winreg


class LaunchError(Exception):
    """A message suitable for showing when G HUB cannot be opened."""


def _app_path_candidates():
    key_path = r'Software\Microsoft\Windows\CurrentVersion\App Paths\lghub.exe'
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key_path, 0, winreg.KEY_QUERY_VALUE | view) as key:
                    value, kind = winreg.QueryValueEx(key, '')
                if isinstance(value, str) and kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                    yield os.path.expandvars(value)
            except OSError:
                continue


def _installed_file(candidate):
    # An App Paths value must be a local, absolute executable path, not a command
    # line. In particular, never search the current directory or executable PATH.
    text = str(candidate).strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1]
    path = Path(text)
    if (not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ':'
            or path.name.lower() != 'lghub.exe'):
        return None
    try:
        return path.resolve() if path.is_file() else None
    except OSError:
        return None


def find_ghub():
    """Resolve a normal installation first, then Windows' registered App Paths."""
    for name in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
        folder = os.environ.get(name)
        if folder:
            path = _installed_file(Path(folder)/'LGHUB'/'lghub.exe')
            if path:
                return path
    for candidate in _app_path_candidates():
        path = _installed_file(candidate)
        if path:
            return path
    raise LaunchError('Logitech G HUB could not be found. Check that it is installed, then try again.')


def open_ghub():
    """Launch/reveal G HUB; no profile, mouse settings or agent requests are changed.

    The installed UI's main.js uses Electron's single-instance handler. A normal
    second invocation opens its existing window; --background deliberately does
    not. Therefore this helper passes no undocumented flags or URL protocols.
    """
    executable = find_ghub()
    try:
        return subprocess.Popen([str(executable)], cwd=str(executable.parent),
                                shell=False, close_fds=True)
    except OSError as exc:
        raise LaunchError('Windows could not open Logitech G HUB: ' + str(exc)) from exc
