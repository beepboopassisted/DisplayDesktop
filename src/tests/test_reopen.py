# A window closed while DisplayDesktop runs: the app's next window with its instance number goes back
# to its display and position (src/reopen.py, DesktopManager._reopen). Simulated Windows (fakes.py).
from __future__ import annotations

import shutil
import tempfile
import unittest
import unittest.mock

from src import desktop_manager as DM
from src import native as N
from src.desktop_manager import STARTUP_GRACE_MS, DesktopManager
from src.layout import Entry
from src.places import REFRESH_MS
from src import reopen

from fakes import FakeSnapshots, FakeWin

D1, D2 = r"\\.\DISPLAY1", r"\\.\DISPLAY2"
BROWSER = dict(exe=r"C:\Program Files\Web Browser\browser.exe", cls="BrowserWindowClass")
R1 = (100, 100, 900, 700)        # display 1
R2 = (500, 200, 1400, 900)       # display 1
R3 = (2100, 150, 3000, 850)      # display 2
WHERE_WINDOWS_PUTS_IT = (300, 300, 1100, 900)  # display 1


def at(place, size=(800, 600)):
    # A window put back at a place: its top-left, the window's own size (default: WHERE_WINDOWS_PUTS_IT's)
    return place[0], place[1], place[0] + size[0], place[1] + size[1]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ws-test-")
        from src import datafolder
        for name, value in (("left_working", True), ("kept_new", False),
                            ("KEY", r"Software\DisplayDesktop (unit test)")):
            p = unittest.mock.patch.object(datafolder, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.win = FakeWin()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def manager(self) -> DesktopManager:
        m = DesktopManager(win=self.win, snapshots=FakeSnapshots(), directory=self.dir)
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)  # (past the startup grace: the startup restore is over)
        m.sync()
        return m

    def step(self, m):
        # A sync, after positions had time to be recorded (REFRESH_MS).
        self.win.advance(REFRESH_MS)
        m.sync()

    def browser(self, rect, **kw):
        return self.win.add("Web Browser", 0 if rect[0] < 1920 else 1, rect=rect, **dict(BROWSER, **kw))

    def where(self, m, h):
        for dev in (D1, D2):
            for i, s in enumerate(m.desktops_of(dev)):
                if h in s:
                    return dev, i
        return None

    def rect(self, h):
        return self.win.windows[h].rect

    def three(self):
        # Browser #1 and #2 on display 1, #3 opened on display 1 then dragged to display 2.
        m = self.manager()
        b1 = self.browser(R1)
        b2 = self.browser(R2)
        self.step(m)
        b3 = self.browser(WHERE_WINDOWS_PUTS_IT)
        self.step(m)
        self.win.windows[b3].rect = R3  # dragged to display 2
        self.step(m)
        self.assertEqual(self.where(m, b3), (D2, 0))
        return m, b1, b2, b3


class UsersExamples(Base):
    def test_the_third_window_closed_and_reopened_goes_back_to_display_2(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(self.where(m, b4), (D2, 0), "back on display 2")
        self.assertEqual(self.rect(b4), at(R3), "at the closed window's position")
        self.assertTrue(self.win.is_window_visible(b4))
        self.assertEqual((self.rect(b1), self.rect(b2)), (R1, R2), "the others untouched")

    def test_instance_2_closed_the_new_window_takes_its_number_and_place(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b2)
        self.step(m)
        b4 = self.browser(R3)  # (opens on display 2, where #3 is)
        m.sync()
        self.assertEqual(self.where(m, b4), (D1, 0), "#2's display")
        self.assertEqual(self.rect(b4), R2, "#2's position")
        self.assertEqual(self.rect(b3), R3)
        self.assertEqual(m._instances.open[b4][1], 2)


class Dialogs(Base):
    def test_a_dialog_of_the_app_is_not_taken_for_a_closed_window(self):
        # same program and window class as its main windows (as many frameworks make them)
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        dlg = self.win.add("Save As", rect=(400, 400, 800, 600), anchor=b1, **BROWSER)
        m.sync()
        self.step(m)
        self.assertEqual(self.rect(dlg), (400, 400, 800, 600), "neither moved nor resized")
        self.assertIsNone(self.where(m, dlg), "part of its window, not a window of its own")
        self.assertNotIn(dlg, m._instances.open)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual((self.where(m, b4), self.rect(b4)), ((D2, 0), at(R3)), "#3's place still waits")


class Numbers(Base):
    def test_the_lowest_free_number_first(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.win.close(b2)
        self.step(m)
        n1 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual((self.where(m, n1), self.rect(n1)), ((D1, 0), at(R2)), "#2 first")
        n2 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual((self.where(m, n2), self.rect(n2)), ((D2, 0), at(R3)), "then #3")

    def test_two_opening_together_take_the_numbers_oldest_first(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b2)
        self.win.close(b3)
        self.step(m)
        n1 = self.browser(WHERE_WINDOWS_PUTS_IT)
        n2 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(self.rect(n1), at(R2))
        self.assertEqual(self.rect(n2), at(R3))

    def test_a_window_with_no_closed_place_opens_where_windows_puts_it(self):
        m, b1, b2, b3 = self.three()
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)  # #4: never closed
        m.sync()
        self.assertEqual((self.where(m, b4), self.rect(b4)), ((D1, 0), WHERE_WINDOWS_PUTS_IT))

    def test_a_place_is_used_once(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.win.windows[b4].rect = (200, 200, 800, 600)  # moved back to display 1 by hand
        self.step(m)
        self.assertEqual(self.where(m, b4), (D1, 0), "the user's move stays")
        self.assertEqual(self.rect(b4), (200, 200, 800, 600))

    def test_another_app_is_not_affected(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        e = self.win.add("Editor", 0, rect=WHERE_WINDOWS_PUTS_IT, exe=r"C:\Apps\editor.exe", cls="EditorWnd")
        m.sync()
        self.assertEqual((self.where(m, e), self.rect(e)), ((D1, 0), WHERE_WINDOWS_PUTS_IT))

    def test_the_same_program_with_another_window_class_is_another_app(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        d = self.browser(WHERE_WINDOWS_PUTS_IT, cls="BrowserDialogClass")
        m.sync()
        self.assertEqual(self.rect(d), WHERE_WINDOWS_PUTS_IT)

    def test_a_window_whose_program_cannot_be_read_is_not_placed(self):
        m = self.manager()
        a = self.win.add("Admin", 1, rect=R3, exe="")
        self.step(m)
        self.win.close(a)
        self.step(m)
        a2 = self.win.add("Admin", 0, rect=WHERE_WINDOWS_PUTS_IT, exe="")
        m.sync()
        self.assertEqual(self.rect(a2), WHERE_WINDOWS_PUTS_IT)


class Displays(Base):
    def unplug(self, m):
        scr = self.win.screen_list.pop(1)
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()
        return scr

    def plug(self, m, scr):
        self.win.screen_list.append(scr)
        m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        m.sync()

    def test_not_put_back_with_other_displays_attached(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        self.unplug(m)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(self.rect(b4), WHERE_WINDOWS_PUTS_IT, "one display now: not placed")

    def test_put_back_once_the_same_displays_are_attached_again(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        scr = self.unplug(m)
        self.plug(m, scr)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual((self.where(m, b4), self.rect(b4)), ((D2, 0), at(R3)))

    def test_not_placed_while_displays_settle(self):
        m, b1, b2, b3 = self.three()
        self.win.close(b3)
        self.step(m)
        scr = self.win.screen_list.pop(1)
        m.sync()  # (a change under way)
        self.win.screen_list.append(scr)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(self.rect(b4), WHERE_WINDOWS_PUTS_IT)


class States(Base):
    def test_closed_maximized_reopens_maximized_on_its_display(self):
        m = self.manager()
        b1 = self.browser(R1)
        b2 = self.browser(R3)
        self.step(m)
        self.win.set_placement(b2, self.placement(b2, N.SW_SHOWMAXIMIZED))
        self.step(m)
        self.win.close(b2)
        self.step(m)
        b3 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(self.where(m, b3), (D2, 0))
        self.assertEqual(self.win.windows[b3].show_cmd, 3, "maximized")

    def test_a_window_opening_maximized_on_another_display_goes_back_maximized(self):
        # (a browser opens its next window maximized on the display it was started from: a placement never
        # moves the frame of a window shown maximized already)
        m = self.manager()
        self.browser(R1)
        b2 = self.browser(R3)
        self.step(m)
        self.win.set_placement(b2, self.placement(b2, N.SW_SHOWMAXIMIZED))
        self.step(m)
        self.win.close(b2)
        self.step(m)
        b3 = self.browser(WHERE_WINDOWS_PUTS_IT, show_cmd=3)
        m.sync()
        m.sync()
        self.assertEqual(self.where(m, b3), (D2, 0))
        self.assertTrue(self.win.is_zoomed(b3) and self.win.monitor_device_of_window(b3) == D2, "maximized on D2")

    def test_closed_minimized_reopens_normal(self):
        m = self.manager()
        b1 = self.browser(R1)
        b2 = self.browser(R3)
        self.step(m)
        self.win.windows[b2].show_cmd = 2  # minimized
        self.step(m)
        self.win.close(b2)
        self.step(m)
        b3 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual((self.where(m, b3), self.rect(b3)), ((D2, 0), at(R3)))
        self.assertEqual(self.win.windows[b3].show_cmd, 1, "normal, not minimized")

    def on_desktop_2(self):
        # Browser #1 on display 1's desktop 1, #2 on its desktop 2 (shown), #2 closed, desktop 1 shown.
        m = self.manager()
        b1 = self.browser(R1)
        b2 = self.browser(R2)
        self.step(m)
        m.create_desktop_and_switch(D1)
        m.move_window_to_desktop(b2, D1, 1)
        self.step(m)
        self.assertEqual(self.where(m, b2), (D1, 1))
        self.win.close(b2)
        self.step(m)
        m.switch_to(D1, 0)
        self.step(m)
        return m, b1

    def test_reopened_while_another_desktop_is_shown_goes_back_to_its_desktop_and_shows_it(self):
        m, b1 = self.on_desktop_2()
        b3 = self.browser(R3)
        self.win.foreground = b3  # (the window the user just opened)
        m.sync()
        self.assertEqual(self.where(m, b3), (D1, 1), "its own desktop")
        self.assertEqual(self.rect(b3), R2)
        self.assertEqual(m.current_of(D1), 1, "display 1 switched to it")
        self.assertTrue(self.win.is_window_visible(b3), "in view")
        self.assertEqual(self.win.foreground, b3, "it keeps the focus")
        self.assertFalse(self.win.is_window_visible(b1), "desktop 1's window hidden by the switch")
        self.assertEqual(self.where(m, b1), (D1, 0))

    def test_reopened_in_the_background_goes_to_its_desktop_hidden(self):
        m, b1 = self.on_desktop_2()
        b3 = self.browser(R3)  # (not the window in use)
        m.sync()
        self.assertEqual(self.where(m, b3), (D1, 1), "its own desktop")
        self.assertEqual(m.current_of(D1), 0, "no switch")
        self.assertFalse(self.win.is_window_visible(b3), "hidden with its desktop")
        m.switch_to(D1, 1)
        self.assertTrue(self.win.is_window_visible(b3))
        self.assertEqual(self.rect(b3), R2)

    def test_reopened_on_the_desktop_shown_stays_in_view_without_a_switch(self):
        m, b1, b2, b3 = self.three()
        m.create_desktop_and_switch(D2)
        m.switch_to(D2, 0)
        self.win.close(b3)
        self.step(m)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        self.win.foreground = b4
        calls = len(self.win.calls)
        m.sync()
        self.assertEqual((self.where(m, b4), m.current_of(D2)), ((D2, 0), 0))
        self.assertNotIn(("fg", b4), self.win.calls[calls:], "no focus change")

    def test_its_desktop_deleted_since_it_goes_on_the_desktop_shown(self):
        m, b1 = self.on_desktop_2()
        m.delete_desktop(D1, 1)
        self.step(m)
        self.assertEqual(len(m.desktops_of(D1)), 1)
        b3 = self.browser(R3)
        self.win.foreground = b3
        m.sync()
        self.assertEqual(self.where(m, b3), (D1, 0))
        self.assertEqual(len(m.desktops_of(D1)), 1, "no desktop made for it")
        self.assertEqual(self.rect(b3), R2)
        self.assertTrue(self.win.is_window_visible(b3))

    def whole_browser(self):
        # Browser #1 on display 1's desktop 2, #2 on desktop 1, #3 on desktop 3 (desktop 1 shown); the
        # browser then closes all of them (its Exit, a shutdown) and restores its session: all three
        # open again in one go
        m = self.manager()
        b1, b2, b3 = self.browser(R1), self.browser(R2), self.browser(WHERE_WINDOWS_PUTS_IT)
        self.step(m)
        m.create_desktop_and_switch(D1)
        m.create_desktop_and_switch(D1)
        m.move_window_to_desktop(b1, D1, 1)
        m.move_window_to_desktop(b3, D1, 2)
        m.switch_to(D1, 0)
        self.step(m)
        self.assertEqual([self.where(m, h) for h in (b1, b2, b3)], [(D1, 1), (D1, 0), (D1, 2)])
        for h in (b1, b2, b3):
            self.win.close(h)
        self.step(m)
        n1, n2, n3 = (self.browser(WHERE_WINDOWS_PUTS_IT) for _ in range(3))
        return m, n1, n2, n3

    def test_a_whole_session_reopened_goes_back_desktop_by_desktop(self):
        m, n1, n2, n3 = self.whole_browser()
        m.sync()
        self.assertEqual([self.where(m, h) for h in (n1, n2, n3)], [(D1, 1), (D1, 0), (D1, 2)])
        self.assertEqual([self.rect(h) for h in (n1, n2)], [at(R1), at(R2)])

    def test_a_whole_session_reopened_with_the_first_window_in_use(self):
        # The window in use goes back to its desktop, which its display then shows: the switch must not
        # keep the windows opened with it from going back to their own desktops and positions
        m, n1, n2, n3 = self.whole_browser()
        self.win.foreground = n1
        m.sync()
        self.assertEqual(m.current_of(D1), 1, "display 1 shows #1's desktop")
        self.assertEqual([self.where(m, h) for h in (n1, n2, n3)], [(D1, 1), (D1, 0), (D1, 2)])
        self.assertEqual([self.rect(h) for h in (n1, n2)], [at(R1), at(R2)])
        self.assertEqual([self.win.is_window_visible(h) for h in (n1, n2, n3)], [True, False, False])
        m.switch_to(D1, 0)
        self.assertTrue(self.win.is_window_visible(n2))

    def test_a_window_hidden_by_its_app_keeps_its_number(self):
        m, b1, b2, b3 = self.three()
        self.win.windows[b2].visible = False  # (close to tray)
        self.step(m)
        b4 = self.browser(WHERE_WINDOWS_PUTS_IT)
        m.sync()
        self.assertEqual(m._instances.open[b4][1], 4)
        self.assertEqual(self.rect(b4), WHERE_WINDOWS_PUTS_IT)
        self.win.windows[b2].visible = True
        self.step(m)
        self.assertEqual(m._instances.open[b2][1], 2)

    def placement(self, h, cmd):
        wp = self.win.get_placement(h)
        wp.showCmd = cmd
        return wp


class InstancesUnit(unittest.TestCase):
    KEY = ("browser.exe", "C")

    def entry(self, setup=("A",)):
        return Entry(Exe="browser.exe", Class="C", Display="A", Setup=setup)

    def test_numbers(self):
        i = reopen.Instances()
        self.assertEqual([i.number(h, self.KEY) for h in (1, 2, 3)], [1, 2, 3])
        i.closed(2, self.entry())
        self.assertEqual(i.number(4, self.KEY), 2)
        self.assertEqual(i.number(5, ("other.exe", "C")), 1, "per app")

    def test_take_once_and_per_setup(self):
        i = reopen.Instances()
        i.number(1, self.KEY)
        e = self.entry()
        i.closed(1, e)
        i.number(2, self.KEY)
        self.assertIsNone(i.take(("A", "B"), 2), "another setup")
        self.assertIs(i.take(("A",), 2), e)
        self.assertIsNone(i.take(("A",), 2), "once")

    def test_no_place_without_an_entry_or_setup(self):
        i = reopen.Instances()
        i.number(1, self.KEY)
        i.closed(1, None)
        i.number(2, self.KEY)
        i.closed(2, self.entry(setup=()))
        i.number(3, self.KEY)
        self.assertIsNone(i.take(("A",), 3))
        self.assertEqual(i._closed, {})

    def test_prune_frees_numbers_of_gone_windows(self):
        i = reopen.Instances()
        i.number(1, self.KEY)
        i.number(2, self.KEY)
        i.prune(lambda h: h == 2)
        self.assertEqual(i.number(3, self.KEY), 1)
        self.assertNotIn(1, i.open)

    def test_caps(self):
        i = reopen.Instances()
        for h in range(1, reopen.SLOTS_MAX + 3):
            i.number(h, self.KEY)
        for h in range(1, reopen.SLOTS_MAX + 3):
            i.closed(h, self.entry())
        self.assertEqual(len(i._closed[(("A",), self.KEY)]), reopen.SLOTS_MAX)
        for k in range(reopen.KEYS_MAX + 5):
            key = (f"app{k}.exe", "C")
            i.number(-k - 1, key)
            i.closed(-k - 1, self.entry())
        self.assertEqual(len(i._closed), reopen.KEYS_MAX)


if __name__ == "__main__":
    unittest.main()


TOOL = dict(exe=r"C:\Apps\Python\pythonw.exe", cls="TkTopLevel")  # (a made-up script app's window)


class GrowsOnDisplay2(FakeWin):
    # An app that sizes its window for display 2's scale when it lands there (as on WM_DPICHANGED): 1.5 times as big
    def set_placement(self, h, wp):
        ok = super().set_placement(h, wp)
        w = self.windows.get(h)
        if ok and w is not None and w.rect[0] >= 1920 and not getattr(w, "grown", False):
            w.grown = True
            l, t, r, b = w.rect
            w.rect = (l, t, l + (r - l) * 3 // 2, t + (b - t) * 3 // 2)
        return ok


class NeverOffScreen(Base):
    # (user's: "Make sure DD doesn't reposition windows off screen": an app's window dragged partly off the screen and
    # closed came back there, partly off the screen, at its next start, and its drawing broke)

    def tool(self, rect, **kw):
        return self.win.add("Example Tool", 0 if rect[0] < 1920 else 1, rect=rect, **dict(TOOL, **kw))

    def closed_at(self, rect, opens_at=WHERE_WINDOWS_PUTS_IT):
        # A new run: the app's window dragged to `rect` and closed, then its next window opened at `opens_at` (its
        # own size): put back by DisplayDesktop (REOPENED WINDOWS)
        self.dir = tempfile.mkdtemp(prefix="ws-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        m = self.manager()
        h = self.tool(WHERE_WINDOWS_PUTS_IT)
        self.step(m)
        self.win.windows[h].rect = rect
        self.step(m)
        self.win.close(h)
        self.step(m)
        again = self.tool(opens_at)
        m.sync()
        return m, again

    def test_a_window_reopened_where_one_hung_off_the_screen_comes_back_on_it(self):
        for rect, want, where in (
                ((3500, 300, 4300, 900), (3048, 300, 3848, 900), "off display 2's right edge"),
                ((200, 700, 1000, 1300), (200, 448, 1000, 1048), "off the bottom"),
                ((-500, 100, 300, 700), (-8, 100, 792, 700), "off the left edge"),
                ((400, -200, 1200, 400), (400, 0, 1200, 600), "above the top: its title bar on the screen")):
            with self.subTest(where):
                self.win = FakeWin()
                m, again = self.closed_at(rect)
                self.assertEqual((self.where(m, again), self.rect(again)), ((D2 if rect[0] >= 1920 else D1, 0), want),
                                 "moved onto its display, as far as it hung off (EDGE_SLACK over), its size kept")

    def test_a_window_on_the_screen_comes_back_exactly_there(self):
        for rect, where in (((-7, 0, 793, 600), "flush with the left edge (Windows 11's invisible border over it)"),
                            ((3047, 100, 3847, 700), "flush with display 2's right edge"),
                            ((100, 460, 900, 1060), "behind the taskbar: on the screen"),
                            ((1500, 100, 2300, 700), "across both displays")):
            with self.subTest(where):
                self.win = FakeWin()
                m, again = self.closed_at(rect)
                self.assertEqual(self.rect(again), rect)

    def test_a_window_bigger_than_its_display_comes_back_at_its_top_left(self):
        m, again = self.closed_at((100, 100, 900, 700), opens_at=(300, 0, 2300, 1200))  # (2000 x 1200: never resized)
        self.assertEqual(self.rect(again), (-8, 0, 1992, 1200), "its title bar and left edge on its display")
        self.step(m)
        self.assertEqual(self.rect(again), (-8, 0, 1992, 1200), "left there")

    def test_a_window_its_app_grows_on_its_display_is_kept_on_the_screen(self):
        self.win = GrowsOnDisplay2()
        m, again = self.closed_at((2900, 300, 3700, 900))  # (on the screen: 800 x 600)
        self.assertEqual(self.rect(again), (2648, 148, 3848, 1048), "grown to 1200 x 900 there, then moved onto it")
        self.assertEqual(self.where(m, again), (D2, 0))

    def test_load_puts_a_window_saved_off_the_screen_back_on_it(self):
        m = self.manager()
        h = self.tool((200, 700, 1000, 1300))  # (hanging off the bottom)
        self.step(m)
        m.save_desktops()
        self.win.windows[h].rect = (100, 100, 900, 700)
        self.step(m)
        m.load_desktops(start_apps=False)
        m.sync()
        self.assertEqual(self.rect(h), (200, 448, 1000, 1048))
