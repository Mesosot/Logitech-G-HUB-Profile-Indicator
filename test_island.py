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

    def send_profile(self, ident, label, **extra):
        self.ui.emit(('profile', {'id': ident, 'label': label, 'device_count': 1,
                                 'onboard': [], **extra}, time.monotonic()))
        self.settle(0.13)

    def test_reported_dpi_and_stage_color_update_without_a_profile_change(self):
        self.send_profile('desktop', 'Desktop: Default',
            dpi={'value': 7700, 'color': '#FFFF14'}, dpi_status='ok')
        self.assertEqual(self.ui.dpi_label.cget('text'), '7700 DPI')
        self.assertEqual(self.ui.compact_dpi.cget('text'), '7700')
        self.assertEqual(self.ui.dpi_label.cget('fg'), '#FFFF14')
        self.assertFalse(self.ui.expanded)
        self.send_profile('desktop', 'Desktop: Default',
            dpi={'value': 5000, 'color': '#FF6400'}, dpi_status='ok')
        self.assertEqual(self.ui.compact_dpi.cget('text'), '5000')
        self.assertEqual(self.ui.compact_dpi.cget('fg'), '#FF6400')
        self.assertEqual(self.ui.label.cget('text'), 'Desktop: Default')
        self.assertFalse(self.ui.expanded)

    def test_new_release_shows_update_only_while_open_and_never_downgrades(self):
        release = SimpleNamespace(version='9.9.9', url=app.REPO_URL+'/releases/tag/v9.9.9')
        self.ui.update_events.put(('checked', release))
        self.ui.handle_update_events()
        self.ui.root.update()
        self.assertEqual(self.ui.update_button.winfo_manager(), '')
        self.ui.expand(); self.settle()
        self.assertEqual(self.ui.update_button.winfo_manager(), 'place')
        self.assertEqual(self.ui.update_caption(), 'Update')
        # The release checker reports None for equal/older releases.
        self.ui.update_events.put(('checked', None))
        self.ui.handle_update_events()
        self.ui.root.update()
        self.assertEqual(self.ui.update_button.winfo_manager(), '')
        self.assertIn('up to date', self.ui.update_status.get())

    def test_info_panel_has_owner_link_version_and_holds_the_overlay_open(self):
        self.ui.expand(); self.settle()
        self.ui.about()
        self.ui.root.update()
        frame = self.ui.info_window.winfo_children()[0]
        labels = [widget for widget in frame.winfo_children() if isinstance(widget, app.tk.Label)]
        text = '\n'.join(str(widget.cget('text')) for widget in labels)
        self.assertIn(app.OWNER, text)
        self.assertIn(app.VERSION, text)
        link = next(widget for widget in labels if widget.cget('text') == 'GitHub repository ↗')
        with patch.object(app.webbrowser, 'open') as browse:
            link.event_generate('<Button-1>')
            self.ui.root.update()
            browse.assert_called_once_with(app.REPO_URL)
        self.ui.collapse()
        self.assertTrue(self.ui.expanded)
        self.ui.close_info()
        self.assertIsNone(self.ui.info_window)

    def test_download_failure_keeps_the_live_overlay_and_allows_retry(self):
        self.ui.update_release = SimpleNamespace(version='9.9.9', url=app.REPO_URL)
        self.ui.installing_update = True
        self.ui.update_events.put(('stage_error', 'Checksum mismatch'))
        with patch.object(app.update_install, 'begin_install') as install:
            self.ui.handle_update_events()
            install.assert_not_called()
        self.assertFalse(self.ui.installing_update)
        self.assertIsNotNone(self.ui.update_release)
        self.assertIn('Checksum mismatch', self.ui.update_status.get())
        self.send_profile('desktop', 'Desktop: Default',
            dpi={'value': 5000, 'color': '#FF6400'}, dpi_status='ok')
        self.assertEqual(self.ui.compact_dpi.cget('text'), '5000')
        self.assertEqual(self.ui.compact_dpi.cget('fg'), '#FF6400')
        self.assertEqual(self.ui.label.cget('text'), 'Desktop: Default')
        self.assertFalse(self.ui.expanded)

    def test_update_click_downloads_installs_and_waits_for_helper_in_both_launch_modes(self):
        release = SimpleNamespace(version='9.9.9', url=app.REPO_URL+'/releases/tag/v9.9.9')
        staged = SimpleNamespace(exe_path=Path(self.folder.name)/'staged.exe', exe_sha256='a'*64)
        self.ui.args.port = 9011
        self.ui.args.db = Path(self.folder.name)/'Custom Data'/'settings.db'
        for frozen in (True, False):
            with self.subTest(frozen=frozen), \
                    patch.object(app.sys, 'frozen', frozen, create=True), \
                    patch.object(app.updates, 'stage_update', return_value=staged) as download, \
                    patch.object(app.update_install, 'begin_install', return_value=object()) as install, \
                    patch.object(app.update_bootstrap, 'begin_install', return_value=object()) as bootstrap, \
                    patch.object(app.webbrowser, 'open') as browser, \
                    patch.object(self.ui, 'quit') as quit_ui:
                self.ui.update_release = release
                self.ui.installing_update = False
                app.threading.Thread.reset_mock()
                self.ui.install_update()
                self.ui.install_update()  # Repeated clicks cannot create a second download.
                app.threading.Thread.assert_called_once()
                self.assertTrue(self.ui.installing_update)
                self.assertIn('Downloading', self.ui.update_status.get())
                browser.assert_not_called()
                quit_ui.assert_not_called()
                app.threading.Thread.call_args.kwargs['target']()
                download.assert_called_once_with(release, cancel_event=self.ui.stop)
                self.assertFalse(self.ui.handle_update_events())
                self.assertIn('Installing', self.ui.update_status.get())
                quit_ui.assert_not_called()
                app.threading.Thread.call_args.kwargs['target']()
                # Preparing the helper is still on a worker; the UI closes only on its ACK.
                quit_ui.assert_not_called()
                if frozen:
                    install.assert_called_once_with(staged.exe_path, staged.exe_sha256,
                        port=9011, db=self.ui.args.db)
                    bootstrap.assert_not_called()
                else:
                    bootstrap.assert_called_once_with(staged.exe_path, staged.exe_sha256,
                        source_script=Path(app.__file__).resolve(), current_version=app.VERSION,
                        port=9011, db=self.ui.args.db)
                    install.assert_not_called()
                self.assertTrue(self.ui.handle_update_events())
                quit_ui.assert_called_once_with()
                browser.assert_not_called()

    def test_update_download_worker_failure_keeps_app_open_and_retries_from_button(self):
        self.ui.update_release = SimpleNamespace(version='9.9.9', url=app.REPO_URL)
        with patch.object(app.updates, 'stage_update', side_effect=ValueError('Checksum mismatch')) as stage, \
                patch.object(self.ui, 'quit') as quit_ui, \
                patch.object(app.webbrowser, 'open') as browser:
            self.ui.install_update()
            app.threading.Thread.call_args.kwargs['target']()
            self.assertFalse(self.ui.handle_update_events())
            self.assertFalse(self.ui.installing_update)
            self.assertIn('Checksum mismatch', self.ui.update_status.get())
            self.ui.install_update()
            app.threading.Thread.call_args.kwargs['target']()
            self.ui.handle_update_events()
            self.assertEqual(stage.call_count, 2)
            quit_ui.assert_not_called()
            browser.assert_not_called()
        self.send_profile('desktop', 'Desktop: Default',
            dpi={'value': 5000, 'color': '#FF6400'}, dpi_status='ok')
        self.assertEqual(self.ui.compact_dpi.cget('text'), '5000')

    def test_update_helper_failure_keeps_profile_and_allows_retry_in_both_launch_modes(self):
        staged = SimpleNamespace(exe_path=Path(self.folder.name)/'staged.exe', exe_sha256='a'*64)
        self.send_profile('desktop', 'Desktop: Default',
            dpi={'value': 7700, 'color': '#FFFF14'}, dpi_status='ok')
        for frozen in (True, False):
            installer = app.update_install if frozen else app.update_bootstrap
            with self.subTest(frozen=frozen), \
                    patch.object(app.sys, 'frozen', frozen, create=True), \
                    patch.object(installer, 'begin_install', side_effect=RuntimeError('Helper could not start')), \
                    patch.object(app.updates, 'stage_update') as download, \
                    patch.object(app.messagebox, 'showerror') as error, \
                    patch.object(self.ui, 'quit') as quit_ui:
                self.ui.update_release = SimpleNamespace(version='9.9.9', url=app.REPO_URL)
                self.ui.installing_update = True
                self.ui.update_events.put(('staged', staged))
                self.ui.handle_update_events()
                app.threading.Thread.call_args.kwargs['target']()
                self.assertFalse(self.ui.handle_update_events())
                self.assertFalse(self.ui.installing_update)
                self.assertIn('Helper could not start', self.ui.update_status.get())
                error.assert_called_once()
                quit_ui.assert_not_called()
                self.assertEqual(self.ui.label.cget('text'), 'Desktop: Default')
                self.assertEqual(self.ui.compact_dpi.cget('text'), '7700')
                app.threading.Thread.reset_mock()
                self.ui.install_update()
                app.threading.Thread.assert_called_once()
                download.assert_not_called()  # The retried download is queued on its worker.
                self.ui.installing_update = False

    def test_update_startup_acknowledgement_uses_matching_installer(self):
        marker = Path(self.folder.name)/'started.json'
        for bootstrap_mode in (False, True):
            installer = app.update_bootstrap if bootstrap_mode else app.update_install
            other = app.update_install if bootstrap_mode else app.update_bootstrap
            with self.subTest(bootstrap=bootstrap_mode), \
                    patch.object(installer, 'mark_started') as acknowledge, \
                    patch.object(installer, 'read_job_result', return_value={
                        'status': 'success', 'message': 'Installed and restarted'}) as read_result, \
                    patch.object(other, 'mark_started') as wrong_installer:
                self.ui.acknowledge_update(marker, bootstrap=bootstrap_mode)
                acknowledge.assert_called_once_with(marker)
                read_result.assert_called_once_with(marker)
                wrong_installer.assert_not_called()
                self.assertEqual(self.ui.update_status.get(), 'Installed and restarted')

    def test_update_startup_acknowledgement_failure_reports_error_without_claiming_success(self):
        marker = Path(self.folder.name)/'started.json'
        with patch.object(app.update_bootstrap, 'mark_started', side_effect=RuntimeError('Hash changed')), \
                patch.object(app.update_bootstrap, 'read_job_result') as read_result:
            self.ui.acknowledge_update(marker, bootstrap=True)
            read_result.assert_not_called()
            self.assertIn('Hash changed', self.ui.update_status.get())
            self.assertIn('could not be verified', self.ui.update_status.get())

    def test_missing_dpi_clears_old_value_while_profile_remains_live(self):
        self.send_profile('desktop', 'Desktop: Default', dpi={'value': 7700, 'color': '#FFFF14'}, dpi_status='ok')
        self.send_profile('desktop', 'Desktop: Default', dpi=None, dpi_status='unavailable')
        self.assertEqual(self.ui.dpi_label.cget('text'), 'DPI —')
        self.assertEqual(self.ui.label.cget('text'), 'Desktop: Default')
        self.send_profile('desktop', 'Desktop: Default', dpi=None, dpi_status='no_mouse')
        self.assertEqual(self.ui.dpi_text, '')
        self.ui.emit(('error', 'Disconnected', time.monotonic()))
        self.settle(.13)
        self.assertEqual(self.ui.compact_dpi.cget('text'), '')

    def test_double_click_across_morphing_children_opens_ghub_once(self):
        with patch.object(app.launcher, 'open_ghub') as launch:
            event = SimpleNamespace(x_root=623, y_root=273)
            self.ui.start_drag(event)
            self.ui.end_drag(event)
            anchor = self.ui.compact_anchor
            self.settle(.28)  # The compact child has disappeared by the second press.
            self.ui.start_drag(event)
            self.ui.end_drag(event)
            launch.assert_called_once_with()
            self.assertIsNone(self.ui.drag)
            self.assertEqual(self.ui.compact_anchor, anchor)

    def test_drag_release_does_not_launch_ghub_and_failure_is_explained(self):
        with patch.object(app.launcher, 'open_ghub') as launch:
            self.drag_by(90, 40)
            launch.assert_not_called()
        with patch.object(app.launcher, 'open_ghub', side_effect=app.launcher.LaunchError('G HUB not installed')), \
                patch.object(app.messagebox, 'showerror') as error:
            self.ui.open_ghub()
            self.assertIn('G HUB not installed', error.call_args.args[1])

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
