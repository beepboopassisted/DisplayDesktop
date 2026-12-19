# Auto-Restore Applications: places.json records each window's command line and packaged app
# id; after a Windows restart (never after a restart of DisplayDesktop alone) the apps that were open
# start again, once, RELAUNCH_AFTER_MS after the start. No real program is ever started.
from __future__ import annotations

import winlogon_guard  # (never Windows' real "restart apps" option)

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
WPF_APP = "Example.WpfBrowser_abcdefghjkmnp!App"  # (made up: a packaged browser, one process for every window)
WPF_CLASS = "HwndWrapper[WpfBrowser;;0a1b2c3d-5d2c-4b1a-9e0f-00000000000{}]"  # (a new GUID per window)
APPWINDOW = 0x40000


def placed(place, size):
    # A window put back at a place: its top-left, the window's own size (never resized)
    return place[0], place[1], place[0] + size[0], place[1] + size[1]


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
        # A session with these windows: alpha twice in one process and once in another, beta, a Store
        # app in two windows, a Store app whose id is unknown, an elevated program (no command line) and
        # a program whose file is gone. Then every exit's last record, and the computer restarts.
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
        # Syncs until RELAUNCH_AFTER_MS after the start; returns the Popen calls.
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
        self.assertEqual(self.win.windows[b].rect, (100, 100, 500, 500), "its last known place, its own size")


class StoreAppWindows(Base):
    # A packaged app with several windows, each its own process (a calculator: a start = one more window):
    # started again until every window of it is back; one at a time (an app reopening its own windows
    # gets them back with one start); nothing more once a start brings none
    DEV = r"\\.\DISPLAY1"
    RECTS = [(100, 100, 500, 600), (520, 100, 920, 600), (940, 100, 1340, 600)]
    BACK = sorted(placed(r, (340, 440)) for r in RECTS)  # the started windows (340x440) at those places

    def setUp(self):
        super().setUp()
        hs = [self.open("Calculator", pid=201 + i, app=CALC, rect=r, **STORE) for i, r in enumerate(self.RECTS)]
        m = self.manager(restore_apps=False)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        m.create_desktop_and_switch(self.DEV)
        m.switch_to(self.DEV, 0)
        m.move_window_to_desktop(hs[2], self.DEV, 1)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        self.new = []
        self.per_start = 1  # windows each start opens
        self.win.start_app = self.start_app
        self.started = []

    def start_app(self, app):
        self.started.append(app)
        for _ in range(self.per_start):
            h = self.win.add("Calculator", 0, rect=(60, 60, 400, 500), **STORE)
            self.win.app_ids[h] = app
            self.new.append(h)

    def run_for(self, m, ms, step=1000):
        with mock.patch("subprocess.Popen"), mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            for _ in range(ms // step):
                self.win.advance(step)
                m.sync()

    def test_every_window_of_it_comes_back_to_its_place(self):
        m = self.manager()
        logged = []
        m.log = logged.append
        m.sync()
        self.run_for(m, 30_000)
        self.assertEqual(self.started, [CALC] * 3, "one start per window")
        self.assertEqual(len(self.new), 3)
        self.assertEqual(sorted(self.win.windows[h].rect for h in self.new), self.BACK,
                         "each in its own place")
        self.assertEqual(sorted(m._locate(h)[1] for h in self.new), [0, 0, 1], "and on its own desktop")
        self.assertEqual(m._places.waiting_for(CALC), 0)
        self.assertEqual(logged.count("Auto-Restore Applications: started Calculator."), 3,
                         "named by its package, not the entry point (\"App\")")
        self.assertFalse(m._app_starts, "nothing left to do")

    def test_the_next_start_waits_the_auto_restore_slider_s_time(self):
        # the slider's lowest step (0.5 s now), its highest, and the time it is set to; a smaller lowest
        # step later is tested the same way (syncs here every STEP ms, well under it)
        from src import settings
        for n, ms in enumerate(sorted({settings.SETTLE_MIN_MS, settings.SETTLE_MAX_MS, DM.SETTLE_MS})):
            with self.subTest(ms=ms):
                if n:
                    self.setUp()  # (the same session again, from its own folder)
                ticks, taken = [], []
                step = max(1, min(50, ms // 10))
                m = self.manager()
                m.app_settle_ms = ms  # (the tray: settings.settle_ms_stored())
                self.win.start_app = lambda app: (ticks.append(self.win.tick), self.start_app(app))
                m.sync()
                with mock.patch("subprocess.Popen"), mock.patch.object(DM.paths, "is_test_mode", return_value=False):
                    last = m._places.waiting_for(CALC)
                    for _ in range((DM.RELAUNCH_AFTER_MS + 3 * ms) // step + 40):
                        self.win.advance(step)
                        m.sync()
                        left = m._places.waiting_for(CALC)
                        if left < last:
                            taken.append(self.win.tick)  # (a window of it took its place)
                        last = left
                self.assertEqual(len(ticks), 3, "one start per window")
                for i in (1, 2):
                    waited = ticks[i] - taken[i - 1]
                    self.assertGreaterEqual(waited, ms, "never before the slider's time")
                    self.assertLess(waited, ms + step, "and right after it")
                    self.assertEqual(taken[i - 1], ticks[i - 1] + step, "(the window was taken at the next sync)")

    def test_an_app_bringing_back_all_its_windows_at_once_is_started_once(self):
        self.per_start = 3
        m = self.manager()
        m.sync()
        self.run_for(m, 60_000)
        self.assertEqual(self.started, [CALC])
        self.assertEqual(sorted(self.win.windows[h].rect for h in self.new), self.BACK)

    def test_a_start_that_brings_no_window_ends_it(self):
        self.per_start = 0
        m = self.manager()
        logged = []
        m.log = logged.append
        m.sync()
        self.run_for(m, 60_000)
        self.assertEqual(self.started, [CALC], "never started again and again")
        self.assertTrue(any("brought no window: 3 not started" in t for t in logged), logged)
        self.assertFalse(m._app_starts)

    def test_a_copy_windows_started_again_comes_first_then_the_missing_ones(self):
        m = self.manager()
        m.sync()
        self.start_app(CALC)  # (Windows' own restart: one window, before DisplayDesktop's turn)
        self.started.clear()
        self.run_for(m, 30_000)
        self.assertEqual(self.started, [CALC] * 2, "only the two still missing")
        self.assertEqual(sorted(self.win.windows[h].rect for h in self.new), self.BACK)

    def test_a_copy_already_running_without_a_window_gets_one_start_after_the_wait(self):
        m = self.manager()
        m.sync()
        bg = self.win.add("Calculator", 0, visible=False, **STORE)
        self.win.app_ids[bg] = CALC  # (runs, no window yet)
        self.run_for(m, DM.RELAUNCH_AFTER_MS + DM.APP_WAIT_MS - 2000)
        self.assertEqual(self.started, [], "waited on first")
        self.run_for(m, 30_000)
        self.assertEqual(len(self.started), 3)

    def test_nothing_after_the_startup_grace(self):
        self.per_start = 0
        m = self.manager()
        m.sync()
        self.run_for(m, DM.RELAUNCH_AFTER_MS)
        self.win.advance(STARTUP_GRACE_MS)
        m.sync()
        self.assertFalse(m._app_starts, "no place waits any more")
        self.assertEqual(self.started, [CALC])


class AppPlacesItsOwnWindows(Base):
    # A browser restoring its own session moves its windows (and shows them) a moment after they open,
    # after DisplayDesktop put them back: they are put back again, so every one of them ends in its place,
    # not only the first ones.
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
            self.m.settle_ms = self.SETTLE  # (Auto-Restore Applications's time from the settings)
        self.m.sync()
        self.new = [self.win.add(f"Page {i}", 0, exe=self.alpha, cls="BrowserWindowClass", rect=(50, 50, 500, 500))
                    for i in range(3)]
        self.m.sync()
        self.assertEqual(self.where(), [(i, placed(r, (450, 450))) for i, r in enumerate(self.RECTS)],
                         "put back as they open (their own 450x450)")

    def where(self):
        out = []
        for h in self.new:
            at = self.m._locate(h)
            out.append((at[1] if at else None, self.win.windows[h].rect))
        return out

    def app_restores_its_session(self, shift=0):
        # The app puts each window where its own session had it, and shows them all.
        for i, h in enumerate(self.new):
            self.win.windows[h].rect = (600 + 10 * i + shift, 300, 1300 + 10 * i + shift, 800)
            self.win.windows[h].visible = True

    def test_moved_and_shown_by_the_app_right_after_they_are_put_back_again(self):
        self.win.advance(500)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where(), [(i, placed(r, (700, 500))) for i, r in enumerate(self.RECTS)])  # the app's size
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

    def test_auto_restore_off_leaves_them_where_the_app_puts_them(self):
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
    # The longest time from the settings: a window its app moves 2.5 s after its placement is still put back.
    SETTLE = 3000

    def test_still_put_back_after_two_and_a_half_seconds(self):
        self.win.advance(2500)
        self.app_restores_its_session()
        self.m.sync()
        self.assertEqual(self.where(), [(i, placed(r, (700, 500))) for i, r in enumerate(self.RECTS)])  # the app's size


class ShutdownKinds(Relaunch):
    # Every way Windows ends the session counts: a full restart (uptime from 0), a shutdown with Fast
    # Startup (uptime goes on: only the sign-in is new), a sign-out; and the displays attached at the
    # next sign-in may differ (a monitor still waking up, other Remote Desktop displays).
    EXPECTED = None

    def setUp(self):
        super().setUp()
        self.EXPECTED = sorted([f'"{self.alpha}" --one', f'"{self.alpha}" --three', f'"{self.beta}"'])

    def fast_startup_shutdown(self):
        # The apps close with the session, DisplayDesktop's last record is written, the kernel is
        # resumed at the next power-on (uptime and the clock go on), and the user signs in again.
        m = self.run_then_reboot(reboot=False)
        for h in list(self.win.windows):
            self.win.close(h)
        self.win.advance(90_000)
        self.win.logon += 1
        self.win.next_pid = 9000
        return m

    def test_a_shutdown_with_fast_startup_starts_the_apps_again(self):
        self.fast_startup_shutdown()
        m2 = self.manager()
        self.assertTrue(m2._places.last_boot, "another sign-in")
        popen = self.relaunch(m2)
        self.assertEqual(self.started(popen), self.EXPECTED)
        self.assertEqual(self.win.started_apps, [CALC])

    def test_the_apps_closing_before_displaydesktop_s_last_record_still_start_again(self):
        self.open("Beta", self.beta, 102, cmd=f'"{self.beta}"')
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        for h in list(self.win.windows):
            self.win.close(h)  # (closed by the shutdown first)
        self.win.advance(1_000)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        popen = self.relaunch(self.manager())
        self.assertEqual(self.started(popen), [f'"{self.beta}"'])

    def test_with_fewer_displays_at_sign_in_the_apps_still_start(self):
        self.run_then_reboot()
        self.assertEqual(self.places()["Displays"], ["MON-A", "MON-B"])
        self.win.screen_list.pop(1)  # (display 2 not there yet)
        popen = self.relaunch(self.manager())
        self.assertEqual(self.started(popen), self.EXPECTED)

    def test_the_apps_of_the_last_setup_not_another_setup_s_older_ones(self):
        self.open("Beta", self.beta, 102, cmd=f'"{self.beta}"')
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        scr = self.win.screen_list.pop(1)  # one display: alpha opened there, beta closed
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()
        self.open("Alpha 1", self.alpha, 101, cmd=f'"{self.alpha}" --one')
        self.win.close(next(h for h, w in self.win.windows.items() if w.title == "Beta"))
        m.sync()
        self.win.advance(60_000)  # (closed by the user a minute before the shutdown)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        self.win.screen_list.append(scr)  # both displays at the next sign-in
        popen = self.relaunch(self.manager())
        self.assertEqual(self.started(popen), [f'"{self.alpha}" --one'], "never the other setup's beta")

    def test_a_format_7_file_without_sign_in_and_displays_still_works_after_a_restart(self):
        self.run_then_reboot()
        path = os.path.join(self.dir, PLACES_FILE)
        data = self.places()
        del data["Logon"], data["Displays"]
        data["Format"] = 7
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        popen = self.relaunch(self.manager())
        self.assertEqual(self.started(popen), self.EXPECTED)

    def test_the_sign_in_is_written(self):
        self.run_then_reboot(reboot=False)
        self.assertEqual(self.places()["Logon"], self.win.logon)
        self.assertGreaterEqual(paths.FORMAT, 9)
        self.assertIs(paths.MIGRATIONS[7], paths._from_7)
        self.assertIs(paths.MIGRATIONS[8], paths._from_8)

    def test_displaydesktop_alone_restarted_in_the_same_sign_in_starts_nothing_and_says_why(self):
        self.run_then_reboot(reboot=False)
        m2 = self.manager()
        logged = []
        m2.log = logged.append
        popen = self.relaunch(m2)
        popen.assert_not_called()
        self.assertTrue(any("nothing to start" in t for t in logged), logged)

    def test_an_app_that_already_runs_is_named_in_the_log(self):
        self.run_then_reboot()
        m2 = self.manager()
        logged = []
        m2.log = logged.append
        self.win.add("Splash", 0, exe=self.beta, cls="Splash", visible=False)
        self.relaunch(m2)
        self.assertIn("Auto-Restore Applications: beta.exe already runs.", logged)


class DisplayBack(Base):
    # The last session (Windows shut down) had displays A and B; Windows starts with A only. Auto-Restore
    # Applications: every app starts at startup, and a window that finds no place among these displays goes
    # to the main display's desktop 1. Restore Applications When Displays Return: when the same B (by name)
    # is attached again, the windows go back to their places and the apps the startup didn't start do.

    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.open("Alpha", self.alpha, 101, cmd=f'"{self.alpha}"')
        b = self.win.add("Beta", 1, exe=self.beta, pid=102)  # (on display B)
        self.win.command_lines[102] = f'"{self.beta}"'
        self.beta_rect = self.win.windows[b].rect
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        self.end(m)
        self.win.reboot()
        self.second = self.win.screen_list.pop(1)  # display B unplugged while off
        self.d1, self.d2 = self.win.screen_list[0].device, self.second.device

    def end(self, m, quit_=False):
        if quit_:
            m.mark_quit()  # (tray Exit / run stop)
        m.snapshot()
        m.restore_all()

    def start(self, restore_apps=True, on_return=True):
        self.m = self.manager(restore_apps=restore_apps)
        self.m.restore_on_return = on_return
        self.logged = []
        self.m.log = self.logged.append
        self.m.sync()
        self.win.advance(DM.RELAUNCH_AFTER_MS)
        self.m.sync()
        return self.m

    def attach(self, name="MON-B", later_ms=60_000):
        self.win.advance(later_ms)
        self.m.sync()
        self.win.monitor_ids[self.d2] = name
        self.win.screen_list.append(self.second)
        self.m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        self.m.sync()

    def opens(self, title, exe):
        h = self.win.add(title, 0, exe=exe)  # (Windows opens it on display A)
        self.win.advance(1000)
        self.m.sync()
        return h

    def started(self):
        return sorted(c.args[0] for c in self.popen.call_args_list)

    def test_startup_starts_every_app_and_their_windows_go_to_the_main_display_s_desktop_1(self):
        m = self.start()
        self.assertEqual(self.started(), sorted([f'"{self.alpha}"', f'"{self.beta}"']),
                         "displays not the last session's: every app still starts")
        m.create_desktop_and_switch(self.d1)  # (the main display shows its desktop 2 now)
        a = self.opens("Alpha", self.alpha)
        b = self.opens("Beta", self.beta)
        mine = self.opens("Notes", r"C:\Apps\notes.exe")  # (an app DisplayDesktop didn't start)
        st = m._monitors[self.d1]
        for h in (a, b):
            self.assertEqual(m._locate(h), (st, 0), "on the main display's desktop 1")
            self.assertFalse(self.win.is_window_visible(h), "(desktop 1 is not the one shown)")
        self.assertEqual(m._locate(mine), (st, 1), "another app's window: where it opened")

    def test_quit_by_the_user_starts_nothing_after_the_restart(self):
        self.win.screen_list.append(self.second)
        self.open("Gamma", self.alpha, 301, cmd=f'"{self.alpha}" --g')
        m = self.manager(restore_apps=False)  # (a session in between: it starts nothing itself)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        self.end(m, quit_=True)
        with open(os.path.join(self.dir, PLACES_FILE), encoding="utf-8") as fh:
            self.assertIs(json.load(fh)["Quit"], True)
        self.win.reboot()
        m2 = self.start()
        self.assertEqual(self.started(), [], "the apps closed after DisplayDesktop was quit stay closed")
        self.assertIn("Auto-Restore Applications: nothing to start (DisplayDesktop was quit before Windows "
                      "ended the session).", self.logged)
        self.win.advance(STARTUP_GRACE_MS + 1)
        m2.sync()
        with open(os.path.join(self.dir, PLACES_FILE), encoding="utf-8") as fh:
            self.assertNotIn("Quit", json.load(fh), "this run's records: not quit")

    def test_windows_ending_the_session_keeps_no_quit_mark(self):
        with open(os.path.join(self.dir, PLACES_FILE), encoding="utf-8") as fh:
            self.assertNotIn("Quit", json.load(fh))

    def test_the_same_display_back_starts_its_apps_and_their_windows_go_back_to_it(self):
        self.start(restore_apps=False)
        self.assertEqual(self.started(), [], "Auto-Restore Applications off: nothing at startup")
        self.attach(later_ms=STARTUP_GRACE_MS * 3)  # (long after the startup grace)
        self.assertEqual(self.started(), sorted([f'"{self.alpha}"', f'"{self.beta}"']))
        self.assertIn("Restore Applications When Displays Return: the displays are back: starting their apps.",
                      self.logged)
        h = self.opens("Beta", self.beta)
        self.assertEqual(self.win.windows[h].rect, self.beta_rect, "back on display B, at its place")
        self.assertEqual(self.win.monitor_device_of_window(h), self.d2)

    def test_with_both_on_the_return_moves_the_windows_back_and_starts_nothing_again(self):
        m = self.start()
        a = self.opens("Alpha", self.alpha)
        b = self.opens("Beta", self.beta)
        self.win.close(a)  # (the user closes alpha while B is away)
        m.sync()
        self.attach()
        self.assertEqual(self.popen.call_count, 2, "started once, at startup: alpha, closed since, stays closed")
        self.assertEqual(self.win.windows[b].rect, self.beta_rect, "beta back on display B")
        self.assertEqual(self.win.monitor_device_of_window(b), self.d2)

    def test_once_only(self):
        self.start(restore_apps=False)
        self.attach()
        self.win.screen_list.pop(1)
        self.m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        self.m.sync()
        self.attach()
        self.assertEqual(self.started(), sorted([f'"{self.alpha}"', f'"{self.beta}"']))

    def test_another_display_attached_starts_nothing(self):
        self.start(restore_apps=False)
        self.attach(name="MON-C")
        self.assertEqual(self.started(), [])

    def test_the_option_off_starts_nothing_when_the_display_returns(self):
        self.start(restore_apps=False, on_return=False)
        self.attach()
        self.assertEqual(self.started(), [])

    def test_an_app_already_running_is_not_started_again(self):
        self.start(restore_apps=False)
        self.win.add("Beta", 0, exe=self.beta)  # (the user opened it meanwhile, on display A)
        self.attach()
        self.assertEqual(self.started(), [f'"{self.alpha}"'])

    def test_started_with_the_last_session_s_displays_nothing_waits_for_a_return(self):
        self.win.screen_list.append(self.second)
        m = self.start()
        self.assertEqual(m._places._last_entries, [], "a normal start")
        self.assertEqual(self.started(), sorted([f'"{self.alpha}"', f'"{self.beta}"']))
        self.assertEqual(m._to_main_apps, set(), "recognized displays: windows go to their places")


class DisplaysBackWithASave(Base):
    # Restore Applications When Displays Return with a saved layout for the displays back: Load runs, and the last
    # record's apps start too (code review: twice for an app in both; the relaunched apps' windows never placed)
    CALC = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    end, start, attach, opens, started = (DisplayBack.end, DisplayBack.start, DisplayBack.attach, DisplayBack.opens,
                                          DisplayBack.started)

    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.open("Alpha", self.alpha, 101, cmd=f'"{self.alpha}"')
        calc = self.win.add("Calculator", 1, exe=STORE["exe"], cls=STORE["cls"], pid=201)  # (on display B)
        self.win.app_ids[calc] = self.CALC
        m = self.manager(restore_apps=False)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        self.assertEqual(m.save_desktops(), 2)  # (the saved layout: alpha and the calculator)
        z = self.win.add("Zeta", 1, exe=self.beta, pid=102)  # (opened after Save: only in the last record)
        self.win.command_lines[102] = f'"{self.beta}"'
        self.zeta_rect = self.win.windows[z].rect
        self.win.advance(3000)
        m.sync()
        self.end(m)
        self.win.reboot()
        self.second = self.win.screen_list.pop(1)
        self.d1, self.d2 = self.win.screen_list[0].device, self.second.device

    def test_an_app_both_saved_and_last_recorded_starts_once(self):
        self.start(restore_apps=False)
        self.attach()
        self.assertEqual(getattr(self.win, "started_apps", []).count(self.CALC), 1)
        self.assertEqual(self.started().count(f'"{self.alpha}"') + self.started().count([self.alpha]), 1,
                         "alpha too: once")

    def test_an_app_only_in_the_last_record_gets_its_window_back(self):
        self.start(restore_apps=False)
        self.attach(later_ms=STARTUP_GRACE_MS + 1000)  # (after the startup grace: only the displays-back one helps)
        self.assertIn(f'"{self.beta}"', self.started(), "zeta (beta.exe) started: it isn't in the saved layout")
        z = self.opens("Zeta", self.beta)  # (its window opens on display A)
        self.assertEqual(self.m._locate(z)[0].device, self.d2, "its recorded display")
        self.assertEqual(self.win.windows[z].rect[:2], self.zeta_rect[:2])

class PackagedBrowserStartsOnce(Base):
    # (user's report: a packaged browser whose one window was recorded came back as two; its windows have no title: app
    # windows by their style) One window of it on display B in the last session; Windows starts with display A only
    def setUp(self):
        super().setUp()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.exe = self.program("WpfBrowser.exe")
        self.browser(1, pid=301)
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        self.second = self.win.screen_list.pop(1)  # (display B not attached yet at the sign-in)
        self.logged = []

    def browser(self, monitor=0, n=1, **kw):
        h = self.win.add("", monitor, exe=self.exe, cls=WPF_CLASS.format(n), exstyle=APPWINDOW, **kw)
        self.win.app_ids[h] = WPF_APP
        return h

    def start(self, on_return=True):
        m = self.manager()
        m.restore_on_return = on_return
        m.log = self.logged.append
        m.sync()
        return m

    def run_for(self, m, ms, step=1000):
        for _ in range(ms // step):
            self.win.advance(step)
            m.sync()

    def test_displays_back_before_the_startup_s_turn_start_it_once(self):
        # (a monitor waking up a second after the sign-in: Restore Applications When Displays Return starts it; the
        # startup's turn comes before its process runs)
        m = self.start()
        self.win.advance(1000)
        self.win.screen_list.append(self.second)
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()
        self.assertEqual(getattr(self.win, "started_apps", []), [WPF_APP], "the displays back: started")
        self.run_for(m, DM.RELAUNCH_AFTER_MS)
        self.assertEqual(self.win.started_apps, [WPF_APP], "the startup's turn: not started again")
        self.assertIn("Auto-Restore Applications: nothing more to start (started already).", self.logged)
        h = self.browser(0, n=2)  # (its window opens on display A, untitled)
        self.run_for(m, 2000)
        self.assertEqual(m._locate(h)[0].device, self.second.device, "back on display B")
        self.run_for(m, 60_000, step=5000)
        self.assertEqual(self.win.started_apps, [WPF_APP], "never a second window")
        self.assertFalse(m._app_starts)

    def test_its_own_window_taking_no_place_is_never_followed_by_one_of_ours(self):
        # (it runs at the sign-in without its windows: a background or tray process of its package has its app id; then
        # a window of it opens by itself, and takes no place: display B isn't attached)
        self.browser(0, n=3, visible=False)
        m = self.start(on_return=False)
        self.run_for(m, DM.RELAUNCH_AFTER_MS)
        self.assertIn("Auto-Restore Applications: Example.WpfBrowser already runs.", self.logged)
        self.browser(0, n=4)
        self.run_for(m, DM.APP_WAIT_MS + 10_000)
        self.assertEqual(getattr(self.win, "started_apps", []), [], "its own window: none of ours")
        self.assertIn("Auto-Restore Applications: Example.WpfBrowser opened a window itself: not started.", self.logged)
        self.assertFalse(m._app_starts)

    def test_without_its_window_it_still_gets_one_start_after_the_wait(self):
        self.browser(0, n=3, visible=False)
        m = self.start(on_return=False)
        self.run_for(m, DM.RELAUNCH_AFTER_MS + DM.APP_WAIT_MS + 10_000)
        self.assertEqual(self.win.started_apps, [WPF_APP], "no window came: one start of ours")


class LoadAndStartupStarts(Base):
    # (code review: a Load shortly before the sign-in start's relaunch started a packaged app twice; Load's started
    # apps' windows were taken by the last session's places in the displays-back grace)
    CALC = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    end, start, attach, opens, started = (DisplayBack.end, DisplayBack.start, DisplayBack.attach, DisplayBack.opens,
                                          DisplayBack.started)

    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)

    def test_a_load_before_the_relaunch_starts_a_packaged_app_once(self):
        calc = self.win.add("Calculator", 0, exe=STORE["exe"], cls=STORE["cls"], pid=201)
        self.win.app_ids[calc] = self.CALC
        m = self.manager(restore_apps=False)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        self.assertEqual(m.save_desktops(), 1)
        self.end(m)
        self.win.reboot()
        m2 = self.manager(restore_apps=True)
        m2.sync()
        self.win.advance(1000)
        m2.load_desktops()  # (Load before the relaunch)
        self.win.advance(DM.RELAUNCH_AFTER_MS)
        m2.sync()
        self.assertEqual(getattr(self.win, "started_apps", []).count(self.CALC), 1)

    def test_load_s_started_app_window_takes_the_saved_place_in_the_displays_back_grace(self):
        a = self.open("Alpha", self.alpha, 101, cmd=f'"{self.alpha}"')
        self.win.add("Beta", 1, exe=self.beta, pid=102)
        self.win.command_lines[102] = f'"{self.beta}"'
        m = self.manager(restore_apps=False)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        self.assertEqual(m.save_desktops(), 2)
        saved_rect = self.win.windows[a].rect
        self.win.windows[a].rect = (600, 400, 1400, 1000)  # (moved since: its last known place)
        self.win.advance(3000)
        m.sync()
        self.end(m)
        self.win.reboot()
        self.second = self.win.screen_list.pop(1)
        self.d1, self.d2 = self.win.screen_list[0].device, self.second.device
        self.start(restore_apps=False)
        self.attach(later_ms=STARTUP_GRACE_MS + 1000)  # (Load runs: it starts alpha and beta)
        self.assertIn(f'"{self.alpha}"', self.started())
        a2 = self.opens("Alpha", self.alpha)
        self.assertEqual(self.win.windows[a2].rect[:2], saved_rect[:2], "the saved layout's place, Load's")

class Setting(unittest.TestCase):
    # Windows' RestartApps value (Winlogon) follows Auto-Restore Applications; here a throw-away HKCU key
    KEY = r"Software\DisplayDesktop (unit test winlogon)"

    def setUp(self):
        import winreg
        from src import startup
        self.winreg, self.startup = winreg, startup
        self.real = startup._value(winlogon_guard.REAL, startup.RESTART_APPS)
        self.drop()
        self.addCleanup(self.drop)
        for p in (mock.patch.object(startup, "WINLOGON", self.KEY),
                  mock.patch.object(startup, "can_manage", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        s = self.startup
        self.assertEqual(s._value(winlogon_guard.REAL, s.RESTART_APPS), self.real, "the real value is never touched")

    def drop(self):
        try:
            self.winreg.DeleteKey(self.winreg.HKEY_CURRENT_USER, self.KEY)
        except FileNotFoundError:
            pass

    def stored(self):
        return self.startup._value(self.KEY, self.startup.RESTART_APPS)

    def test_off_without_a_value(self):
        self.assertIs(self.startup.restarts_apps(), False)

    def test_windows_values(self):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:
            for data, kind, on in ((1, winreg.REG_DWORD, True), (0, winreg.REG_DWORD, False),
                                   ("1", winreg.REG_SZ, False)):
                winreg.SetValueEx(k, self.startup.RESTART_APPS, 0, kind, data)
                self.assertIs(self.startup.restarts_apps(), on, (data, kind))

    # (a Settings dialog with no controls; the settings in a dict, Start With Windows as `startup_on` says)
    def dialog(self, SW, told, startup_on=True):
        self.stored_settings = dict(SW.settings.DEFAULTS, ReturnRestore=False)  # (the slider serves both)
        for p in (mock.patch.object(SW.settings, "get", side_effect=self.stored_settings.__getitem__),
                  mock.patch.object(SW.settings, "set", side_effect=self.stored_settings.__setitem__),
                  mock.patch.object(self.startup, "is_enabled", side_effect=lambda: self.startup_on)):
            p.start()
            self.addCleanup(p.stop)
        self.startup_on = startup_on
        dlg = SimpleNamespace(_controls={}, _on_settle=told.append, _show_auto_restore=lambda: None,
                              _follow_auto_restore=SW.SettingsWindow._follow_auto_restore)
        dlg._auto_restore_changed = lambda: SW.SettingsWindow._auto_restore_changed(dlg)
        return dlg

    def test_the_checkbox_sets_the_setting_and_windows_option(self):
        from src import settings_window as SW
        told = []
        dlg = self.dialog(SW, told)
        with mock.patch.object(SW.console, "log") as log:
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, False), False)
            self.assertIs(self.stored(), None, "Windows' option off already: nothing written")
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, True), True)
            self.assertEqual((self.stored(), self.stored_settings["AutoRestore"]), (1, True))
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, False), False)
        self.assertEqual((self.stored(), self.stored_settings["AutoRestore"]), (0, False))
        self.assertEqual(told, [1000, 1000, 1000], "the manager's put-back time: Layout Restore Delay's, on or off")
        logged = [c.args[0] for c in log.call_args_list]
        self.assertIn("Auto-Restore Applications On Startup: off.", logged)
        self.assertIn("Windows' restart apps option: on.", logged)

    def test_without_start_with_windows_it_is_not_in_effect(self):
        from src import settings_window as SW
        told = []
        dlg = self.dialog(SW, told, startup_on=False)
        with mock.patch.object(SW.console, "log"):
            SW.SettingsWindow._set_auto_restore(dlg, True)
        self.assertEqual((self.stored(), told), (None, [1000]), "stored on, but Windows' option off")
        self.assertIs(self.stored_settings["AutoRestore"], True)

    def test_start_with_windows_turns_it_on_and_off(self):
        from src import settings_window as SW
        told = []
        dlg = self.dialog(SW, told, startup_on=False)

        def set_enabled(on):
            self.startup_on = on
            return on
        with mock.patch.object(self.startup, "set_enabled", side_effect=set_enabled), \
                mock.patch.object(SW.console, "log"):
            self.assertIs(SW.SettingsWindow._set_startup(dlg, True), True)
            self.assertEqual((self.stored(), told), (1, [1000]))
            self.assertIs(SW.SettingsWindow._set_startup(dlg, False), False)
        self.assertEqual((self.stored(), told), (0, [1000, 1000]))

    def test_a_write_failure_is_told(self):
        from src import settings_window as SW
        dlg = self.dialog(SW, [])
        with mock.patch.object(self.startup.winreg, "SetValueEx", side_effect=PermissionError(5, "Access is denied")), \
                mock.patch.object(SW.console, "log"), mock.patch.object(SW.G, "message_box") as box:
            self.assertIs(SW.SettingsWindow._set_auto_restore(dlg, True), True)
        self.assertIn("could not be changed", box.call_args.args[0])
        self.assertIs(self.startup.restarts_apps(), False)

    def test_test_mode_never_reads_nor_writes_it(self):
        with mock.patch.object(self.startup, "can_manage", return_value=False), \
                mock.patch.object(self.startup.winreg, "OpenKey") as op, \
                mock.patch.object(self.startup.winreg, "CreateKeyEx") as cr:
            self.assertIs(self.startup.set_restarts_apps(True), False)
            self.assertIs(self.startup.restarts_apps(), False)
            self.assertIs(self.startup.follow_auto_restore(True), False)
        op.assert_not_called()
        cr.assert_not_called()

    def test_one_option_under_a_line_with_start_with_windows_right_above(self):
        from src import settings_window as SW
        from src import strings as L
        self.assertEqual(SW.OPTION_ROWS, 6)
        self.assertEqual(L.t("settings.autoRestore"), "Auto-Restore Applications On Startup")
        self.assertEqual(L.t("settings.returnRestore"), "Restore Applications When Displays Return")
        self.assertNotIn("settings.restoreApps", L._TEXT, "one option: the other is merged into it")
        self.assertFalse(hasattr(SW, "ID_RESTORE_APPS"))
        import inspect
        src = inspect.getsource(SW.SettingsWindow.__init__)
        at = [src.index(f'"{k}"') for k in ("settings.gpu", "settings.startup", "settings.autoRestore",
                                            "settings.returnRestore", "settings.advanced")]
        self.assertEqual(at, sorted(at), "Use GPU Acceleration, Start With Windows, Auto-Restore Applications On "
                                         "Startup under it (user's), then Restore Applications When Displays Return")
        self.assertEqual(SW.RULE_ABOVE, 3, "the line is above the 4th row, Start With Windows")
        self.assertIn("SS_ETCHEDHORZ, ID_RULE,", src)
        self.assertLess(src.index("SS_ETCHEDHORZ, ID_RULE_ADVANCED"), src.index('"settings.advanced"'),
                        "the same line above Show Advanced")

    def test_greyed_while_start_with_windows_is_off_the_slider_never(self):
        from src import settings_window as SW
        enabled = {}
        for usable, on in ((False, False), (False, True), (True, False), (True, True)):
            dlg = SimpleNamespace(_controls={SW.ID_AUTO_RESTORE: 9, SW.ID_RETURN_RESTORE: 8, SW.ID_SETTLE: 1,
                                             SW.ID_SETTLE_VALUE: 2, SW.ID_SETTLE_LABEL: 4},
                                  _auto_restore_usable=lambda u=usable: u)
            dlg._show_sliders = lambda d=dlg: SW.SettingsWindow._show_sliders(d)
            enabled.clear()
            with mock.patch.object(SW.settings, "get", side_effect=lambda k, v=on: v), \
                    mock.patch.object(SW.settings, "stepped", return_value=1000), \
                    mock.patch.object(SW.G, "SendMessageW"), mock.patch.object(SW, "_SetWindowTextW"), \
                    mock.patch.object(SW, "_EnableWindow", side_effect=lambda h, e: enabled.__setitem__(h, e)):
                SW.SettingsWindow._show_auto_restore(dlg)
            self.assertIs(enabled.pop(9), usable, "the checkbox: greyed while Start With Windows is off")
            self.assertIs(enabled.pop(8), usable, "Restore Applications When Displays Return: the same")
            self.assertEqual(enabled, {}, "Layout Restore Delay: never greyed (Load uses it too)")

    def test_usable_while_start_with_windows_is_ticked_or_in_test_mode(self):
        from src import settings_window as SW
        for manage, box, checked, want in ((True, 5, 1, True), (True, 5, 0, False), (True, None, 0, False),
                                           (False, 5, 0, True)):
            dlg = SimpleNamespace(_controls={SW.ID_STARTUP: box} if box else {})
            with mock.patch.object(self.startup, "can_manage", return_value=manage), \
                    mock.patch.object(SW.G, "SendMessageW", return_value=checked):
                self.assertIs(SW.SettingsWindow._auto_restore_usable(dlg), want, (manage, box, checked))

    def test_in_effect_only_with_start_with_windows(self):
        from src import settings
        for stored, startup_on, manage, want in ((True, True, True, True), (True, False, True, False),
                                                 (False, True, True, False), (True, False, False, True)):
            with mock.patch.object(settings, "get", return_value=stored), \
                    mock.patch.object(self.startup, "is_enabled", return_value=startup_on), \
                    mock.patch.object(self.startup, "can_manage", return_value=manage):
                self.assertIs(settings.auto_restore(), want, (stored, startup_on, manage))
                self.assertIs(settings.return_restore(), want, (stored, startup_on, manage))

    def test_displays_return_does_nothing_without_start_with_windows_even_ticked(self):
        from src import settings
        from src import tray as T
        stored = dict(settings.DEFAULTS, ReturnRestore=True)
        for startup_on in (False, True):
            with mock.patch.object(settings, "get", side_effect=stored.__getitem__), \
                    mock.patch.object(self.startup, "is_enabled", return_value=startup_on), \
                    mock.patch.object(self.startup, "can_manage", return_value=True):
                app = SimpleNamespace(mgr=SimpleNamespace(settle_ms=-1, app_settle_ms=-1))
                T.TrayApp._settle_times(app)
            self.assertIs(app.mgr.restore_on_return, startup_on, "in effect only with Start With Windows")
        with mock.patch.object(settings, "get", side_effect=dict(settings.DEFAULTS).__getitem__), \
                mock.patch.object(self.startup, "is_enabled", return_value=True), \
                mock.patch.object(self.startup, "can_manage", return_value=True):
            self.assertIs(settings.return_restore(), False, "off by default")

    def test_restore_applications_when_displays_return_is_a_row_right_above_auto_restore(self):
        from src import settings_window as SW
        told = []
        dlg = self.dialog(SW, told)
        self.assertIs(SW.settings.DEFAULTS["ReturnRestore"], False, "off by default")
        with mock.patch.object(SW.console, "log") as log:
            self.assertIs(SW.SettingsWindow._set_return_restore(dlg, False), False)
            self.assertIs(self.stored_settings["ReturnRestore"], False)
            self.assertIs(SW.SettingsWindow._set_return_restore(dlg, True), True)
        self.assertIn("Restore Applications When Displays Return: off.", [c.args[0] for c in log.call_args_list])
        self.assertEqual(len(told), 2, "the tray hears of each change at once (its settle times and the option)")
        self.assertNotIn(SW.ID_RETURN_RESTORE, SW.IN_BOX)

    def test_the_tray_start_and_a_folder_move_set_windows_option(self):
        # (the manager's app starts are read at start only: a folder move leaves them alone)
        from src import tray as T
        self.startup.set_restarts_apps(True)
        app = SimpleNamespace(mgr=SimpleNamespace(restore_apps=True, set_previews=mock.Mock(), settle_ms=1000))
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False), \
                mock.patch.object(T.console, "log"), \
                mock.patch.object(T.settings, "get", return_value=False):
            T.TrayApp._apply_options(app)
        self.assertIs(app.mgr.restore_apps, True)
        self.assertEqual(self.stored(), 0, "the folder's setting (off): Windows' option off")
        from test_settings import code, init_statements
        body = init_statements(T.TrayApp.__init__)
        self.assertIn(code("restore = at_signin and settings.auto_restore()"), body)
        self.assertIn(code("self.mgr.restore_at_start = self.mgr.restore_apps = restore"), body)
        self.assertIn(code("self._follow_auto_restore()"), body)

if __name__ == "__main__":
    unittest.main()
