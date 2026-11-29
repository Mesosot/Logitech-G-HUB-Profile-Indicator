"""Windows UI checks with a short test timeout; no G HUB or startup writes."""
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app


class IslandTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = SimpleNamespace(refresh_registration=app.startup.refresh_registration,
            is_enabled=app.startup.is_enabled, set_enabled=app.startup.set_enabled,
            startup_command=app.startup.startup_command)
        self.patches = [patch.object(app, 'HOME', Path(self.folder.name)),
                        patch.object(app, 'CONFIG', Path(self.folder.name)/'config.json'),
                        patch.object(app.Indicator, 'worker'),
                        patch.object(app.threading, 'Thread'),
                        patch.object(app.startup, 'refresh_registration', return_value=False),
                        patch.object(app, 'load_config', return_value={'tray': False, 'x': 600, 'y': 250}),
                        patch.object(app, 'COLLAPSE_DELAY_MS', 900),
                        patch.object(app, 'PROFILE_CHANGE_DELAY_MS', 450)]
        for item in self.patches:
            item.start()
        self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                                               qa_window=True, smoke_seconds=0))
        self.ui.hover_locked = True
        self.ui.next_display_check = float('inf')
        self.ui.root.update()

    def tearDown(self):
        self.ui.quit()
        self.ui = None
        for item in reversed(self.patches):
            item.stop()
        import gc
        gc.collect()
        self.folder.cleanup()

    def settle(self, seconds=0.43):
        deadline = time.monotonic()+seconds
        while time.monotonic() < deadline:
            self.ui.root.update()
            time.sleep(0.005)

    def test_hover_opens_then_timeout_closes(self):
        self.assertEqual(self.ui.island_size, app.COMPACT_DIMENSIONS)
        self.ui.hover_locked = False
        self.ui.hover_expand()
        self.settle()
        self.assertTrue(self.ui.expanded)
        self.assertEqual(self.ui.island_size, (380, 122))
        self.settle(1.0)
        self.assertFalse(self.ui.expanded)
        self.assertEqual(self.ui.island_size, app.COMPACT_DIMENSIONS)

    def test_click_opens_and_rapid_reversal_finishes_cleanly(self):
        event = SimpleNamespace(x_root=610, y_root=260)
        self.ui.start_drag(event)
        self.ui.end_drag(event)
        self.assertTrue(self.ui.expanded)
        self.settle(0.08)
        self.ui.collapse()
        self.settle(0.08)
        self.ui.expand()
        self.settle()
        self.assertTrue(self.ui.expanded)
        self.assertFalse(self.ui.animating)
        self.assertEqual(self.ui.island_size, (380, 122))

    def test_drag_does_not_count_as_click(self):
        self.ui.start_drag(SimpleNamespace(x_root=610, y_root=260))
        event = SimpleNamespace(x_root=710, y_root=310)
        self.ui.move_drag(event)
        self.ui.end_drag(event)
        self.settle(0.04)
        self.assertFalse(self.ui.expanded)
        self.assertEqual(self.ui.root.winfo_x()+(app.COMPACT_DIMENSIONS[0]-app.COMPACT_SIZE)//2, 700)

    def test_collapse_cancels_old_timer_and_waits_for_menu(self):
        self.ui.expand()
        self.settle()
        old_timer = self.ui.collapse_job
        self.ui.menu_open = True
        self.ui.collapse()
        self.assertTrue(self.ui.expanded)
        self.assertNotEqual(self.ui.collapse_job, old_timer)
        self.ui.menu_open = False
        self.ui.collapse()
        self.settle()
        self.assertFalse(self.ui.expanded)
        self.assertIsNone(self.ui.collapse_job)

    def test_compact_position_persists_across_expansion(self):
        self.ui.expand()
        self.settle()
        self.ui.save()
        import json
        saved = json.loads(app.CONFIG.read_text())
        self.assertEqual(saved['x'], 600)
        self.ui.collapse()
        self.settle()
        self.assertEqual(self.ui.root.winfo_x()+(app.COMPACT_DIMENSIONS[0]-app.COMPACT_SIZE)//2, 600)

    def drag_by(self, dx, dy):
        x, y = self.ui.window_position
        start = SimpleNamespace(x_root=x+20, y_root=y+20)
        end = SimpleNamespace(x_root=x+20+dx, y_root=y+20+dy)
        self.ui.start_drag(start)
        self.ui.move_drag(end)
        # Release before Tk has processed the geometry request: this used to jump back.
        self.ui.end_drag(end)

    def test_drag_expanded_returns_to_new_anchor_without_processing_geometry_first(self):
        self.ui.expand()
        self.settle()
        self.drag_by(140, 70)
        expected = self.ui.compact_anchor
        self.assertEqual(expected, (740, 320))
        self.ui.collapse()
        self.settle()
        self.assertEqual(self.ui.window_position, self.ui.position_for_size(*app.COMPACT_DIMENSIONS))
        self.assertEqual(self.ui.compact_anchor, expected)
        import json
        self.assertEqual(json.loads(app.CONFIG.read_text())['x'], expected[0])

    def test_drag_during_expansion_stays_at_new_position_on_repeated_cycles(self):
        self.ui.expand()
        self.settle(0.08)
        self.drag_by(90, 40)
        expected = self.ui.compact_anchor
        self.settle()
        for _ in range(2):
            self.ui.collapse()
            self.settle()
            self.assertEqual(self.ui.compact_anchor, expected)
            self.assertEqual(self.ui.window_position, self.ui.position_for_size(*app.COMPACT_DIMENSIONS))
            self.ui.expand()
            self.settle()

    def test_expansion_at_screen_edges_does_not_overwrite_compact_anchor(self):
        for anchor in [(33, 20), (self.ui.root.winfo_screenwidth()-79,
                                   self.ui.root.winfo_screenheight()-68)]:
            self.ui.collapse()
            self.settle()
            self.ui.compact_anchor = anchor
            self.ui.window_position = self.ui.position_for_size(*app.COMPACT_DIMENSIONS)
            self.ui.expand()
            self.settle()
            self.ui.collapse()
            self.settle()
            self.assertEqual(self.ui.compact_anchor, anchor)
            self.assertEqual(self.ui.window_position, self.ui.position_for_size(*app.COMPACT_DIMENSIONS))

    def assert_g_stays_at(self, center, seconds=0.43):
        deadline = time.monotonic()+seconds
        samples = 0
        while time.monotonic() < deadline:
            self.ui.root.update()
            gx, gy = self.ui.glyph_position()
            x, y = self.ui.window_position
            self.assertEqual((x+gx, y+gy), center)
            samples += 1
            time.sleep(0.005)
        self.assertGreater(samples, 2)

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1200, 800))
    def test_visible_g_center_is_fixed_through_animation_and_screen_edge_clamping(self, area):
        for anchor in [(600, 250), (33, 20), (1121, 732)]:
            self.ui.compact_anchor = anchor
            self.ui.island_size = app.COMPACT_DIMENSIONS
            self.ui.window_position = self.ui.position_for_size(*app.COMPACT_DIMENSIONS)
            center = (anchor[0]+23, anchor[1]+23)
            self.ui.expand()
            self.assert_g_stays_at(center)
            self.ui.collapse()
            self.assert_g_stays_at(center)

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1200, 800))
    def test_drag_clamped_expanded_panel_moves_g_by_drag_distance_and_survives_restart(self, area):
        self.ui.compact_anchor = (1121, 732)
        self.ui.window_position = self.ui.position_for_size(*app.COMPACT_DIMENSIONS)
        self.ui.expand()
        self.settle()
        self.drag_by(-60, -45)
        expected = (1061, 687)
        self.assertEqual(self.ui.compact_anchor, expected)
        self.assert_g_stays_at((1084, 710), 0.08)
        self.ui.collapse()
        self.assert_g_stays_at((1084, 710))
        self.ui.save()
        # Use the real loader against the saved config, preserving the existing x/y format.
        import json
        saved = json.loads(app.CONFIG.read_text())
        self.assertEqual((saved['x'], saved['y']), expected)
        self.ui.quit()
        with patch.object(app, 'load_config', return_value=saved):
            self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                                                   qa_window=True, smoke_seconds=0))
        self.ui.hover_locked = True
        self.ui.root.update()
        gx, gy = self.ui.glyph_position()
        x, y = self.ui.window_position
        self.assertEqual((x+gx, y+gy), (1084, 710))

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1200, 800))
    def test_restoring_near_monitor_borders_preserves_visible_g_center(self, area):
        for anchor in [(0, 80), (1154, 80), (600, 754), (0, 0)]:
            self.ui.quit()
            with patch.object(app, 'load_config', return_value={'tray': False,
                                                               'x': anchor[0], 'y': anchor[1]}):
                self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                                                       qa_window=True, smoke_seconds=0))
            self.ui.hover_locked = True
            self.ui.root.update()
            self.assertEqual(self.ui.compact_anchor, anchor)
            gx, gy = self.ui.glyph_position()
            x, y = self.ui.window_position
            self.assertEqual((x+gx, y+gy), (anchor[0]+23, anchor[1]+23))
            _, caption_y = self.ui.visual_layout()['caption']
            self.assertGreaterEqual(caption_y-8, 0)
            self.assertLess(caption_y+10, app.COMPACT_DIMENSIONS[1])

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1200, 800))
    def test_bottom_edge_text_stays_on_same_side_at_odd_animation_widths(self, area):
        self.ui.compact_anchor = (600, 732)
        for width in (224, 225, 226, 229, 230, 311, 312, 380):
            height = round(68+(width-112)*54/268)
            self.ui.island_size = (width, height)
            self.ui.window_position = self.ui.position_for_size(width, height)
            layout = self.ui.visual_layout()
            gx, _ = self.ui.glyph_position()
            self.assertGreater(layout['text_center'], gx)
            self.assertEqual(layout['mode'], 'side_right')

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1920, 1080))
    def test_late_monitor_restores_selected_position_without_saving_fallback(self, area):
        self.ui.quit()
        selected = (1936, -104)  # Fictitious second-monitor placement.
        with patch.object(app, 'load_config', return_value={'tray': False, 'x': selected[0], 'y': selected[1]}):
            self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                                                   qa_window=True, smoke_seconds=0, startup=True))
        self.ui.hover_locked = True
        self.ui.next_display_check = float('inf')
        self.assertNotEqual(self.ui.compact_anchor, selected)
        self.ui.expand(); self.settle()
        self.ui.collapse(); self.settle()
        self.ui.save()
        import json
        saved = json.loads(app.CONFIG.read_text())
        self.assertEqual((saved['x'], saved['y']), selected)
        area.return_value = (1920, -120, 3120, 1800)
        self.ui.check_display_position(force=True)
        self.ui.root.update()
        self.assertEqual(self.ui.compact_anchor, selected)
        self.assertIsNone(self.ui.fallback_anchor)
        gx, gy = self.ui.glyph_position()
        x, y = self.ui.window_position
        self.assertEqual((x+gx, y+gy), (1959, -81))
        self.assertEqual((self.ui.root.winfo_x(), self.ui.root.winfo_y()), (x, y))

    @patch.object(app, 'desktop_work_area', return_value=(0, 0, 1920, 1080))
    def test_dragging_fallback_replaces_old_monitor_preference(self, area):
        self.ui.quit()
        with patch.object(app, 'load_config', return_value={'tray': False, 'x': 1936, 'y': -104}):
            self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                                                   qa_window=True, smoke_seconds=0, startup=True))
        self.ui.hover_locked = True
        self.ui.next_display_check = float('inf')
        self.drag_by(-100, 100)
        selected = self.ui.compact_anchor
        self.assertIsNone(self.ui.fallback_anchor)
        self.ui.check_display_position(force=True)
        import json
        saved = json.loads(app.CONFIG.read_text())
        self.assertEqual((saved['x'], saved['y']), selected)
        self.assertNotEqual(selected, (1936, -104))

    def test_display_recovery_uses_one_snapshot_and_survives_query_failure(self):
        area = (0, 0, 1200, 800)
        with patch.object(app, 'desktop_work_area', side_effect=[area, OSError('monitor changing')]) as query:
            self.ui.check_display_position(force=True)
            self.assertEqual(query.call_count, 1)
            anchor = self.ui.compact_anchor
            self.ui.check_display_position(force=True)
            self.assertEqual(self.ui.compact_anchor, anchor)
            self.assertEqual(self.ui.monitor_area, area)

    def test_startup_marker_and_menu_toggle_use_isolated_registration(self):
        import uuid
        import winreg
        key_path = r'Software\GHubIndicatorUITests_' + uuid.uuid4().hex
        registry = self.registry
        old = r'D:\missing\GHubIndicator.exe --port 9010'
        registry.set_enabled(True, old, key_path)
        try:
            with patch.object(app.startup, 'refresh_registration', side_effect=lambda command: registry.refresh_registration(command, key_path)), \
                    patch.object(app.startup, 'is_enabled', side_effect=lambda: registry.is_enabled(key_path)), \
                    patch.object(app.startup, 'set_enabled', side_effect=lambda enabled, command: registry.set_enabled(enabled, command, key_path)), \
                    patch.object(app.startup.sys, 'frozen', True, create=True), \
                    patch.object(app.startup.sys, 'executable', r'C:\My Apps\GHubIndicator.exe'):
                for automatic in (True, False):
                    self.ui.quit()
                    self.ui = app.Indicator(SimpleNamespace(port=9010, db=app.DEFAULT_DB,
                        qa_window=True, smoke_seconds=0, startup=automatic))
                    self.ui.hover_locked = True
                    self.ui.next_display_check = float('inf')
                    stored = registry.startup_command(key_path)
                    if automatic:
                        self.assertEqual(stored, old)
                    else:
                        self.assertIn('"C:\\My Apps\\GHubIndicator.exe"', stored)
                        self.assertIn('--startup', stored)
                index = next(i for i in range(self.ui.menu.index('end')+1)
                    if self.ui.menu.type(i) == 'checkbutton' and
                    self.ui.menu.entrycget(i, 'label') == 'Run at Windows startup')
                self.assertTrue(self.ui.startup_enabled.get())
                self.ui.menu.invoke(index)
                self.assertFalse(registry.is_enabled(key_path))
                self.ui.menu.invoke(index)
                self.assertTrue(registry.is_enabled(key_path))
        finally:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)

    @patch.object(app, 'desktop_work_area', return_value=(-1080, -200, 0, 1680))
    def test_negative_monitor_drag_keeps_anchor_after_expand_and_collapse(self, area):
        self.drag_by(-1100, -350)
        expected = self.ui.compact_anchor
        self.assertLess(expected[0], 0)
        self.assertLess(expected[1], 0)
        self.ui.expand()
        self.settle()
        self.ui.collapse()
        self.settle()
        self.assertEqual(self.ui.compact_anchor, expected)
        self.assertEqual(self.ui.window_position, self.ui.position_for_size(*app.COMPACT_DIMENSIONS))
        self.assertLess(self.ui.window_position[0], 0)
        self.assertEqual((self.ui.root.winfo_x(), self.ui.root.winfo_y()), self.ui.window_position)

    def send_profile(self, ident, label):
        self.ui.emit(('profile', {'id': ident, 'label': label, 'device_count': 1,
                                 'onboard': []}, time.monotonic()))
        self.settle(0.13)

    def test_caption_updates_and_real_change_opens_then_collapses(self):
        self.send_profile('desktop', 'Desktop: Default')
        self.assertFalse(self.ui.expanded)
        self.assertEqual(self.ui.compact_caption.cget('text'), 'Desktop: Default')
        self.send_profile('game', 'client: Tibia')
        self.assertTrue(self.ui.expanded)
        self.assertEqual(self.ui.label.cget('text'), 'client: Tibia')
        self.assertEqual(self.ui.compact_caption.cget('text'), 'client: Tibia')
        self.assertEqual(self.ui.collapse_delay_ms, 450)
        self.settle(0.8)
        self.assertFalse(self.ui.expanded)
        self.assertEqual(self.ui.island_size, app.COMPACT_DIMENSIONS)

    @patch.object(app, 'PROFILE_CHANGE_DELAY_MS', 2000)
    def test_same_id_does_not_reopen_and_latest_change_replaces_timer(self):
        self.send_profile('a', 'Desktop: Default')
        self.send_profile('b', 'Game: One')
        first_job = self.ui.collapse_job
        self.send_profile('b', 'Game: One')
        self.assertEqual(self.ui.collapse_job, first_job)
        self.send_profile('c', 'Game: Two')
        self.assertNotEqual(self.ui.collapse_job, first_job)
        self.assertEqual(self.ui.compact_caption.cget('text'), 'Game: Two')
        self.ui.expand()
        self.assertEqual(self.ui.collapse_delay_ms, 900)

    def test_hidden_overlay_stays_hidden_and_error_clears_caption(self):
        self.send_profile('a', 'Desktop: Default')
        self.ui.hidden = True
        self.send_profile('b', 'client: Tibia')
        self.assertFalse(self.ui.expanded)
        self.assertEqual(self.ui.compact_caption.cget('text'), 'client: Tibia')
        self.ui.emit(('error', 'Disconnected', time.monotonic()))
        self.settle(0.13)
        self.assertEqual(self.ui.compact_caption.cget('text'), 'Unavailable')

    def test_long_caption_is_measured_and_full_name_remains_available(self):
        name = 'League of Legends: A very long named profile'
        self.send_profile('lol', name)
        short = self.ui.compact_caption.cget('text')
        self.assertTrue(short.endswith('…'))
        self.assertLessEqual(self.ui.caption_font.measure(short), app.COMPACT_DIMENSIONS[0]-10)
        self.assertEqual(self.ui.label.cget('text'), name)

    def test_change_during_menu_is_deferred_until_menu_closes(self):
        self.send_profile('a', 'Desktop: Default')
        self.ui.menu_open = True
        self.send_profile('b', 'client: Tibia')
        self.assertFalse(self.ui.expanded)
        self.assertTrue(self.ui.profile_change_pending)
        self.ui.menu_closed()
        self.assertTrue(self.ui.expanded)
        self.assertFalse(self.ui.profile_change_pending)
        self.assertEqual(self.ui.collapse_delay_ms, 450)


if __name__ == '__main__':
    unittest.main()
