"""Deterministic software-DPI fixtures; no device changes or private settings files."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock

import websocket

from reader import Agent, ReadError, sample


class FakeAgent:
    def __init__(self):
        self.requests = []
        self.closed = 0
        self.errors = {}
        self.responses = {
            '/profile/effective': {'id': 'profile_1', 'name': 'PROFILE_NAME_DEFAULT',
                'applicationId': 'desktop', 'hasPersistentAssignments': False,
                'assignments': [{'slotId': 'mouse_model_mouse_settings', 'cardId': 'profile_card'}]},
            '/devices/list': {'deviceInfos': [{'id': 'mouse_1', 'state': 'ACTIVE',
                'deviceType': 'MOUSE', 'displayName': 'Gaming Mouse', 'slotPrefix': 'mouse_model',
                'deviceSignature': 'signature_1', 'onboardMode': False,
                'capabilities': {'dpiIndicatorLed': {'steps': {
                    str(index): {'hex': color} for index, color in enumerate(
                        ('#FFFFFF', '#FF6400', '#28FFDC', '#FFFF14', '#DC14FF'), 1)}}}}]},
            '/profiles/persistent_features': {'features': [], 'assignments': []},
            '/cards': {'cards': [{'id': 'profile_card', 'attribute': 'MOUSE_SETTINGS',
                'mouseSettings': {'dpiTable': {'levels': [400, 800, 1600, 3200, 6400],
                    'activeDpi': 3200, 'defaultDpi': 800, 'shiftDpi': 400}}}]},
            '/mouse/mouse_1/dpi_shift': {'enabled': False, 'activeDpi': 800,
                                        'shiftDpi': 1600, 'activeIndex': 0, 'shiftIndex': 0}}

    def get(self, path):
        self.requests.append(path)
        if path in self.errors:
            raise self.errors[path]
        if path not in self.responses:
            raise ReadError('Unexpected fixture query')
        return deepcopy(self.responses[path])

    def close(self):
        self.closed += 1


class DpiReaderTests(unittest.TestCase):
    def setUp(self):
        self.agent = FakeAgent()

    def read(self):
        return sample(self.agent, {'desktop': 'APPLICATION_NAME_DESKTOP'})

    def test_edited_custom_dpi_table_is_reread_without_changing_profile(self):
        before = self.read()
        self.table['levels'] = [9000, 333, 1575, 7125, 12000]
        self.table['activeDpi'] = 7125
        after = self.read()
        self.assertEqual(before['id'], after['id'])
        self.assertEqual(before['dpi']['value'], 3200)
        self.assertEqual(after['dpi']['value'], 7125)
        self.assertEqual(after['dpi']['stage_index'], 3)
        self.assertEqual(after['dpi']['color'], '#28FFDC')
        self.assertEqual([stage['value'] for stage in after['dpi']['stages']],
                         [333, 1575, 7125, 9000, 12000])

    @property
    def table(self):
        return self.agent.responses['/cards']['cards'][0]['mouseSettings']['dpiTable']

    def lock(self):
        self.agent.responses['/profile/effective']['hasPersistentAssignments'] = True
        self.agent.responses['/profiles/persistent_features'] = {
            'features': [{'type': 'MOUSE_SETTINGS', 'devicePrefix': 'mouse_model',
                          'deviceSignature': 'signature_1'}],
            'assignments': [{'slotId': 'mouse_model_mouse_settings', 'cardId': 'locked_card'}]}
        card = deepcopy(self.agent.responses['/cards']['cards'][0])
        card['id'] = 'locked_card'
        card['mouseSettings']['dpiTable']['activeDpi'] = 6400
        self.agent.responses['/cards']['cards'].append(card)

    def test_reported_active_dpi_and_palette_win_over_defaults_and_shift_endpoint(self):
        result = self.read()
        self.assertEqual(result['label'], 'Desktop: Default')
        self.assertEqual(result['dpi_status'], 'ok')
        self.assertEqual(result['dpi']['value'], 3200)
        self.assertEqual(result['dpi']['color'], '#FFFF14')
        self.assertEqual(result['dpi']['stage_index'], 4)
        self.assertEqual(result['dpi']['device_name'], 'Gaming Mouse')
        self.assertFalse(result['dpi']['locked'])
        self.assertFalse(result['dpi']['shift'])
        self.assertNotIn('signature_1', json.dumps(result))

    def test_persistent_mouse_lock_overrides_profile_assignment(self):
        self.lock()
        result = self.read()
        self.assertEqual((result['dpi']['value'], result['dpi']['stage_index'],
                          result['dpi']['color']), (6400, 5, '#DC14FF'))
        self.assertTrue(result['dpi']['locked'])

    def test_persistent_lock_for_another_mouse_never_overrides(self):
        for field, wrong in [('devicePrefix', 'different_mouse'),
                             ('deviceSignature', 'different_signature')]:
            with self.subTest(field=field):
                self.agent = FakeAgent()
                self.lock()
                self.agent.responses['/profiles/persistent_features']['features'][0][field] = wrong
                result = self.read()
                self.assertEqual(result['dpi']['value'], 3200)
                self.assertFalse(result['dpi']['locked'])

    def test_resolved_profile_can_disable_stored_panel_lock(self):
        self.lock()
        self.agent.responses['/profile/effective']['hasPersistentAssignments'] = False
        result = self.read()
        self.assertEqual(result['dpi']['value'], 3200)
        self.assertFalse(result['dpi']['locked'])

    def test_enabled_shift_uses_card_shift_value_and_its_stage_color(self):
        self.agent.responses['/mouse/mouse_1/dpi_shift']['enabled'] = True
        result = self.read()
        self.assertEqual((result['dpi']['value'], result['dpi']['stage_index'],
                          result['dpi']['color']), (400, 1, '#FFFFFF'))
        self.assertTrue(result['dpi']['shift'])

    def test_typed_shift_response_without_enabled_uses_reported_active_dpi(self):
        self.agent.responses['/mouse/mouse_1/dpi_shift'] = {
            '@type': 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'}
        result = self.read()
        self.assertEqual(result['dpi_status'], 'ok')
        self.assertEqual((result['dpi']['value'], result['dpi']['color']),
                         (3200, '#FFFF14'))
        self.assertNotEqual(result['dpi']['value'], self.table['defaultDpi'])
        self.assertNotEqual(result['dpi']['value'], self.table['shiftDpi'])
        self.assertFalse(result['dpi']['shift'])
        self.assertEqual(self.agent.closed, 0)

    def test_custom_dpi_edits_refresh_with_typed_inactive_shift_state(self):
        self.agent.responses['/mouse/mouse_1/dpi_shift'] = {
            '@type': 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'}
        before = self.read()
        self.table['levels'] = [9000, 333, 1575, 7125, 12000]
        self.table['activeDpi'] = 7125
        after = self.read()
        self.assertEqual(before['id'], after['id'])
        self.assertEqual(before['dpi']['value'], 3200)
        self.assertEqual((after['dpi']['value'], after['dpi']['stage_index'],
                          after['dpi']['color']), (7125, 3, '#28FFDC'))
        self.assertFalse(after['dpi']['shift'])
        self.assertEqual(self.agent.closed, 0)

    def test_typed_shift_state_can_activate_then_return_to_omitted_false(self):
        state = {'@type': 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'}
        self.agent.responses['/mouse/mouse_1/dpi_shift'] = state
        inactive = self.read()
        state['enabled'] = True
        shifted = self.read()
        del state['enabled']
        restored = self.read()
        self.assertEqual(inactive['id'], shifted['id'])
        self.assertEqual(shifted['id'], restored['id'])
        self.assertEqual([result['dpi']['value'] for result in
                          (inactive, shifted, restored)], [3200, 400, 3200])
        self.assertEqual([result['dpi']['shift'] for result in
                          (inactive, shifted, restored)], [False, True, False])
        self.assertEqual(restored['dpi']['color'], '#FFFF14')
        self.assertEqual(self.agent.closed, 0)

    def test_explicit_invalid_shift_enabled_is_not_coerced_to_boolean(self):
        for enabled in (None, 0, 1, 'false', 'true', [], {}):
            for typed in (False, True):
                with self.subTest(enabled=enabled, typed=typed):
                    self.agent = FakeAgent()
                    state = {'enabled': enabled}
                    if typed:
                        state['@type'] = 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'
                    self.agent.responses['/mouse/mouse_1/dpi_shift'] = state
                    result = self.read()
                    self.assertIsNone(result['dpi'])
                    self.assertEqual(result['dpi_status'], 'unavailable')
                    self.assertEqual(result['label'], 'Desktop: Default')
                    self.assertEqual(self.agent.closed, 1)

    def test_unrecognized_shift_response_without_enabled_stays_unavailable(self):
        for state in (None, [], {}, {'activeDpi': 3200}, {'@type': None},
                      {'@type': 1}, {'@type': 'type.googleapis.com/unknown.State'},
                      {'@type': 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State '}):
            with self.subTest(state=state):
                self.agent = FakeAgent()
                self.agent.responses['/mouse/mouse_1/dpi_shift'] = state
                result = self.read()
                self.assertIsNone(result['dpi'])
                self.assertEqual(result['dpi_status'], 'unavailable')
                self.assertEqual(result['label'], 'Desktop: Default')
                self.assertEqual(self.agent.closed, 1)

    def test_late_startup_mouse_recovers_with_current_id_and_typed_shift_state(self):
        device = self.agent.responses['/devices/list']['deviceInfos'][0]
        self.agent.responses['/devices/list']['deviceInfos'] = []
        waiting = self.read()
        self.assertEqual(waiting['dpi_status'], 'no_mouse')
        self.assertIsNone(waiting['dpi'])
        self.agent.requests.clear()
        device['id'] = 'mouse_after_boot'
        self.agent.responses['/devices/list']['deviceInfos'] = [device]
        del self.agent.responses['/mouse/mouse_1/dpi_shift']
        self.agent.responses['/mouse/mouse_after_boot/dpi_shift'] = {
            '@type': 'type.googleapis.com/logi.protocol.mouse.Dpi.Shift.State'}
        ready = self.read()
        self.assertEqual(waiting['id'], ready['id'])
        self.assertEqual(ready['dpi_status'], 'ok')
        self.assertEqual((ready['dpi']['value'], ready['dpi']['color']),
                         (3200, '#FFFF14'))
        self.assertIn('/mouse/mouse_after_boot/dpi_shift', self.agent.requests)
        self.assertNotIn('/mouse/mouse_1/dpi_shift', self.agent.requests)
        self.assertEqual(self.agent.closed, 0)

    def test_unsorted_levels_follow_installed_ui_sorted_color_order(self):
        self.table['levels'] = [6400, 400, 3200, 800, 1600]
        result = self.read()
        self.assertEqual(result['dpi']['stage_index'], 4)
        self.assertEqual(result['dpi']['color'], '#FFFF14')
        self.assertEqual([stage['value'] for stage in result['dpi']['stages']],
                         [400, 800, 1600, 3200, 6400])

    def test_missing_or_invalid_palette_keeps_value_without_inventing_color(self):
        for palette in (None, {}, {'steps': {'4': {'hex': 'yellow'}}}):
            with self.subTest(palette=palette):
                device = self.agent.responses['/devices/list']['deviceInfos'][0]
                device['capabilities']['dpiIndicatorLed'] = palette
                result = self.read()
                self.assertEqual(result['dpi']['value'], 3200)
                self.assertIsNone(result['dpi']['color'])

    def test_ambiguous_or_unmapped_stage_has_no_guessed_color(self):
        for levels in ([400, 3200, 3200], [400, 800, 1600]):
            with self.subTest(levels=levels):
                self.table['levels'] = levels
                result = self.read()
                self.assertEqual(result['dpi']['value'], 3200)
                self.assertIsNone(result['dpi']['stage_index'])
                self.assertIsNone(result['dpi']['color'])

    def test_no_active_mouse_and_multiple_mice_do_not_choose_a_device(self):
        device = self.agent.responses['/devices/list']['deviceInfos'][0]
        for devices, status in [([], 'no_mouse'),
                                ([dict(device, state='INACTIVE')], 'no_mouse'),
                                ([device, dict(device, id='mouse_2')], 'multiple_mice')]:
            with self.subTest(status=status, count=len(devices)):
                self.agent.responses['/devices/list']['deviceInfos'] = devices
                self.agent.requests.clear()
                result = self.read()
                self.assertIsNone(result['dpi'])
                self.assertEqual(result['dpi_status'], status)
                self.assertEqual(self.agent.requests, ['/profile/effective', '/devices/list'])

    def test_onboard_mouse_is_unverified_and_does_not_read_software_dpi(self):
        self.agent.responses['/devices/list']['deviceInfos'][0]['onboardMode'] = True
        result = self.read()
        self.assertIsNone(result['dpi'])
        self.assertEqual(result['dpi_status'], 'onboard')
        self.assertEqual(self.agent.requests, ['/profile/effective', '/devices/list'])

    def test_advanced_asymmetric_card_is_unavailable_without_default_guess(self):
        card = self.agent.responses['/cards']['cards'][0]
        card['attribute'] = 'MOUSE_SETTINGS_ADVANCED'
        card['mouseSettings'] = {'advancedDpiTable': {'defaultIndex': 1,
            'advancedEnabled': True, 'entries': {'1': {'dpiX': 800, 'dpiY': 1600}}}}
        result = self.read()
        self.assertIsNone(result['dpi'])
        self.assertEqual(result['dpi_status'], 'unavailable')
        self.assertEqual(result['label'], 'Desktop: Default')

    def test_missing_active_dpi_never_falls_back_to_default(self):
        del self.table['activeDpi']
        result = self.read()
        self.assertIsNone(result['dpi'])
        self.assertEqual(result['dpi_status'], 'unavailable')
        self.assertEqual(self.agent.closed, 1)

    def test_optional_query_errors_clear_dpi_keep_profile_and_reconnect(self):
        for path in ('/profiles/persistent_features', '/cards', '/mouse/mouse_1/dpi_shift'):
            for error in (ReadError('rejected'), websocket.WebSocketTimeoutException('timeout'),
                          OSError('disconnected')):
                with self.subTest(path=path, error=type(error).__name__):
                    self.agent = FakeAgent()
                    self.agent.errors[path] = error
                    result = self.read()
                    self.assertEqual(result['label'], 'Desktop: Default')
                    self.assertIsNone(result['dpi'])
                    self.assertEqual(result['dpi_status'], 'unavailable')
                    self.assertEqual(self.agent.closed, 1)

    def test_fresh_failed_sample_clears_old_dpi_then_recovers(self):
        self.assertEqual(self.read()['dpi']['value'], 3200)
        self.agent.errors['/cards'] = ReadError('unavailable')
        self.assertIsNone(self.read()['dpi'])
        self.agent.errors.clear()
        self.assertEqual(self.read()['dpi']['value'], 3200)

    def test_changed_schema_is_optional_but_essential_reads_still_fail(self):
        self.agent.responses['/cards']['cards'] = {}
        self.assertIsNone(self.read()['dpi'])
        for path in ('/profile/effective', '/devices/list'):
            with self.subTest(path=path):
                self.agent = FakeAgent()
                self.agent.errors[path] = ReadError('essential read failed')
                with self.assertRaises(ReadError):
                    self.read()

    def test_exact_get_allowlist_and_required_empty_cards_payload(self):
        agent = Agent()
        ws = Mock()
        agent.ws = ws

        def receive():
            request = json.loads(ws.send.call_args.args[0])
            self.assertEqual(request['verb'], 'GET')
            if request['path'] == '/cards':
                self.assertEqual(request['payload'], {})
            else:
                self.assertNotIn('payload', request)
            return json.dumps({'msgId': request['msgId'], 'origin': 'backend',
                               'result': {'code': 'SUCCESS'}, 'payload': {}})

        ws.recv.side_effect = receive
        for path in ('/cards', '/profiles/persistent_features', '/mouse/mouse_1/dpi_shift'):
            agent.get(path)
        ws.send.reset_mock()
        for path in ('/mouse/mouse_1/info', '/mouse/x/y/dpi_shift', '/mouse/x/dpi_shift/extra',
                     '/mouse/../dpi_shift', '/cards?filter=all', '/mouse/x/dpi_shift\n', None):
            with self.subTest(path=path):
                with self.assertRaises(ReadError):
                    agent.get(path)
        ws.send.assert_not_called()

    def test_invalid_protocol_json_is_a_bounded_read_error(self):
        agent = Agent()
        agent.ws = Mock()
        agent.ws.recv.return_value = '{'
        with self.assertRaises(ReadError):
            agent.get('/cards')


if __name__ == '__main__':
    unittest.main()
