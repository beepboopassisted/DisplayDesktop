"""display.desktop.settings.json: defaults, only non-default values stored, damaged files ignored."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from src import paths, settings


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dd-settings-")
        self.file = os.path.join(self.tmp, "display.desktop.settings.json")
        p = mock.patch.object(settings, "_path", return_value=self.file)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def read(self) -> str | None:
        if not os.path.exists(self.file):
            return None
        with open(self.file, encoding="utf-8") as fh:
            return fh.read()

    def test_defaults_without_a_file(self):
        self.assertFalse(settings.get("ShowConsole"))
        self.assertFalse(settings.get("StartMenu"))
        self.assertTrue(settings.get("UseGpu"), "Use GPU Acceleration is on by default")
        self.assertFalse(settings.get("ShowAdvanced"), "Settings' Advanced options are hidden by default")

    def test_only_values_that_differ_from_the_default_are_stored(self):
        settings.set("StartMenu", True)
        self.assertEqual(self.read(), '{"StartMenu":true,"Format":%d}' % paths.FORMAT)
        settings.set("ShowConsole", True)
        self.assertEqual(self.read(), '{"StartMenu":true,"ShowConsole":true,"Format":%d}' % paths.FORMAT)
        self.assertEqual((settings.get("StartMenu"), settings.get("ShowConsole")), (True, True))
        settings.set("StartMenu", False)
        self.assertEqual(self.read(), '{"ShowConsole":true,"Format":%d}' % paths.FORMAT)
        settings.set("ShowConsole", False)
        self.assertIsNone(self.read(), "all defaults: no file")

    def test_damaged_file_or_wrong_types_mean_defaults(self):
        for text in ("{not json", "[1,2]", "", '{"StartMenu":"yes","ShowConsole":1,"Other":true}'):
            with open(self.file, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.assertFalse(settings.get("StartMenu"), text)
            self.assertFalse(settings.get("ShowConsole"), text)

    def test_use_gpu_off_is_stored_on_is_the_default(self):
        settings.set("UseGpu", False)
        self.assertEqual(self.read(), '{"UseGpu":false,"Format":%d}' % paths.FORMAT)
        self.assertFalse(settings.get("UseGpu"))
        settings.set("UseGpu", True)
        self.assertIsNone(self.read())
        self.assertTrue(settings.get("UseGpu"))

    def test_restore_apps_is_off_by_default_and_on_is_stored(self):
        self.assertFalse(settings.get("RestoreApps"), "Restore Applications On Restart is off by default")
        settings.set("RestoreApps", True)
        self.assertEqual(self.read(), '{"RestoreApps":true,"Format":%d}' % paths.FORMAT)
        self.assertTrue(settings.get("RestoreApps"))
        settings.set("RestoreApps", False)
        self.assertIsNone(self.read(), "off again: the default, no file")
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"RestoreApps":"yes"}')
        self.assertFalse(settings.get("RestoreApps"), "a wrong type reads as the default")

    def test_previews_are_on_by_default_and_off_is_stored(self):
        self.assertTrue(settings.get("Previews"), "previews are on by default")
        settings.set("Previews", False)
        self.assertEqual(self.read(), '{"Previews":false,"Format":%d}' % paths.FORMAT)
        self.assertFalse(settings.get("Previews"))
        settings.set("Previews", True)
        self.assertIsNone(self.read(), "on again: the default, no file")
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"Previews":0}')
        self.assertTrue(settings.get("Previews"), "a wrong type reads as the default")

    def test_the_old_no_previews_setting_is_ignored_and_never_written_back(self):
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"NoPreviews":true,"UseGpu":false,"Format":6}')
        self.assertTrue(settings.get("Previews"), "1.0.3's previews off: ignored, previews on")
        self.assertNotIn("NoPreviews", settings.DEFAULTS)
        settings.set("StartMenu", True)
        self.assertEqual(self.read(), '{"UseGpu":false,"StartMenu":true,"Format":%d}' % paths.FORMAT,
                         "the next write drops it")

    def test_a_format_5_settings_file_reads_unchanged(self):
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"UseGpu":false,"Format":5}')
        self.assertEqual(paths.read_json(self.file), {"UseGpu": False})
        self.assertTrue(settings.get("Previews"))

    def test_the_checkbox_turns_previews_off_and_on_at_once(self):
        from src import settings_window as SW
        from src import strings as L
        told = []
        dlg = SimpleNamespace(_on_previews=told.append, _show_sliders=lambda: None)
        with mock.patch.object(SW.console, "log") as log:
            self.assertIs(SW.SettingsWindow._set_previews(dlg, False), False)
            self.assertFalse(settings.get("Previews"))
            self.assertIs(SW.SettingsWindow._set_previews(dlg, True), True)
        self.assertEqual(told, [False, True], "the manager: previews off, then on")
        self.assertIsNone(self.read())
        self.assertIn("Enable Overview Previews: on.", log.call_args.args[0])
        self.assertEqual(L.t("settings.previews"), "Enable Overview Previews")
        self.assertNotIn("settings.noPreviews", L._TEXT, "the old wording is gone")

    def test_previews_are_on_with_a_two_and_a_half_second_slider_by_default(self):
        from src import desktop_manager as DM
        self.assertTrue(settings.get("Previews"))
        self.assertEqual(settings.stepped("PreviewMs"), 2500)
        self.assertEqual(settings.RANGES["PreviewMs"], (500, 5000, 500))
        self.assertEqual(DM.PREVIEW_FRESH_S, 2.5)
        settings.set("PreviewMs", 5000)
        self.assertEqual(self.read(), '{"PreviewMs":5000,"Format":%d}' % paths.FORMAT)
        for text in ('{"PreviewMs":5500}', '{"PreviewMs":250}', '{"PreviewMs":"1000"}', '{"PreviewMs":1200}'):
            with open(self.file, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.assertEqual(settings.stepped("PreviewMs"), 2500, text)

    def test_the_previews_slider_sets_the_manager_s_refresh_at_once(self):
        from src import settings_window as SW
        told = []
        dlg = SimpleNamespace(_on_preview_ms=told.append, _on_settle=None, _controls={SW.ID_PREVIEW_MS: 1},
                              _show_sliders=lambda: None)
        with mock.patch.object(SW.console, "log"):
            for pos in (10, 10, 1, 12):
                with mock.patch.object(SW.G, "SendMessageW", return_value=pos):
                    SW.SettingsWindow._slider_moved(dlg, SW.ID_PREVIEW_MS)
        self.assertEqual(told, [5000, 500, 5000], "5 s (once), 0.5 s, past the end: 5 s")
        self.assertEqual(settings.get("PreviewMs"), 5000)
        self.assertEqual(settings.get("SettleMs"), 1000, "the other slider's setting untouched")

    def test_the_option_rows_order(self):
        from src import settings_window as SW
        self.assertEqual(SW.OPTION_ROWS, 6)
        import inspect
        src = inspect.getsource(SW.SettingsWindow.__init__)
        keys = ["settings.startup", "settings.startMenu", "settings.restoreApps", "settings.gpu", "settings.previews",
                "settings.autoRestore", "settings.advanced"]
        at = [src.index(f'"{k}"') for k in keys]
        self.assertEqual(at, sorted(at), "Start With Windows, Add To Start Menu, Restore Applications On Restart, "
                                         "Use GPU Acceleration, Enable Overview Previews, Auto-restore Layout, "
                                         "then Show Advanced")
        self.assertLess(src.index('"PreviewMs"'), src.index('"settings.settleHint"'),
                        "the previews slider right under its option, above Auto-restore Layout's")

    def test_the_tray_applies_it_at_start_and_after_a_folder_move(self):
        from src import tray as T
        settings.set("Previews", False)
        mgr = SimpleNamespace(restore_apps=False, set_previews=mock.Mock())
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False):
            T.TrayApp._apply_options(SimpleNamespace(mgr=mgr))
        mgr.set_previews.assert_called_once_with(False)
        src = __import__("inspect").getsource(T.TrayApp.__init__)
        self.assertIn('self.mgr.set_previews(settings.get("Previews"))', src, "at start, before the first sync")

    def test_auto_restore_is_on_at_one_second_by_default(self):
        self.assertTrue(settings.get("AutoRestore"))
        self.assertEqual(settings.get("SettleMs"), 1000)
        self.assertEqual(settings.settle_ms(), 1000)
        self.assertIsNone(self.read(), "defaults: no file")

    def test_auto_restore_off_and_its_time_are_stored(self):
        settings.set("SettleMs", 2500)
        self.assertEqual(self.read(), '{"SettleMs":2500,"Format":%d}' % paths.FORMAT)
        self.assertEqual(settings.settle_ms(), 2500)
        settings.set("AutoRestore", False)
        self.assertEqual(settings.settle_ms(), 0, "off: none")
        self.assertEqual(settings.settle_ms_stored(), 2500, "the slider keeps its time")
        settings.set("AutoRestore", True)
        settings.set("SettleMs", 1000)
        self.assertIsNone(self.read())

    def test_a_time_off_the_slider_s_steps_reads_as_the_default(self):
        for text in ('{"SettleMs":0}', '{"SettleMs":3500}', '{"SettleMs":750}', '{"SettleMs":"2000"}',
                     '{"SettleMs":true}', '{"SettleMs":2000.0}', '{"AutoRestore":0}'):
            with open(self.file, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.assertEqual(settings.settle_ms(), 1000, text)

    def test_the_checkbox_and_slider_set_the_manager_s_time_at_once(self):
        from src import settings_window as SW
        told = []
        dlg = SimpleNamespace(_on_settle=told.append, _on_preview_ms=None, _controls={}, _show_sliders=lambda: None)
        with mock.patch.object(SW.console, "log"):
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, False), False)
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, True), True)
            dlg._controls[SW.ID_SETTLE] = 1
            for pos in (6, 6, 1, 9):
                with mock.patch.object(SW.G, "SendMessageW", return_value=pos):
                    SW.SettingsWindow._slider_moved(dlg, SW.ID_SETTLE)
        self.assertEqual(told, [0, 1000, 3000, 500, 3000], "off, on, 3 s (once), 0.5 s, past the end: 3 s")
        self.assertEqual(settings.get("SettleMs"), 3000)

    def test_auto_restore_is_the_last_option_row_with_its_hint_and_slider_under_it(self):
        from src import settings_window as SW
        from src import strings as L
        import inspect
        src = inspect.getsource(SW.SettingsWindow.__init__)
        at = [src.index(k) for k in ('"settings.previews"', '"settings.autoRestore"', '"settings.settleHint"',
                                     '"SettleMs"', '"settings.advanced"')]
        self.assertEqual(at, sorted(at))
        self.assertEqual(L.t("settings.autoRestore"), "Auto-restore Layout")
        self.assertEqual(L.t("settings.settleHint"), "(Increase For Slower Computers/Applications)")
        self.assertEqual(L.f("settings.seconds", 0.5), "0.5 s")
        self.assertEqual((settings.SETTLE_MIN_MS, settings.SETTLE_MAX_MS, settings.SETTLE_STEP_MS), (500, 3000, 500))
        for cid in (SW.ID_AUTO_RESTORE, SW.ID_SETTLE_HINT, SW.ID_SETTLE, SW.ID_SETTLE_VALUE):
            self.assertNotIn(cid, SW.IN_BOX, "not in the Advanced box: shown with the other options")

    def test_the_tray_gives_the_manager_the_time_at_start_and_after_a_folder_move(self):
        from src import tray as T
        settings.set("SettleMs", 2000)
        settings.set("PreviewMs", 4500)
        mgr = SimpleNamespace(restore_apps=False, set_previews=mock.Mock(), settle_ms=1000, preview_fresh_s=2.5)
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False):
            T.TrayApp._apply_options(SimpleNamespace(mgr=mgr))
        self.assertEqual((mgr.settle_ms, mgr.preview_fresh_s), (2000, 4.5))
        src = __import__("inspect").getsource(T.TrayApp.__init__)
        self.assertIn("self.mgr.settle_ms = settings.settle_ms()", src, "at start, before the first sync")
        self.assertIn('self.mgr.preview_fresh_s = settings.stepped("PreviewMs") / 1000', src)

    def test_a_wrong_gpu_value_reads_as_the_default(self):
        for wrong in ('{"UseGpu":"yes"}', '{"UseGpu":1}'):
            with open(self.file, "w", encoding="utf-8") as fh:
                fh.write(wrong)
            self.assertTrue(settings.get("UseGpu"), wrong)

    def test_a_damaged_file_is_replaced_on_the_next_change(self):
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        settings.set("StartMenu", True)
        self.assertEqual(self.read(), '{"StartMenu":true,"Format":%d}' % paths.FORMAT)


class RepoLink(unittest.TestCase):
    def test_the_version_link_opens_the_github_page(self):
        from src import settings_window as SW
        with mock.patch.object(SW, "_ShellExecuteW") as shell:  # nothing is opened here
            SW.open_repo_page()
        self.assertEqual(shell.call_args[0][1:3], ("open", "https://github.com/beepboopassisted/DisplayDesktop"))


if __name__ == "__main__":
    unittest.main()
