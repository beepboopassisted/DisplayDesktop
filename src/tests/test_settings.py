"""display.desktop.settings.json: defaults, only non-default values stored, damaged files ignored."""
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from src import paths, settings


def init_statements(fn) -> set[str]:
    """Every statement in a function, as code (comments are not code: a call commented out is not there).
    Compare with code(...): both written the parser's way (quotes, spacing)."""
    import ast
    import inspect
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return {ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.stmt)}


def code(line: str) -> str:
    import ast
    return ast.unparse(ast.parse(line))


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dd-settings-")
        self.file = os.path.join(self.tmp, "display.desktop.settings.json")
        p = mock.patch.object(settings, "_path", return_value=self.file)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from src import startup  # (Auto-Restore Applications is in effect only with Start With Windows)
        p = mock.patch.object(startup, "is_enabled", return_value=True)
        p.start()
        self.addCleanup(p.stop)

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

    def test_restore_apps_is_windows_option_not_a_setting(self):
        # (Windows' RestartApps value follows AutoRestore: an older file's RestoreApps key is ignored, dropped)
        self.assertNotIn("RestoreApps", settings.DEFAULTS)
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"RestoreApps":true,"Format":%d}' % paths.FORMAT)
        settings.forget()
        settings.set("UseGpu", False)
        self.assertEqual(self.read(), '{"UseGpu":false,"Format":%d}' % paths.FORMAT)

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
        dlg = SimpleNamespace(_on_previews=told.append)
        with mock.patch.object(SW.console, "log") as log:
            self.assertIs(SW.SettingsWindow._set_previews(dlg, False), False)
            self.assertFalse(settings.get("Previews"))
            self.assertIs(SW.SettingsWindow._set_previews(dlg, True), True)
        self.assertEqual(told, [False, True], "the manager: previews off, then on")
        self.assertIsNone(self.read())
        self.assertIn("Enable Overview Previews: on.", log.call_args.args[0])
        self.assertEqual(L.t("settings.previews"), "Enable Overview Previews")
        self.assertNotIn("settings.noPreviews", L._TEXT, "the old wording is gone")

    def test_previews_have_no_slider_and_refresh_at_a_fixed_interval(self):
        from src import desktop_manager as DM
        from src import settings_window as SW
        self.assertTrue(settings.get("Previews"))
        self.assertEqual(DM.PREVIEW_FRESH_S, 5.0, "fixed: hidden windows can't be captured, a slider can't make them move")
        self.assertNotIn("PreviewMs", settings.DEFAULTS)
        self.assertEqual(list(SW.SLIDERS), [SW.ID_SETTLE], "Auto-Restore Applications's slider only")
        with open(self.file, "w", encoding="utf-8") as fh:
            fh.write('{"PreviewMs":500,"UseGpu":false}')
        settings.set("StartMenu", True)
        self.assertEqual(self.read(), '{"UseGpu":false,"StartMenu":true,"Format":%d}' % paths.FORMAT,
                         "a time stored by the removed slider is dropped by the next write")

    def test_the_option_rows_order(self):
        from src import settings_window as SW
        self.assertEqual(SW.OPTION_ROWS, 6)
        import inspect
        src = inspect.getsource(SW.SettingsWindow.__init__)
        keys = ["settings.startMenu", "settings.previews", "settings.gpu", "settings.startup",
                "settings.returnRestore", "settings.autoRestore", "settings.advanced"]
        at = [src.index(f'"{k}"') for k in keys]
        self.assertEqual(at, sorted(at), "Add To Start Menu, Enable Overview Previews, Use GPU Acceleration, "
                                         "Start With Windows, Restore Applications When Displays Return, "
                                         "Auto-Restore Applications, then Show Advanced")

    def test_the_tray_applies_it_at_start_and_after_a_folder_move(self):
        from src import tray as T
        settings.set("Previews", False)
        mgr = SimpleNamespace(restore_apps=False, set_previews=mock.Mock())
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False):
            T.TrayApp._apply_options(SimpleNamespace(mgr=mgr))
        mgr.set_previews.assert_called_once_with(False)
        self.assertIn(code('self.mgr.set_previews(settings.get("Previews"))'), init_statements(T.TrayApp.__init__),
                      "at start, before the first sync (a statement, not text in a comment)")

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
        self.assertEqual(settings.settle_ms(), 0, "both off (Restore Applications When Displays Return by default): none")
        self.assertEqual(settings.settle_ms_stored(), 2500, "the slider keeps its time")
        settings.set("ReturnRestore", True)
        self.assertEqual(settings.settle_ms(), 2500, "the other option (displays return) uses the slider too")
        settings.set("ReturnRestore", False)
        settings.set("AutoRestore", True)
        self.assertEqual(settings.settle_ms(), 2500)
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
        dlg = SimpleNamespace(_on_settle=told.append, _controls={}, _show_auto_restore=lambda: None,
                              _follow_auto_restore=lambda: None)
        dlg._auto_restore_changed = lambda: SW.SettingsWindow._auto_restore_changed(dlg)
        with mock.patch.object(SW.console, "log"):
            settings.set("ReturnRestore", False)  # (the slider serves both options: one off here)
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
                                     '"SettleMs"', '"settings.settleLabel"', '"settings.advanced"')]
        self.assertEqual(at, sorted(at))
        self.assertEqual(L.t("settings.autoRestore"), "Auto-Restore Applications")
        self.assertEqual(L.t("settings.settleHint"), "(Increase Delay For Slower Computers/Applications)")
        self.assertEqual(L.t("settings.settleLabel"), "Delay")
        self.assertIn("ID_SETTLE_LABEL", inspect.getsource(SW.SettingsWindow._show_sliders),
                      "the label is greyed with the slider")
        self.assertEqual(L.f("settings.seconds", 0.5), "0.5 s")
        self.assertEqual((settings.SETTLE_MIN_MS, settings.SETTLE_MAX_MS, settings.SETTLE_STEP_MS), (500, 3000, 500))
        for cid in (SW.ID_AUTO_RESTORE, SW.ID_SETTLE_HINT, SW.ID_SETTLE_LABEL, SW.ID_SETTLE, SW.ID_SETTLE_VALUE):
            self.assertNotIn(cid, SW.IN_BOX, "not in the Advanced box: shown with the other options")

    def test_the_tray_gives_the_manager_the_time_at_start_and_after_a_folder_move(self):
        from src import tray as T
        settings.set("SettleMs", 2000)
        mgr = SimpleNamespace(restore_apps=False, set_previews=mock.Mock(), settle_ms=1000, app_settle_ms=1000)
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False):
            T.TrayApp._apply_options(SimpleNamespace(mgr=mgr))
        self.assertEqual((mgr.settle_ms, mgr.app_settle_ms), (2000, 2000))
        self.assertIn(code("self._settle_times()"), init_statements(T.TrayApp.__init__),
                      "at start, before the first sync (a statement, not text in a comment)")
        self.assertEqual(init_statements(T.TrayApp._settle_times) & {
            code("self.mgr.settle_ms = settings.settle_ms()"),
            code("self.mgr.app_settle_ms = settings.settle_ms_stored()")}, {
            code("self.mgr.settle_ms = settings.settle_ms()"),
            code("self.mgr.app_settle_ms = settings.settle_ms_stored()")})

    def test_the_wait_between_a_store_app_s_starts_is_the_slider_s_time_on_or_off(self):
        # (Auto-Restore Applications: DesktopManager.app_settle_ms)
        from src import tray as T
        for on in (True, False):
            for ms in range(settings.SETTLE_MIN_MS, settings.SETTLE_MAX_MS + 1, settings.SETTLE_STEP_MS):
                settings.set("AutoRestore", on)
                settings.set("ReturnRestore", on)
                settings.set("SettleMs", ms)
                app = SimpleNamespace(mgr=SimpleNamespace(settle_ms=-1, app_settle_ms=-1))
                T.TrayApp._settle_times(app)
                self.assertEqual(app.mgr.app_settle_ms, ms, (on, ms))
                self.assertEqual(app.mgr.settle_ms, ms if on else 0, (on, ms))
                self.assertIs(app.mgr.restore_on_return, on, (on, ms))

    def test_without_start_with_windows_no_put_back(self):
        from src import startup
        with mock.patch.object(startup, "is_enabled", return_value=False):
            self.assertEqual((settings.settle_ms(), settings.settle_ms_stored()), (0, 1000))

    def test_moving_the_slider_gives_the_manager_both_times(self):
        from src import tray as T
        import inspect
        self.assertIn("on_settle=lambda ms: self._settle_times()", inspect.getsource(T.TrayApp.run_command))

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
