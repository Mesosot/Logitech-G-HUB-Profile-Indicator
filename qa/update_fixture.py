"""Isolated packaged updater fixture, launched only by verify_packaged_update.py."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

BASE = Path(os.environ['GHUB_UPDATE_TEST_ROOT']).resolve()
os.environ['LOCALAPPDATA'] = str(BASE/'local')
if not getattr(sys, 'frozen', False):
    sys.path.insert(0, os.environ['GHUB_UPDATE_TEST_SOURCE'])

import app
import startup
try:
    import update_bootstrap
except ImportError:
    update_bootstrap = None  # The released v1.0.6 baseline predates source migration.
import update_install
import updates


def record(event, **fields):
    with (BASE/'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'event': event, 'pid': os.getpid(), **fields})+'\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply-update', type=Path)
    parser.add_argument('--bootstrap-update', type=Path)
    parser.add_argument('--update-ready', type=Path)
    parser.add_argument('--bootstrap-ready', type=Path)
    parser.add_argument('--test-source-relaunch', nargs=2)
    parser.add_argument('--startup', action='store_true')
    parser.add_argument('--port', type=int, default=9011)
    parser.add_argument('--db', type=Path, default=BASE/'custom settings.db')
    args = parser.parse_args()
    # Real installer transactions; only the startup registry is stubbed here.
    startup.startup_command = lambda: None
    startup.is_enabled = lambda: False
    startup.refresh_registration = lambda command: False
    if args.test_source_relaunch:
        interpreter, script = args.test_source_relaunch
        update_bootstrap._launch_source(Path(interpreter), [script])
        return
    if args.apply_update:
        raise SystemExit(update_install.apply_update(args.apply_update))
    if args.bootstrap_update:
        raise SystemExit(update_bootstrap.apply_update(args.bootstrap_update))
    version = (update_install._file_version(Path(sys.executable))[:3]
               if getattr(sys, 'frozen', False) else (1, 0, 6))
    app.VERSION = '.'.join(map(str, version))
    record('started', version=app.VERSION, frozen=bool(getattr(sys, 'frozen', False)),
           extraction=str(getattr(sys, '_MEIPASS', '')), args=sys.argv[1:])
    payload = json.loads((BASE/'release.json').read_text())
    def fixture_transfer(url, maximum, *, expected=None, target=None, **kwargs):
        if url == updates.LATEST_URL:
            data = json.dumps(payload).encode()
        else:
            selected = [asset for asset in payload['assets'] if asset['browser_download_url'] == url]
            if len(selected) != 1:
                raise AssertionError('Unexpected fixture request')
            data = (BASE/'assets'/selected[0]['name']).read_bytes()
            record('asset_download', name=selected[0]['name'])
        assert len(data) <= maximum
        assert expected is None or len(data) == expected
        if target is not None:
            target.write(data)
        return (None if target is not None else data), hashlib.sha256(data).hexdigest()

    updates._transfer = fixture_transfer
    app.webbrowser.open = lambda *a, **k: record('unexpected_browser')

    def worker(ui):
        while not ui.stop.is_set():
            ui.emit(('profile', {'id': 'test-profile', 'label': 'Desktop: Test',
                'device_count': 1, 'onboard': [], 'dpi_status': 'ok',
                'dpi': {'value': 2300, 'color': '#FF6400'}}, time.monotonic()))
            ui.stop.wait(.2)

    app.Indicator.worker = worker
    app.ctypes.windll.shcore.SetProcessDpiAwareness(1)
    ui = app.Indicator(SimpleNamespace(port=args.port, db=args.db,
        qa_window=True, smoke_seconds=0, startup=True))
    ui.root.withdraw()
    previous = None
    deadline = time.monotonic()+80
    restarted = args.update_ready or args.bootstrap_ready
    if restarted:
        ui.root.after(250, lambda: ui.acknowledge_update(restarted, bootstrap=bool(args.bootstrap_ready)))
    else:
        ui.root.after(150, lambda: ui.check_updates(manual=True))

    def observe():
        nonlocal previous
        status = ui.update_status.get()
        if status != previous:
            record('status', value=status)
            previous = status
        if not restarted and ui.update_release and not ui.installing_update:
            record('update_button', version=ui.update_release.version)
            ui.install_update()
        if restarted and 'installed' in status.lower() and 'restart' in status.lower():
            record('completed', version=app.VERSION, status=status,
                   anchor=list(ui.compact_anchor), port=args.port, db=str(args.db))
            ui.root.after(800, ui.quit)
            return
        if time.monotonic() >= deadline:
            record('timeout', status=status)
            ui.quit()
            return
        ui.root.after(100, observe)

    original_quit = ui.quit
    def quit_ui():
        record('quit', version=app.VERSION, status=ui.update_status.get())
        original_quit()
    ui.quit = quit_ui
    ui.root.after(100, observe)
    ui.root.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        record('error', kind=type(exc).__name__, message=str(exc))
        raise
