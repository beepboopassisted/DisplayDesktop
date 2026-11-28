"""Restore Applications On Restart: places.json records each window's command line and packaged app
id; after a Windows restart (never after a restart of DisplayDesktop alone) the apps that were open
start again, once, RELAUNCH_AFTER_MS after the start. No real program is ever started."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from src import desktop_manager as DM
from src import paths
from src.desktop_manager import STARTUP_GRACE_MS, DesktopManager
from src.paths import PLACES_FILE

from fakes import FakeSnapshots, FakeWin, all_windows

STORE = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
CALC = "Calculator_8wekyb3d8bbwe!App"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="dd-apps-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        from src import datafolder
        for name, value in (("left_working", True), ("kept_new", False),
                            ("KEY", r"Software\DisplayDesktop (unit test)")):
            p = mock.patch.object(datafolder, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.win = FakeWin()
        # Programs that exist (empty files in the test folder: never run) and one that is gone
        self.alpha = self.program("alpha.exe")
        self.beta = self.program("beta.exe")
        self.gone = os.path.join(self.dir, "Gone", "gamma.exe")
        self.win.command_lines = {}
        self.win.app_ids = {}

    def program(self, name):
        path = os.path.join(self.dir, "Programs", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb"):
            pass
        return path

    def open(self, title, exe, pid, cmd="", app="", **kw):
        h = self.win.add(title, 0, exe=exe, pid=pid, **kw)
        if cmd:
            self.win.command_lines[pid] = cmd
        if app:
            self.win.app_ids[h] = app
        return h

    def manager(self, restore_apps=True) -> DesktopManager:
        m = DesktopManager(win=self.win, snapshots=FakeSnapshots(), directory=self.dir)
        m.restore_apps = restore_apps
        return m

    def places(self):
        with open(os.path.join(self.dir, PLACES_FILE), encoding="utf-8") as fh:
            return json.load(fh)

    def run_then_reboot(self, *, reboot=True):
        """A session with these windows: alpha twice in one process and once in another, beta, a Store
        app in two windows, a Store app whose id is unknown, an elevated program (no command line) and
        a program whose file is gone. Then every exit's last record, and the computer restarts."""
        self.open("Alpha 1", self.alpha, 101, cmd=f'"{self.alpha}" --one')
        self.open("Alpha 2", self.alpha, 101)  # (same process)
        self.open("Alpha 3", self.alpha, 103, cmd=f'"{self.alpha}" --three')
        self.open("Beta", self.beta, 102, cmd=f'"{self.beta}"')
        self.open("Calculator", pid=201, app=CALC, **STORE)
        self.open("Calculator", pid=202, app=CALC, **STORE)  # (another frame host process, same app)
        self.open("Photos", pid=203, cmd=STORE["exe"] + " -Embedding", **STORE)  # (no app id)
        self.open("Admin tool", r"C:\Apps\admin.exe", 104)  # (elevated: no command line)
        self.open("Gamma", self.gone, 105, cmd=f'"{self.gone}"')
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        m.snapshot()
        m.restore_all()
        if reboot:
            self.win.reboot()
        return m


class Recorded(Base):
    def test_command_and_app_are_recorded_per_window(self):
        self.run_then_reboot(reboot=False)
        rec = {w["Pid"]: w for w in all_windows(self.places())}
        self.assertEqual(rec[101]["Command"], f'"{self.alpha}" --one')
        self.assertEqual(rec[101]["App"], "")
        self.assertEqual(rec[201]["App"], CALC)
        self.assertEqual(rec[104]["Command"], "", "a command line that can't be read: none")
        self.assertEqual(paths.FORMAT, self.places()["Format"])

    def test_the_command_line_is_read_once_per_process(self):
        a = self.open("A", self.alpha, 101, cmd="alpha")
        self.open("B", self.alpha, 101)
        m = self.manager()
        with mock.patch.object(self.win, "process_command_line", wraps=self.win.process_command_line) as read:
            m.sync()
            self.win.advance(STARTUP_GRACE_MS + 1)
            m.sync()
            self.win.windows[a].rect = (200, 200, 900, 700)
            self.win.advance(2_100)
            m.sync()
        self.assertEqual(read.call_count, 1)

    def test_the_records_of_the_last_boot_keep_their_command_until_taken(self):
        self.run_then_reboot()
        m2 = self.manager(restore_apps=False)
        m2.sync()
        rec = [w for w in all_windows(self.places()) if w["Command"] == f'"{self.beta}"']
        self.assertEqual(len(rec), 1, "written again with its command line (a restart now can still use it)")
        self.assertEqual((rec[0]["Pid"], rec[0]["Handle"]), (102, 0), "its old pid kept, no handle")


class AppsToRestart(Base):
    def test_only_after_windows_restarted(self):
        self.run_then_reboot(reboot=False)
        m2 = self.manager()
        self.assertFalse(m2._places.last_boot, "the same boot: DisplayDesktop alone restarted")
        m2.sync()
        self.assertEqual(m2._places.apps_to_restart(), [])

    def test_once_per_process_and_once_per_packaged_app(self):
        self.run_then_reboot()
        m2 = self.manager()
        self.assertTrue(m2._places.last_boot)
        m2.sync()
        got = m2._places.apps_to_restart()
        self.assertEqual(sorted(got), sorted([
            (self.alpha, f'"{self.alpha}" --one', ""),    # pid 101 (two windows): once
            (self.alpha, f'"{self.alpha}" --three', ""),  # pid 103: an instance of its own
            (self.beta, f'"{self.beta}"', ""),
            (STORE["exe"], "", CALC),                     # two windows, two processes: once
            (STORE["exe"], STORE["exe"] + " -Embedding", ""),  # (listed; never started: _relaunch_apps)
            (self.gone, f'"{self.gone}"', ""),            # (listed; never started: the file is gone)
        ]), "no elevated program (no command line)")

    def test_windows_already_back_are_not_listed(self):
        self.run_then_reboot()
        m2 = self.manager()
        m2.sync()
        self.open("Beta", self.beta, 6102)  # opened again before the relaunch (its place taken)
        m2.sync()
        self.assertNotIn(self.beta, [exe for exe, _, _ in m2._places.apps_to_restart()])

    def test_a_format_4_file_without_app_ids_reads(self):
        data = {"Updated": 1, "UptimeMs": 1, "Format": 4, "Setups": [{"Displays": ["MON-A", "MON-B"], "Windows": [
            {"Exe": self.beta, "Class": "AppWindow", "Display": "MON-A", "Pid": 7, "Command": "beta"},
            {"Exe": STORE["exe"], "Class": STORE["cls"], "Display": "MON-A", "Pid": 8}]}]}
        with open(os.path.join(self.dir, PLACES_FILE), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        m = self.manager()
        m.sync()
        self.assertTrue(m._places.last_boot)
        self.assertEqual(m._places.apps_to_restart(), [(self.beta, "beta", "")], "no App: not a packaged app")


class Relaunch(Base):
    def relaunch(self, m, *, test_mode=False, ms=DM.RELAUNCH_AFTER_MS):
        """Syncs until RELAUNCH_AFTER_MS after the start; returns the Popen calls."""
        with mock.patch("subprocess.Popen") as popen, mock.patch.object(DM.paths, "is_test_mode",
                                                                       return_value=test_mode):
            m.sync()
            self.win.advance(ms)
            m.sync()
        return popen

    def started(self, popen):
        return sorted(c.args[0] for c in popen.call_args_list)

    def test_each_app_starts_again_once_with_its_command_in_its_folder(self):
        self.run_then_reboot()
        m2 = self.manager()
        popen = self.relaunch(m2)
        self.assertEqual(self.started(popen), sorted([f'"{self.alpha}" --one', f'"{self.alpha}" --three',
                                                      f'"{self.beta}"']),
                         "never a Store app's frame host without its app, nor a program whose file is gone")
        for c in popen.call_args_list:
            self.assertEqual(c.kwargs["cwd"], os.path.dirname(self.alpha))
            self.assertEqual(c.kwargs["creationflags"], DM.CREATE_NEW_CONSOLE)
        self.assertEqual(self.win.started_apps, [CALC], "a packaged app by its id, once")

    def test_not_before_its_time_and_only_once(self):
        self.run_then_reboot()
        m2 = self.manager()
        popen = self.relaunch(m2, ms=DM.RELAUNCH_AFTER_MS - 1)
        popen.assert_not_called()
        popen = self.relaunch(m2, ms=1)
        self.assertEqual(popen.call_count, 3)
        popen = self.relaunch(m2, ms=60_000)
        popen.assert_not_called()
        self.assertEqual(self.win.started_apps, [CALC])

    def test_programs_and_apps_that_already_run_are_not_started(self):
        self.run_then_reboot()
        m2 = self.manager()
        m2.sync()
        self.win.add("Splash", 0, exe=self.alpha.upper(), cls="Splash", visible=False)  # (alpha runs already)
        calc = self.win.add("Calculator", 0, visible=False, **STORE)
        self.win.app_ids[calc] = CALC  # (started by Windows meanwhile)
        popen = self.relaunch(m2)
        self.assertEqual(self.started(popen), [f'"{self.beta}"'])
        self.assertFalse(getattr(self.win, "started_apps", []))

    def test_never_after_displaydesktop_alone_restarted(self):
        self.run_then_reboot(reboot=False)
        for h in list(self.win.windows):
            self.win.close(h)  # (even with every app closed)
        popen = self.relaunch(self.manager())
        popen.assert_not_called()
        self.assertFalse(getattr(self.win, "started_apps", []))

    def test_never_in_test_mode(self):
        self.run_then_reboot()
        popen = self.relaunch(self.manager(), test_mode=True)
        popen.assert_not_called()
        self.assertFalse(getattr(self.win, "started_apps", []))

    def test_never_with_the_setting_off(self):
        self.run_then_reboot()
        popen = self.relaunch(self.manager(restore_apps=False))
        popen.assert_not_called()
        self.assertFalse(getattr(self.win, "started_apps", []))

    def test_a_program_that_fails_to_start_is_logged_and_the_others_still_start(self):
        self.run_then_reboot()
        m2 = self.manager()
        logged = []
        m2.log = logged.append
        with mock.patch("subprocess.Popen", side_effect=[OSError("refused"), mock.DEFAULT, mock.DEFAULT]) as popen, \
                mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            m2.sync()
            self.win.advance(DM.RELAUNCH_AFTER_MS)
            m2.sync()
        self.assertEqual(popen.call_count, 3)
        self.assertEqual(sum("did not start" in t for t in logged), 1, logged)
        self.assertEqual(sum("started" in t and "did not" not in t for t in logged), 3, logged)

    def test_the_restarted_windows_go_back_to_their_places(self):
        self.run_then_reboot()
        m2 = self.manager()
        self.relaunch(m2)
        b = self.win.add("Beta", 0, exe=self.beta, pid=6102, rect=(300, 300, 700, 700))  # Beta opens again
        m2.sync()
        self.assertEqual(self.win.windows[b].rect, (100, 100, 900, 700), "its last known place")


class AppPlacesItsOwnWindows(Base):
    """A browser restoring its own session moves its windows (and shows them) a moment after they open,
    after DisplayDesktop put them back: they are put back again, so every one of them ends in its place,
    not only the first ones."""
    DEV = r"\\.\DISPLAY1"
    RECTS = [(100, 100, 700, 600), (200, 150, 800, 650), (300, 200, 900, 700)]
    SETTLE = None

    def setUp(self):
        super().setUp()
        hs = [self.open(f"Page {i}", self.alpha, 101, cls="BrowserWindowClass", rect=r)
              for i, r in enumerate(self.RECTS)]
        m = self.manager(restore_apps=False)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        for _ in range(2):
            m.create_desktop_and_switch(self.DEV)
        m.switch_to(self.DEV, 0)
        m.move_window_to_desktop(hs[1], self.DEV, 1)
        m.move_window_to_desktop(hs[2], self.DEV, 2)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        self.m = self.manager(restore_apps=False)
        if self.SETTLE is not None:
            self.m.settle_ms = self.SETTLE  # (Auto-restore Layout's time from the settings)
        self.m.sync()
        self.new = [self.win.add(f"Page {i}", 0, exe=self.alpha, cls="BrowserWindowClass", rect=(50, 50, 500, 500))
                    for i in range(3)]
        self.m.sync()
        self.assertEqual(self.where(), [(i, r) for i, r in enumerate(self.RECTS)], "put back as they open")

    def where(self):
        out = []
        for h in self.new:
            at = self.m._locate(h)
            out.append((at[1] if at else None, self.win.windows[h].rect))
        return out

    def app_restores_its_session(self, shift=0):
        """The app puts each window where its own session had it, and shows them all."""
        for i, h in enumerate(self.new):
            self.win.windows[h].rect = (600 + 10 * i + shift, 300, 1300 + 10 * i + shift, 800)
            self.win.windows[h].visible = True

    def test_moved_and_shown_by_the_app_right_after_they_are_put_back_again(self):
        self.win.advance(500)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where(), [(0, self.RECTS[0]), (1, self.RECTS[1]), (2, self.RECTS[2])])
        self.assertEqual([self.win.windows[h].visible for h in self.new], [True, False, False],
                         "the ones on other desktops hidden again")

    def test_not_after_the_settle_time(self):
        self.win.advance(self.m.settle_ms + 1)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where()[0], (0, (600, 300, 1300, 800)), "moved later: left where it is")

    def test_at_most_settle_tries_times(self):
        for n in range(DM.SETTLE_TRIES + 1):
            self.win.advance(100)
            self.app_restores_its_session(shift=n)
            self.m.sync()
        self.assertEqual(self.where()[0], (0, (600 + DM.SETTLE_TRIES, 300, 1300 + DM.SETTLE_TRIES, 800)),
                         "an app that keeps moving it wins: no endless fight")

    def test_auto_restore_layout_off_leaves_them_where_the_app_puts_them(self):
        self.m.settle_ms = 0
        self.win.advance(100)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where()[0], (0, (600, 300, 1300, 800)))
        self.assertFalse(self.m._settling)

    def test_after_the_user_switches_desktops_an_app_showing_its_window_gets_it_on_the_shown_desktop(self):
        self.m.create_desktop_and_switch(self.DEV)  # the user: a new desktop, right after the start
        shown = self.m._monitors[self.DEV].current
        self.win.advance(100)
        self.win.windows[self.new[0]].visible = True  # its app shows it again (it was hidden by the switch)
        self.m.sync()
        self.assertEqual(self.where()[0][0], shown, "adopted on the desktop shown, not put back")
        self.assertTrue(self.win.windows[self.new[0]].visible)

    def test_a_window_moved_to_another_desktop_since_is_left_there(self):
        self.m.move_window_to_desktop(self.new[0], self.DEV, 2)
        self.m.sync()
        self.win.advance(100)
        self.m.sync()
        self.assertEqual(self.where()[0][0], 2)


class AppPlacesItsOwnWindowsSlowly(AppPlacesItsOwnWindows):
    """The longest time from the settings: a window its app moves 2.5 s after its placement is still put back."""
    SETTLE = 3000

    def test_still_put_back_after_two_and_a_half_seconds(self):
        self.win.advance(2500)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where(), [(0, self.RECTS[0]), (1, self.RECTS[1]), (2, self.RECTS[2])])


class Setting(unittest.TestCase):
    def setUp(self):
        from src import settings
        self.settings = settings
        self.tmp = tempfile.mkdtemp(prefix="dd-apps-settings-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(settings, "_path", return_value=os.path.join(self.tmp, "display.desktop.settings.json"))
        p.start()
        self.addCleanup(p.stop)

    def test_off_by_default(self):
        self.assertFalse(self.settings.get("RestoreApps"))

    def test_the_settings_checkbox_stores_it(self):
        from src import settings_window as SW
        with mock.patch.object(SW.console, "log") as log:
            self.assertIs(SW.SettingsWindow._set_restore_apps(True), True)
            self.assertTrue(self.settings.get("RestoreApps"))
            self.assertIs(SW.SettingsWindow._set_restore_apps(False), False)
        self.assertFalse(self.settings.get("RestoreApps"))
        self.assertIn("Restore Applications On Restart: off.", log.call_args.args[0])

    def test_the_checkbox_is_the_third_option_row(self):
        from src import settings_window as SW
        from src import strings as L
        self.assertEqual(SW.OPTION_ROWS, 6)
        self.assertEqual(L.t("settings.restoreApps"), "Restore Applications On Restart")
        import inspect
        src = inspect.getsource(SW.SettingsWindow.__init__)
        at = [src.index(f'"{k}"') for k in ("settings.startMenu", "settings.restoreApps", "settings.gpu")]
        self.assertEqual(at, sorted(at), "right under Add To Start Menu, above Use GPU Acceleration")

    def test_a_folder_move_applies_it_to_the_manager(self):
        from src import tray as T
        app = SimpleNamespace(mgr=SimpleNamespace(restore_apps=True))
        self.settings.set("RestoreApps", False)
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False):
            T.TrayApp._apply_options(app)
        self.assertIs(app.mgr.restore_apps, False)


if __name__ == "__main__":
    unittest.main()
