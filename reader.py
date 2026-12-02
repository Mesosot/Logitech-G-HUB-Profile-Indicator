"""Read-only, verified G HUB local-agent queries. No profile inference."""
import json
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

import websocket

ALLOWED = frozenset(('/profile/active', '/profile/effective', '/devices/list',
                     '/profiles/persistent_features', '/cards'))
MOUSE_ID = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')
MOUSE_DPI_PATH = re.compile(r'/mouse/[A-Za-z0-9_-]{1,128}/dpi_shift\Z')
DPI_SHIFT_STATE_TYPE = 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'
DEFAULT_DB = Path(os.environ.get('LOCALAPPDATA', '.')) / 'LGHUB' / 'settings.db'


class ReadError(Exception):
    pass


def read_catalog(path=DEFAULT_DB):
    """Use SQLite's live WAL reader, never immutable=1 or a torn file copy."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro',
                                 uri=True, timeout=0.2)) as conn:
        conn.execute('PRAGMA query_only=ON')
        row = conn.execute('SELECT file FROM data ORDER BY _id DESC LIMIT 1').fetchone()
        if not row:
            raise ReadError('G HUB settings contain no data')
        data = json.loads(row[0])
    apps = data.get('applications', {}).get('applications')
    if not isinstance(apps, list):
        raise ReadError('Unrecognized G HUB application catalog')
    return {a['applicationId']: a.get('name', '') for a in apps
            if isinstance(a, dict) and isinstance(a.get('applicationId'), str)}


def friendly(name):
    return {'APPLICATION_NAME_DESKTOP': 'Desktop',
            'PROFILE_NAME_DEFAULT': 'Default'}.get(name, name)


def parse_profile(payload, catalog):
    if not isinstance(payload, dict):
        raise ReadError('Unrecognized profile response')
    pid, name, aid = (payload.get(k) for k in ('id', 'name', 'applicationId'))
    if not all(isinstance(s, str) and s for s in (pid, name, aid)):
        raise ReadError('G HUB did not report a complete effective profile')
    app = friendly(catalog.get(aid, 'Application ' + aid[:8]))
    return {'id': pid, 'application_id': aid, 'app': app,
            'profile': friendly(name), 'label': app + ': ' + friendly(name)}


class Agent:
    def __init__(self, port=9010):
        self.port = port
        self.ws = None

    def connect(self):
        # Fixed loopback host. Explicitly bypass proxy settings; never contact a remote host.
        self.ws = websocket.create_connection(
            f'ws://127.0.0.1:{self.port}', origin='file://', subprotocols=['json'],
            timeout=1.5, http_no_proxy=['127.0.0.1', 'localhost'])

    def get(self, path):
        if not isinstance(path, str) or (path not in ALLOWED and not MOUSE_DPI_PATH.fullmatch(path)):
            raise ReadError('Query is not on the read-only allowlist')
        if self.ws is None:
            self.connect()
        mid = str(uuid.uuid4())
        request = {'msgId': mid, 'verb': 'GET', 'path': path}
        # The installed UI uses this exact empty payload; an omitted payload is rejected.
        # No arbitrary request payload or mutating verb is exposed by this reader.
        if path == '/cards':
            request['payload'] = {}
        self.ws.send(json.dumps(request))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            raw = self.ws.recv()
            if not raw:
                raise ReadError('G HUB closed the connection')
            try:
                message = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ReadError('G HUB sent an invalid response') from exc
            if not isinstance(message, dict) or message.get('msgId') != mid:
                continue
            result = message.get('result')
            if not isinstance(result, dict) or result.get('code') != 'SUCCESS':
                raise ReadError('G HUB rejected ' + path)
            if message.get('origin') != 'backend':
                raise ReadError('Unexpected response origin')
            return message.get('payload')
        raise ReadError('G HUB response timed out')

    def close(self):
        if self.ws is not None:
            try:
                self.ws.close(timeout=0)
            except Exception:
                pass
            self.ws = None


def device_summary(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('deviceInfos'), list):
        raise ReadError('Unrecognized device state')
    devices = payload['deviceInfos']
    if not all(isinstance(d, dict) for d in devices):
        raise ReadError('Unrecognized device state')
    active = [d for d in devices if d.get('state') == 'ACTIVE']
    onboard = [d.get('displayName', 'Device') for d in active if d.get('onboardMode')]
    return len(active), onboard


def _list_field(payload, field):
    value = payload.get(field) if isinstance(payload, dict) else None
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ReadError('Unrecognized DPI data')
    return value


def _dpi_number(value):
    if type(value) is not int or value <= 0:
        raise ReadError('G HUB did not report a valid active DPI')
    return value


def _dpi_color(device, index):
    capabilities = device.get('capabilities')
    led = capabilities.get('dpiIndicatorLed') if isinstance(capabilities, dict) else None
    steps = led.get('steps') if isinstance(led, dict) else None
    entry = steps.get(str(index)) if isinstance(steps, dict) else None
    color = entry.get('hex') if isinstance(entry, dict) else None
    return color.upper() if isinstance(color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', color) else None


def read_dpi(agent, effective, devices):
    """Read the single active mouse's G HUB software sensitivity, not physical hardware.

    Verified against the installed UI: normal DPI is the resolved mouse card's
    activeDpi, not defaultDpi or the dpi_shift endpoint's inactive activeDpi field.
    Holding DPI Shift uses that card's shiftDpi. Its stage colours come directly
    from the device's reported dpiIndicatorLed palette, after sorting legacy levels.
    """
    mice = [d for d in devices['deviceInfos']
            if d.get('state') == 'ACTIVE' and d.get('deviceType') == 'MOUSE']
    if not mice:
        return None, 'no_mouse', 'No active mouse reported by G HUB'
    if len(mice) != 1:
        return None, 'multiple_mice', 'G HUB reports multiple active mice; no mouse is selected'
    device = mice[0]
    if device.get('onboardMode') is True:
        return None, 'onboard', 'Onboard hardware sensitivity is not independently verified'
    if device.get('onboardMode') is not False:
        raise ReadError('G HUB did not report the mouse mode')
    device_id, prefix = device.get('id'), device.get('slotPrefix')
    if not isinstance(device_id, str) or not MOUSE_ID.fullmatch(device_id):
        raise ReadError('Unrecognized mouse identifier')
    if not isinstance(prefix, str) or not prefix:
        raise ReadError('Unrecognized mouse settings slot')
    slot = prefix+'_mouse_settings'
    persistent = agent.get('/profiles/persistent_features')
    features = _list_field(persistent, 'features')
    locked = effective.get('hasPersistentAssignments') is not False and any(
                 feature.get('type') == 'MOUSE_SETTINGS'
                 and feature.get('devicePrefix') == prefix
                 and (not feature.get('deviceSignature')
                      or feature.get('deviceSignature') == device.get('deviceSignature'))
                 for feature in features)
    assignments = _list_field(persistent if locked else effective, 'assignments')
    matching = [item for item in assignments if item.get('slotId') == slot]
    if len(matching) != 1 or not isinstance(matching[0].get('cardId'), str):
        raise ReadError('G HUB did not report one resolved mouse settings card')
    cards = _list_field(agent.get('/cards'), 'cards')
    selected = [card for card in cards if card.get('id') == matching[0]['cardId']]
    if len(selected) != 1:
        raise ReadError('Resolved mouse settings card is missing or ambiguous')
    card = selected[0]
    settings = card.get('mouseSettings')
    table = settings.get('dpiTable') if isinstance(settings, dict) else None
    if card.get('attribute') != 'MOUSE_SETTINGS' or not isinstance(table, dict):
        # Advanced/asymmetric/unified sensitivity needs a separately verified schema.
        return None, 'unavailable', 'This mouse sensitivity format is not supported'
    levels = table.get('levels')
    if not isinstance(levels, list) or not 1 <= len(levels) <= 64:
        raise ReadError('G HUB did not report a valid DPI stage table')
    levels = sorted(_dpi_number(value) for value in levels)
    shift = agent.get(f'/mouse/{device_id}/dpi_shift')
    if not isinstance(shift, dict):
        raise ReadError('G HUB did not report the DPI Shift state')
    # After startup G HUB can return only the Shift.State type marker. Its UI
    # keeps the card's activeDpi unless enabled is true; mirror that verified
    # behavior only for this known response type, not an arbitrary empty reply.
    enabled = shift.get('enabled')
    if 'enabled' not in shift and shift.get('@type') == DPI_SHIFT_STATE_TYPE:
        enabled = False
    if type(enabled) is not bool:
        raise ReadError('G HUB did not report the DPI Shift state')
    value = _dpi_number(table.get('shiftDpi' if enabled else 'activeDpi'))
    indices = [index+1 for index, level in enumerate(levels) if level == value]
    index = indices[0] if len(indices) == 1 else None
    name = device.get('displayName')
    dpi = {'value': value, 'color': _dpi_color(device, index) if index else None,
           'device_name': name if isinstance(name, str) and name else 'Mouse',
           'stage_index': index, 'locked': locked, 'shift': enabled,
           'stages': [{'value': level, 'stage_index': i+1, 'color': _dpi_color(device, i+1)}
                      for i, level in enumerate(levels)]}
    return dpi, 'ok', ''


def sample(agent, catalog):
    # Read the effective profile straight from the agent. DB supplies ONLY app display names.
    effective = agent.get('/profile/effective')
    profile = parse_profile(effective, catalog)
    devices = agent.get('/devices/list')
    count, onboard = device_summary(devices)
    profile.update(device_count=count, onboard=onboard)
    try:
        dpi, status, reason = read_dpi(agent, effective, devices)
    except (ReadError, websocket.WebSocketException, OSError):
        # DPI is optional: keep the valid profile and reconnect before the next poll.
        # Do not expose raw card contents or device identifiers in diagnostics.
        agent.close()
        dpi, status, reason = None, 'unavailable', 'Live DPI data is unavailable'
    profile.update(dpi=dpi, dpi_status=status, dpi_reason=reason)
    return profile
