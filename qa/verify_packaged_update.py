"""Build two test EXEs and exercise real download/install/restart in disposable folders.

Run on Windows with the app dependencies and PyInstaller installed:
    python qa/verify_packaged_update.py
No installed app, startup registration or user preferences are changed.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tarfile
import time
import zipfile

REPO = Path(__file__).resolve().parents[1]
ASSETS = ('Logitech-G-HUB-Profile-Indicator-Windows-x64.zip',
          'Logitech-G-HUB-Profile-Indicator-SHA256SUMS.txt')
URL = 'https://github.com/Mesosot/Logitech-G-HUB-Profile-Indicator'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(root, version, source_repo=REPO):
    folder = root/version
    folder.mkdir()
    resource = folder/'version.txt'
    resource.write_text((REPO/'version_info.txt').read_text().replace(
        '(1, 0, 7, 0)', '('+', '.join(version.split('.'))+', 0)').replace(
        '1.0.7', version), encoding='utf-8')
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
        '--name', 'GHubIndicator', '--paths', str(source_repo), '--version-file', str(resource),
        '--distpath', str(folder), '--workpath', str(folder/'build'),
        '--specpath', str(folder), str(REPO/'qa/update_fixture.py')]
    with (folder/'build.log').open('w') as log:
        subprocess.run(command, cwd=source_repo, stdout=log, stderr=subprocess.STDOUT, check=True)
    return folder/'GHubIndicator.exe'


def verify(case, old, new, source=False):
    case.mkdir()
    local = case/'local'/'GHubIndicator'
    local.mkdir(parents=True)
    preferences = {'x': 670, 'y': 240, 'tray': False, 'auto_updates': False,
                   'notifications': False}
    (local/'config.json').write_text(json.dumps(preferences))
    assets = case/'assets'
    assets.mkdir()
    with zipfile.ZipFile(assets/ASSETS[0], 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(new, 'Logitech-G-HUB-Profile-Indicator-1.0.7/GHubIndicator.exe')
    (assets/ASSETS[1]).write_text(digest(new)+'  GHubIndicator.exe\n'+
        digest(assets/ASSETS[0])+'  '+ASSETS[0]+'\n')
    release = {'draft': False, 'prerelease': False, 'tag_name': 'v1.0.7',
               'html_url': URL+'/releases/tag/v1.0.7', 'assets': []}
    for name in ASSETS:
        item = assets/name
        release['assets'].append({'name': name, 'state': 'uploaded', 'size': item.stat().st_size,
            'digest': 'sha256:'+digest(item),
            'browser_download_url': URL+'/releases/download/v1.0.7/'+name})
    (case/'release.json').write_text(json.dumps(release))
    environment = dict(os.environ, GHUB_UPDATE_TEST_ROOT=str(case),
                       GHUB_UPDATE_TEST_SOURCE=str(REPO), PYINSTALLER_RESET_ENVIRONMENT='1')
    if source:
        command = [sys.executable, str(REPO/'qa/update_fixture.py')]
        target = local/'app/GHubIndicator.exe'
    else:
        target = case/'installed/GHubIndicator.exe'
        target.parent.mkdir()
        shutil.copy2(old, target)
        command = [str(target)]
    old_process = subprocess.Popen(command, env=environment, creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic()+105
    events = []
    while time.monotonic() < deadline:
        report = case/'events.jsonl'
        if report.exists():
            events = [json.loads(line) for line in report.read_text().splitlines() if line]
            if any(row['event'] in ('completed', 'error', 'timeout') for row in events):
                break
        time.sleep(.2)
    errors = [row for row in events if row['event'] in ('error', 'timeout', 'unexpected_browser')]
    assert not errors, errors
    completed = [row for row in events if row['event'] == 'completed']
    assert len(completed) == 1, events
    old_process.wait(timeout=15)
    result = completed[0]
    assert result['version'] == '1.0.7' and result['anchor'] == [670, 240], result
    assert result['port'] == 9011 and result['db'] == str(case/'custom settings.db'), result
    assert target.is_file() and digest(target) == digest(new)
    assert not (local/'config.json').read_text() == ''
    restored = json.loads((local/'config.json').read_text())
    assert all(restored[key] == value for key, value in preferences.items()), restored
    starts = [row for row in events if row['event'] == 'started']
    assert len(starts) == 2 and starts[0]['pid'] != starts[1]['pid'], starts
    if not source:
        assert starts[0]['extraction'] != starts[1]['extraction'], starts
        assert any(target.parent.glob('GHubIndicator.before-update-*.exe'))
    return {'mode': 'source' if source else 'packaged', 'version': result['version'],
            'download_install_restart': True, 'preferences_preserved': True,
            'different_process': True, 'browser_opened': False}


def main():
    # Retain reports/build logs for inspection; every target is under this new folder.
    root = Path(tempfile.mkdtemp(prefix='ghub-packaged-update-')).resolve()
    print('Test artifacts: '+str(root), flush=True)
    baseline = root/'released-source-1.0.6'
    baseline.mkdir()
    archived = subprocess.check_output(['git', 'archive', 'v1.0.6'], cwd=REPO)
    with tarfile.open(fileobj=io.BytesIO(archived)) as archive:
        archive.extractall(baseline, filter='data')
    old = build(root, '1.0.6', baseline)
    new = build(root, '1.0.7')
    records = []
    for source in (False, True):
        result = verify(root/('source' if source else 'packaged'), old, new, source)
        records.append(result)
        print(json.dumps(result), flush=True)
    # Exercise external Python/Tk from a frozen helper after that helper exits.
    recovery = root/'source-recovery'
    recovery.mkdir()
    script = recovery/'app.py'
    script.write_text('''import json, os, time, tkinter as tk
from pathlib import Path
root=tk.Tk(); root.withdraw()
def ready():
    tk.Label(root,text='Recovered').pack(); root.update_idletasks()
    (Path(__file__).parent/'ready.json').write_text(json.dumps({
        'tk_initialized':True,'time':time.time(),'tcl':os.environ.get('TCL_LIBRARY'),
        'tk':os.environ.get('TK_LIBRARY')}))
    root.destroy()
root.after(2000,ready); root.mainloop()
''', encoding='utf-8')
    environment = dict(os.environ, GHUB_UPDATE_TEST_ROOT=str(recovery),
        GHUB_UPDATE_TEST_SOURCE=str(REPO), PYINSTALLER_RESET_ENVIRONMENT='1')
    subprocess.run([str(new), '--test-source-relaunch', sys.executable, str(script)],
                   env=environment, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=20)
    helper_exit = time.time()
    deadline = time.monotonic()+12
    while not (recovery/'ready.json').exists() and time.monotonic()<deadline:
        time.sleep(.1)
    recovered = json.loads((recovery/'ready.json').read_text())
    assert recovered['tk_initialized'] and recovered['time'] >= helper_exit, recovered
    assert not any('_MEI' in (recovered[key] or '') for key in ('tcl', 'tk')), recovered
    records.append({'mode':'source-recovery','tk_after_helper_exit':True})
    print(json.dumps(records[-1]),flush=True)
    (root/'result.json').write_text(json.dumps(records, indent=2))
    print('Both update flows completed.', flush=True)


if __name__ == '__main__':
    main()
