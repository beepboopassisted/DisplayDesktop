# User's rules: Auto-Restore Applications On Startup acts only at the start Windows makes at sign-in (the Startup
# shortcut's --startup): a start by hand or a restart leaves every window where it is; Load also starts the saved
# apps that don't run and puts their windows on their saved desktops; Restore Applications When Displays Return
# loads the profile in use's saved layout of the displays attached after any display change.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import os
import unittest
from unittest import mock

from src import desktop_manager as DM
from src.desktop_manager import STARTUP_GRACE_MS

from test_restore_apps import Base


class Helpers(Base):
    def where(self, m, h):
        for st in m._monitors.values():
            for i, s in enumerate(st.desktops):
                if h in s:
                    return st.device, i
        return None

    def visible(self, h):
        return self.win.windows[h].visible

    def settled(self, m):
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()


class PlainStart(Helpers):
    # Only the start at sign-in restores: a start by hand or a restart leaves every window where it is
    def arrange(self):
        # alpha on display 1's desktop 1, beta on its desktop 2, then DisplayDesktop quits (every window shown)
        a = self.open("Alpha", self.alpha, 101)
        b = self.open("Beta", self.beta, 102)
        m = self.manager(restore_apps=False)
        m.sync()
        d1 = self.win.screen_list[0].device
        m.create_desktop_and_switch(d1)
        m.move_window_to_desktop(b, d1, 1)
        m.switch_to(d1, 0)
        self.assertFalse(self.visible(b))
        return m, a, b, d1

    def test_a_start_not_at_sign_in_leaves_every_window_where_it_is(self):
        m, a, b, d1 = self.arrange()
        m.snapshot()
        m.restore_all()
        again = self.manager(restore_apps=False)
        again.restore_at_start = False  # (the tray: not the Startup shortcut's start)
        again.sync()
        self.assertEqual((self.where(again, a), self.where(again, b)), ((d1, 0), (d1, 0)), "both stay where they are")
        self.assertEqual(len(again.desktops_of(d1)), 1, "no desktop made again")
        self.assertTrue(self.visible(a) and self.visible(b))
        self.win.advance(1000)
        again.sync()
        self.assertEqual(self.where(again, b), (d1, 0), "nor later in the startup grace")

    def test_nor_once_the_displays_settled(self):
        # (the first sync's displays were taken for displays attached later: 2 s after a start by hand every window went
        # back to the last session's places, matched by count: windows "popped")
        m, a, b, d1 = self.arrange()
        m.snapshot()
        m.restore_all()
        self.win.windows[a].rect = (300, 300, 1000, 800)  # (moved while DisplayDesktop didn't run)
        again = self.manager(restore_apps=False)
        again.restore_at_start = False
        again.sync()
        for _ in range(4):
            self.win.advance(DM.SETUP_SETTLE_MS)
            again.sync()
        self.assertEqual((self.where(again, a), self.where(again, b)), ((d1, 0), (d1, 0)), "both stay where they are")
        self.assertEqual(self.win.windows[a].rect, (300, 300, 1000, 800), "not moved back")
        self.assertTrue(self.visible(b))

    def test_the_sign_in_start_puts_them_back(self):
        m, a, b, d1 = self.arrange()
        m.snapshot()
        m.restore_all()
        again = self.manager(restore_apps=False)  # (restore_at_start on: the Startup shortcut's start)
        again.sync()
        self.assertEqual((self.where(again, a), self.where(again, b)), ((d1, 0), (d1, 1)))
        self.assertFalse(self.visible(b))

    def test_a_crashed_run_s_hidden_windows_are_still_shown(self):
        m, a, b, d1 = self.arrange()  # (then a crash: b stays hidden)
        again = self.manager(restore_apps=False)
        again.restore_at_start = False
        again.sync()
        self.assertTrue(self.visible(b), "shown again (the crash journal): never lost")
        self.assertEqual(self.where(again, b), (d1, 0))

    def test_its_records_keep_nothing_of_the_last_session(self):
        m, a, b, d1 = self.arrange()
        m.snapshot()
        m.restore_all()
        again = self.manager(restore_apps=False)
        again.restore_at_start = False
        again.sync()
        self.assertFalse(again._in_restore_grace, "no restore grace: places not taken aren't kept for late windows")
        self.assertFalse(again._settling)


class LoadStartsApps(Helpers):
    # Load starts the saved apps that don't run and puts their windows on their saved desktops
    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.a = self.open("Alpha", self.alpha, 101, cmd=f'"{self.alpha}" --profile work')
        self.b = self.open("Beta", self.beta, 102)
        self.m = m = self.manager(restore_apps=False)
        self.logged = []
        m.log = self.logged.append
        self.settled(m)
        self.d1 = self.win.screen_list[0].device
        m.create_desktop_and_switch(self.d1)
        m.move_window_to_desktop(self.a, self.d1, 1)  # alpha on desktop 2
        m.switch_to(self.d1, 0)
        self.assertGreater(m.save_desktops(), 0)

    def test_a_saved_app_that_doesn_t_run_starts_and_its_window_goes_to_its_desktop(self):
        m = self.m
        self.win.close(self.a)
        self.win.advance(3000)
        m.sync()
        self.assertEqual(m.load_desktops(), 0)
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [f'"{self.alpha}" --profile work'],
                         "its last known command line; beta runs: not started")
        self.assertEqual(self.popen.call_args.kwargs["cwd"], os.path.dirname(self.alpha))
        self.assertIn("Load: started alpha.exe.", self.logged)
        new = self.open("Alpha", self.alpha, 201)  # (its window opens where Windows puts it)
        self.win.advance(1000)
        m.sync()
        self.assertEqual(self.where(m, new), (self.d1, 1), "on its saved desktop")
        self.assertFalse(self.visible(new), "that desktop isn't shown")

    def test_with_auto_restore_applications_unticked_only_the_open_windows_go_back(self):
        # (user's: Load's "Auto-Restore Applications" checkbox) off: no saved app starts, nothing waited for
        m = self.m
        self.win.close(self.a)
        m.move_window_to_desktop(self.b, self.d1, 1)  # (beta moved off its saved desktop 1)
        m.sync()
        self.assertEqual(m.load_desktops(start_apps=False), 0)
        self.popen.assert_not_called()
        self.assertEqual(getattr(self.win, "started_apps", []), [], "no packaged app either")
        self.assertEqual(m._load_keys, set(), "no app waited for")
        self.assertEqual(self.where(m, self.b), (self.d1, 0), "the open windows still go back")
        self.assertFalse([t for t in self.logged if t.startswith("Load:")], "no start logged")
        self.assertEqual(m.load_desktops(), 0)
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [f'"{self.alpha}" --profile work'],
                         "ticked (the default): alpha starts")

    def test_only_the_apps_load_started_are_placed_and_only_for_a_while(self):
        m = self.m
        self.win.close(self.a)
        m.sync()
        m.load_desktops()
        other = self.open("Beta", self.beta, 103)  # (another beta window: Load didn't start beta)
        self.win.advance(1000)
        m.sync()
        self.assertEqual(self.where(m, other), (self.d1, 0), "adopted where it opened")
        self.assertEqual(m._load_keys, {self.alpha.lower()})
        self.win.advance(DM.LOAD_GRACE_MS)
        m.sync()
        self.assertEqual(m._load_keys, set(), "after LOAD_GRACE_MS no window is placed for Load any more")

    def test_a_program_without_a_known_command_starts_by_its_file(self):
        m = self.m
        self.win.close(self.b)
        m.sync()
        m.load_desktops()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [[self.beta]])

    def test_a_packaged_app_starts_by_its_id(self):
        m = self.m
        calc = self.open("Calculator", r"C:\Windows\System32\ApplicationFrameHost.exe", 300,
                         app="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", cls="ApplicationFrameWindow")
        self.win.advance(3000)
        m.sync()
        m.save_desktops()
        self.win.close(calc)
        m.sync()
        m.load_desktops()
        self.assertEqual(self.win.started_apps, ["Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"])
        self.popen.assert_not_called()

    def browser_saved_then_closed(self):
        # a packaged browser's untitled window saved (its own class), then closed
        app = "Example.WpfBrowser_abcdefghjkmnp!App"  # (made up)
        exe = self.program("WpfBrowser.exe")
        h = self.open("", exe, 300, app=app, cls="HwndWrapper[WpfBrowser;;0a1b2c3d-5d2c-4b1a-9e0f-000000000001]",
                      exstyle=0x40000)
        self.win.advance(3000)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 3)
        self.win.close(h)
        self.m.sync()
        return app, exe

    def test_a_packaged_app_running_without_a_window_starts_while_the_checkbox_is_ticked(self):
        # (user's: its processes without a window (a tray, helpers, a startup boost) have its app id: Load opened none)
        m = self.m
        app, exe = self.browser_saved_then_closed()
        self.open("", exe, 301, app=app, visible=False)  # (only a windowless process of it runs)
        m.load_desktops(start_apps=False)
        self.assertEqual(getattr(self.win, "started_apps", []), [], "Auto-Restore Applications unticked: nothing")
        m.load_desktops()
        self.assertEqual(getattr(self.win, "started_apps", []), [app], "ticked: its window opened")
        self.assertIn("Load: started Example.WpfBrowser.", self.logged)

    def test_a_packaged_app_with_a_window_open_is_not_started_again(self):
        m = self.m
        app, exe = self.browser_saved_then_closed()
        self.open("Other", exe, 302, app=app, cls="WpfBrowserOther", exstyle=0x40000)  # (a window of it, no place)
        self.win.advance(1000)
        m.sync()
        m.load_desktops()
        self.assertEqual(getattr(self.win, "started_apps", []), [], "a window of it is open: none more")

    def test_never_in_test_mode(self):
        m = self.m
        self.win.close(self.a)
        m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=True):
            m.load_desktops()
        self.popen.assert_not_called()

    def test_a_failed_start_is_logged(self):
        m = self.m
        self.win.close(self.a)
        m.sync()
        self.popen.side_effect = OSError(740, "The requested operation requires elevation")
        m.load_desktops()
        self.assertTrue(any(t.startswith("Load: alpha.exe did not start") for t in self.logged), self.logged)
        self.assertFalse(m._load_keys)


class DisplaysChange(Helpers):
    # (user's: Restore Applications When Displays Return "now loads the layout of the current profile associated
    # with the displays. It also restores applications and layouts"; on any display change)
    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        mock.patch.object(DM.paths, "is_test_mode", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.a = self.open("Alpha", self.alpha, 101)
        self.b = self.win.add("Beta", 1, exe=self.beta, pid=102)  # (on display 2)
        self.m = m = self.manager(restore_apps=False)
        self.logged = []
        m.log = self.logged.append
        self.settled(m)
        self.d1, self.d2 = self.win.screen_list[0].device, self.win.screen_list[1].device
        m.create_desktop_and_switch(self.d2)
        m.move_window_to_desktop(self.b, self.d2, 1)  # beta saved on display 2's desktop 2
        self.assertGreater(m.save_desktops(), 0)
        m.move_window_to_desktop(self.b, self.d2, 0)  # then moved: its last known place is desktop 1
        m.switch_to(self.d2, 0)
        self.win.advance(3000)
        m.sync()

    def unplug_and_back(self):
        m = self.m
        self.win.foreground = self.a  # (the window in use stays on the desktop its display shows: not beta)
        second = self.win.screen_list.pop(1)
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()
        self.win.screen_list.append(second)
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()

    def test_the_saved_layout_of_the_displays_back_is_loaded(self):
        self.m.restore_on_return = True
        self.unplug_and_back()
        self.assertEqual(self.where(self.m, self.b), (self.d2, 1), "the saved layout's desktop, not the last known")
        self.assertTrue(any("loading Default's saved layout" in t for t in self.logged), self.logged)

    def test_off_the_last_known_places_as_before(self):
        self.m.restore_on_return = False
        self.unplug_and_back()
        self.assertEqual(self.where(self.m, self.b), (self.d2, 0))

    def test_its_apps_start_too(self):
        self.m.restore_on_return = True
        self.win.close(self.b)
        self.m.sync()
        self.unplug_and_back()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [[self.beta]])

    def test_no_saved_layout_for_them_the_last_known_places(self):
        m = self.m
        m.restore_on_return = True
        m.clear_desktops()  # (nothing saved for these displays any more)
        m.create_desktop_and_switch(self.d2)
        m.move_window_to_desktop(self.b, self.d2, 1)
        m.switch_to(self.d2, 0)
        self.win.advance(3000)
        m.sync()
        self.unplug_and_back()
        self.assertEqual(self.where(m, self.b), (self.d2, 1), "its last known place")
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
