# Load and moves on several displays: a fake Windows with four displays of mixed sizes and scales (two 3840×2160, two
# 1920×1080; one above the main display, two to its right, one under the other), all of one model, so told apart by
# position ("Generic Display (3)"). Covered: copies of one app spread over every display and desktop and dragged
# elsewhere, maximized / minimized / full-screen windows, windows closed and opened again (same run and a new run), more
# or fewer windows than saved, Load twice, untitled app windows (WPF), window classes with a new GUID per window, a
# packaged app updated to a new folder, windows too big for their saved display. Every name, path and id here is made up.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import unittest
from unittest import mock

from src import desktop_manager as DM
from src import layout as LY
from src import native as N
from src.desktop_manager import STARTUP_GRACE_MS

from fakes import FakeScreen
from test_restore_apps import Base

D1, D2, D3, D4 = (r"\\.\DISPLAY%d" % i for i in range(1, 5))
MAIN = D3
BOUNDS = {D1: (3840, -540, 5760, 540), D2: (0, -2160, 3840, 0), D3: (0, 0, 3840, 2160), D4: (3840, 540, 5760, 1620)}
WORK = {D1: (3840, -540, 5760, 492), D2: (0, -2160, 3840, -48), D3: (0, 0, 3840, 2112), D4: (3840, 540, 5760, 1572)}
NAMES = {D2: "Generic Display", D3: "Generic Display (2)", D1: "Generic Display (3)", D4: "Generic Display (4)"}
WS_OVERLAPPEDWINDOW = 0x00CF0000
WPF_APP = "Example.WpfBrowser_abcdefghjkmnp!App"  # (a packaged WPF browser: its windows often have no title)


def wpf_exe(version="0.184.3.0"):
    return (r"C:\Program Files\WindowsApps\Example.WpfBrowser_" + version
            + r"_x64__abcdefghjkmnp\Browser\WpfBrowser.exe")


def wpf_class(n):
    # a WPF window's class: a new GUID for every window
    return f"HwndWrapper[WpfBrowser;;{n:08x}-5d2c-4b1a-9e0f-{n * 7919:012x}]"


def rect_on(dev, dx=100, dy=80, w=900, h=600):
    l, t, _, _ = WORK[dev]
    return l + dx, t + dy, l + dx + w, t + dy + h


def four_monitors(win):
    win.screen_list = [FakeScreen(d, BOUNDS[d], WORK[d], d == MAIN) for d in (D1, D2, D3, D4)]
    win.monitor_ids = {d: "MON-" + d[-1] for d in (D1, D2, D3, D4)}
    win.monitor_names = {"MON-" + d[-1]: "Generic Display" for d in (D1, D2, D3, D4)}
    win.cursor_device = MAIN


class Four(Base):
    def setUp(self):
        super().setUp()
        self.popen = mock.patch("subprocess.Popen").start()
        self.addCleanup(mock.patch.stopall)
        four_monitors(self.win)
        self.m = self.new_run()

    def new_run(self):
        # a DisplayDesktop started by hand (not at sign-in): windows stay where they are, Load brings a layout back
        LY._order.clear()
        m = self.manager(restore_apps=False)
        m.restore_at_start = False
        m.sync()
        return m

    # ---- helpers

    def at(self, h, m=None):
        for st in (m or self.m)._monitors.values():
            for i, s in enumerate(st.desktops):
                if h in s:
                    return st.device, i
        return None

    def visible(self, h):
        return self.win.windows[h].visible

    def frame(self, h):
        return self.win.get_window_rect(h)

    def monitor(self, h):
        return self.win.monitor_device_of_window(h)

    def desktops(self, dev, n, m=None):
        m = m or self.m
        st = m._monitors[dev]
        cur = st.current
        while len(st.desktops) < n:
            m.create_desktop_and_switch(dev)
        m.switch_to(dev, cur)

    def open_on(self, dev, title="Page", exe=None, pid=101, i=0, **kw):
        kw.setdefault("rect", rect_on(dev, 100 + 70 * i, 80 + 50 * i))
        h = self.open(title, exe or self.alpha, pid, **kw)
        return h

    def spread(self, plan, exe=None, pid=101, per_process=False, **kw):
        # one window of the app per (display, desktop) in plan, in that order (the order they first appeared)
        hs = []
        for i, (dev, desk) in enumerate(plan):
            hs.append(self.open_on(dev, f"Page {i}", exe, pid + i if per_process else pid, i, **kw))
            self.m.sync()
        for h, (dev, desk) in zip(hs, plan):
            self.assertEqual(self.at(h), (dev, 0), "adopted on its display")
            if desk:
                self.desktops(dev, desk + 1)
                self.m.move_window_to_desktop(h, dev, desk)
        self.m.sync()
        return hs

    def save(self, hs):
        saved = {h: (self.at(h), self.win.windows[h].rect, self.win.windows[h].show_cmd) for h in hs}
        self.assertEqual(self.m.save_desktops(), len(hs))
        return saved

    def all_to(self, hs, dev=MAIN, desk=0):
        # DisplayDesktop's own move (an Overview drag) of each window
        self.desktops(dev, desk + 1)
        for h in hs:
            self.m.move_window_to_desktop(h, dev, desk)
        self.m.sync()
        for h in hs:
            self.assertEqual(self.at(h), (dev, desk))

    def assert_back(self, hs, saved, what=""):
        m = self.m
        for i, h in enumerate(hs):
            (dev, desk), rect, cmd = saved[h]
            self.assertEqual(self.at(h), (dev, desk), f"{what}window {i}: its saved display and desktop")
            w = self.win.windows[h]
            self.assertEqual(w.rect[:2], rect[:2], f"{what}window {i}: its saved position")
            self.assertEqual(self.monitor(h), dev, f"{what}window {i}: Windows counts it on that display too")
            self.assertEqual(w.visible, m._monitors[dev].current == desk, f"{what}window {i}: shown only if its desktop is")
        for _ in range(3):  # (the next syncs leave them there)
            self.win.advance(1000)
            m.sync()
        for i, h in enumerate(hs):
            self.assertEqual(self.at(h), saved[h][0], f"{what}window {i}: still there after the next syncs")

    def show_each(self, hs, saved):
        # every desktop shown in turn: each window appears on its own display, in its saved state
        m = self.m
        for h in hs:
            (dev, desk), rect, cmd = saved[h]
            m.switch_to(dev, desk)
            self.assertTrue(self.visible(h), f"{h:#x} shown with its desktop")
            self.assertEqual(self.monitor(h), dev, f"{h:#x} on its display when shown")
            self.assertEqual(self.win.windows[h].show_cmd, cmd, f"{h:#x} in its saved state")


PLAN = [(D3, 0), (D2, 0), (D1, 0), (D4, 0), (D2, 1), (D1, 2), (D4, 1), (D3, 1)]


class LoadAcrossDisplays(Four):
    def test_the_displays_are_told_apart_by_position_when_all_have_one_name(self):
        self.assertEqual(self.m._monitor_ids, NAMES)

    def test_copies_of_one_app_dragged_onto_the_main_display_go_back_to_every_display_and_desktop(self):
        hs = self.spread(PLAN)
        saved = self.save(hs)
        self.all_to(hs)
        self.assertEqual(self.m.load_desktops(), 0)
        self.assert_back(hs, saved)
        self.show_each(hs, saved)

    def test_on_the_right_display_but_the_wrong_desktop(self):
        hs = self.spread(PLAN)
        saved = self.save(hs)
        for h in hs:
            dev, desk = self.at(h)
            self.desktops(dev, 3)
            self.m.move_window_to_desktop(h, dev, 2 if desk != 2 else 0)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(hs, saved)

    def test_shuffled_over_other_displays_and_desktops(self):
        hs = self.spread(PLAN)
        saved = self.save(hs)
        for i, h in enumerate(hs):
            dev, desk = PLAN[(i + 3) % len(PLAN)]
            self.desktops(dev, desk + 1)
            self.m.move_window_to_desktop(h, dev, desk)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(hs, saved)
        self.show_each(hs, saved)

    def test_moved_by_their_app_onto_the_main_display(self):
        # (not DisplayDesktop's move: the app put them there; adoption follows them)
        hs = self.spread([(D2, 0), (D1, 0), (D4, 0)])
        saved = self.save(hs)
        for i, h in enumerate(hs):
            self.win.windows[h].rect = rect_on(MAIN, 200 + 50 * i, 200)
        self.m.sync()
        self.assertTrue(all(self.at(h) == (MAIN, 0) for h in hs))
        self.m.load_desktops()
        self.assert_back(hs, saved)

    def test_one_window_per_process_of_the_same_program(self):
        hs = self.spread(PLAN, per_process=True)
        saved = self.save(hs)
        self.all_to(hs)
        self.m.load_desktops()
        self.assert_back(hs, saved)

    def test_maximized_copies_go_back_maximized_on_their_displays(self):
        hs = self.spread(PLAN, show_cmd=3)
        for h in hs:
            self.assertEqual(self.frame(h)[:2], (WORK[self.at(h)[0]][0] - 8, WORK[self.at(h)[0]][1] - 8))
        saved = self.save(hs)
        self.all_to(hs)
        for h in hs:
            self.assertEqual(self.monitor(h), MAIN)
        self.m.load_desktops()
        self.assert_back(hs, saved)
        for h in hs:
            dev = saved[h][0][0]
            l, t, r, b = self.frame(h)
            self.assertEqual((l + 8, t + 8, r - 8, b - 8), WORK[dev], "its frame covers its display's work area")
        self.show_each(hs, saved)

    def test_minimized_copies_stay_minimized_on_their_displays(self):
        hs = self.spread([(D2, 0), (D1, 1), (D4, 0)], show_cmd=2)
        saved = self.save(hs)
        self.all_to(hs)
        self.m.load_desktops()
        self.assert_back(hs, saved)
        for h in hs:
            self.assertEqual(self.win.windows[h].show_cmd, 2)

    def test_normal_maximized_and_minimized_mixed(self):
        hs = []
        for i, ((dev, desk), cmd) in enumerate(zip(PLAN, (1, 3, 2, 1, 3, 1, 2, 3))):
            hs.append(self.open_on(dev, f"Page {i}", i=i, show_cmd=cmd))
            self.m.sync()
        for h, (dev, desk) in zip(hs, PLAN):
            if desk:
                self.desktops(dev, desk + 1)
                self.m.move_window_to_desktop(h, dev, desk)
        saved = self.save(hs)
        self.all_to(hs, D1, 1)
        self.m.load_desktops()
        self.assert_back(hs, saved)
        self.show_each(hs, saved)

    def test_each_display_shows_its_saved_desktop_again(self):
        hs = self.spread(PLAN)
        self.m.switch_to(D2, 1)
        self.m.switch_to(D4, 1)
        saved = self.save(hs)
        self.m.switch_to(D2, 0)
        self.m.switch_to(D4, 0)
        self.all_to(hs)
        self.m.load_desktops()
        self.assertEqual((self.m.current_of(D2), self.m.current_of(D4), self.m.current_of(D1)), (1, 1, 0))
        self.assert_back(hs, saved)

    def test_load_twice_moves_nothing_the_second_time(self):
        hs = self.spread(PLAN, show_cmd=3)
        saved = self.save(hs)
        self.all_to(hs)
        self.m.load_desktops()
        self.win.calls.clear()
        self.m.load_desktops()
        moved = [c for c in self.win.calls if c[0] in ("placement", "pos", "show", "quiet hide") and c[1] in hs]
        self.assertEqual(moved, [], "nothing placed, moved, shown or hidden again")
        self.assert_back(hs, saved)

    def test_two_browsers_with_the_same_window_class_are_never_mixed(self):
        one, two = self.program("browser.exe"), self.program("browser2.exe")
        c = [self.open_on(D2, "Browser", one, 201, 0, cls="BrowserWindowClass"),
             self.open_on(D1, "Browser", one, 201, 1, cls="BrowserWindowClass")]
        e = [self.open_on(D4, "Other Browser", two, 301, 2, cls="BrowserWindowClass"),
             self.open_on(MAIN, "Other Browser", two, 301, 3, cls="BrowserWindowClass")]
        self.m.sync()
        saved = self.save(c + e)
        # each browser where the other one's windows were
        for h, dev in zip(c + e, (D4, MAIN, D2, D1)):
            self.m.move_window_to_desktop(h, dev, 0)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(c + e, saved)


class ReopenedWindows(Four):
    def test_a_new_run_s_windows_opened_on_the_main_display_go_back_with_load(self):
        hs = self.spread(PLAN)
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        self.m.snapshot()
        self.m.restore_all()  # (DisplayDesktop quits)
        for h in hs:
            self.win.close(h)
        self.m = self.new_run()
        new = []
        for i in range(len(hs)):  # (the browser opens them all on the main display, in the same order)
            new.append(self.open_on(MAIN, f"Page {i}", i=i))
            self.m.sync()
        self.assertTrue(all(self.at(h) == (MAIN, 0) for h in new))
        self.m.load_desktops()
        self.assert_back(new, dict(zip(new, places)))

    def test_windows_closed_and_opened_again_in_the_same_run_go_back_by_themselves(self):
        hs = self.spread(PLAN)
        self.win.advance(3000)
        self.m.sync()  # (their places recorded)
        places = {i: (self.at(h), self.win.windows[h].rect) for i, h in enumerate(hs)}
        for h in hs[2:5]:
            self.win.close(h)
        self.m.sync()
        new = []
        for i in (2, 3, 4):
            new.append(self.open_on(MAIN, f"Page {i}", i=i))
            self.win.advance(1000)
            self.m.sync()
        for i, h in zip((2, 3, 4), new):
            self.assertEqual(self.at(h), places[i][0], f"window {i}: back on its display and desktop")
            self.assertEqual(self.win.windows[h].rect[:2], places[i][1][:2])

    def test_more_windows_than_saved_the_rest_stay_where_they_opened(self):
        hs = self.spread(PLAN[:4])
        saved = self.save(hs)
        self.all_to(hs)
        extra = [self.open_on(MAIN, "Extra", i=5), self.open_on(MAIN, "Extra", i=6)]
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(hs, saved)
        for h in extra:
            self.assertEqual(self.at(h), (MAIN, 0), "no place left for it: where it opened")

    def test_fewer_windows_than_saved_take_the_first_places(self):
        hs = self.spread(PLAN[:5])
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        new = [self.open_on(MAIN, f"Page {i}", i=i) for i in range(2)]
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(new, dict(zip(new, places[:2])))
        self.popen.assert_not_called()  # (the program runs: never started again)


class FullScreen(Four):
    # A full-screen window (F11 browser, video, borderless game): no title bar, its frame the whole monitor. Moved to
    # another monitor it covers that monitor (as maximized windows cover its work area), whatever the sizes
    def fs(self, dev, title="Video", pid=401, short=0, **kw):
        l, t, r, b = BOUNDS[dev]
        return self.open(title, self.beta, pid, rect=(l, t, r, b - short), style=N.WS_POPUP, **kw)

    def assert_full(self, h, dev, short=0, what=""):
        l, t, r, b = BOUNDS[dev]
        self.assertEqual(self.frame(h), (l, t, r, b - short), f"{what}full screen on {dev}")
        self.assertEqual(self.monitor(h), dev)

    def test_moved_to_a_monitor_of_another_size_it_covers_that_monitor(self):
        h = self.fs(D1)
        self.m.sync()
        for dev in (D2, D4, MAIN, D1):
            self.m.move_window_to_desktop(h, dev, 0)
            self.m.sync()
            self.assertEqual(self.at(h), (dev, 0))
            self.assert_full(h, dev, what="Overview move: ")

    def test_a_browser_s_one_pixel_short_full_screen_counts(self):
        h = self.fs(D1, short=1)  # (a browser's full screen leaves the last row)
        self.m.sync()
        self.m.move_window_to_desktop(h, D2, 0)
        self.assert_full(h, D2, short=1)

    def test_onto_a_hidden_desktop_of_another_monitor(self):
        h = self.fs(D1)
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(h, D2, 1)
        self.assertFalse(self.visible(h))
        self.assertEqual(self.frame(h), BOUNDS[D2])
        self.m.switch_to(D2, 1)
        self.assertTrue(self.visible(h))
        self.assert_full(h, D2)

    def test_load_puts_full_screen_windows_back_on_their_monitors_full_screen(self):
        hs = [self.fs(D1, pid=401), self.fs(D2, pid=402), self.fs(D4, pid=403)]
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(hs[1], D2, 1)
        saved = {h: self.at(h) for h in hs}
        self.assertEqual(self.m.save_desktops(), 3)
        for h in hs:
            self.m.move_window_to_desktop(h, MAIN, 0)
        self.m.sync()
        self.m.load_desktops()
        for h, dev in zip(hs, (D1, D2, D4)):
            self.assertEqual(self.at(h), saved[h])
            self.assertEqual(self.frame(h), BOUNDS[dev], f"full screen on {dev} again")
        self.assertFalse(self.visible(hs[1]))
        self.m.switch_to(D2, 1)
        self.assert_full(hs[1], D2, what="its desktop shown: ")

    def test_a_full_screen_window_opened_on_the_main_display_goes_to_its_saved_monitor(self):
        # (saved as a normal window on D1; the app opens it full screen on the main display)
        h = self.open_on(D1, "Video", self.beta, 401)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 1)
        self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        h = self.fs(MAIN)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.at(h), (D1, 0))
        self.assert_full(h, D1, what="still full screen, on its saved monitor: ")

    def test_full_screen_on_its_saved_monitor_load_leaves_it_alone(self):
        h = self.fs(D4)
        self.m.sync()
        self.m.save_desktops()
        self.win.calls.clear()
        self.m.load_desktops()
        self.assertEqual([c for c in self.win.calls if c[1] == h], [], "not placed off its monitor")
        self.assert_full(h, D4)

    def test_its_monitor_unplugged_it_covers_the_main_display_and_back(self):
        h = self.fs(D1)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()  # (its place recorded)
        gone = next(s for s in self.win.screen_list if s.device == D1)
        self.win.screen_list.remove(gone)
        for _ in range(3):
            self.m.sync()
            self.assert_full(h, MAIN, what="unplugged: ")
            self.win.advance(DM.SETUP_SETTLE_MS)
        self.win.screen_list.append(gone)
        self.m.sync()
        self.assert_full(h, D1, what="its monitor back: ")


    def test_desktop_switches_keep_it_full_screen_where_it_is(self):
        hs = [self.fs(D1, pid=401), self.fs(D2, pid=402)]
        self.m.sync()
        for dev in (D1, D2):
            self.desktops(dev, 2)
        for _ in range(3):
            for dev in (D1, D2):
                self.m.switch_to(dev, 1)
                self.m.switch_to(dev, 0)
        for h, dev in zip(hs, (D1, D2)):
            self.assertTrue(self.visible(h))
            self.assert_full(h, dev)

    def test_a_window_with_a_title_bar_the_size_of_its_monitor_is_not_full_screen(self):
        h = self.open("Big", self.beta, 401, rect=BOUNDS[D1])  # (title bar: an ordinary window, never resized)
        self.m.sync()
        self.m.move_window_to_desktop(h, D2, 0)
        l, t, r, b = self.frame(h)
        self.assertEqual((r - l, b - t), (1920, 1080), "its size kept")


class IdenticalDisplays(Four):
    # Identical displays (one model; a remote session's are alike too): told apart by position ("Generic Display (3)");
    # with one gone the others' numbers shift
    def test_a_window_of_an_unplugged_display_waits_for_it_not_for_its_name(self):
        hs = [self.open_on(D1, "Page 1", i=0), self.open_on(D4, "Page 2", i=1)]
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        gone = next(s for s in self.win.screen_list if s.device == D1)
        self.win.screen_list.remove(gone)
        self.m.sync()
        self.assertEqual(self.m._monitor_ids[D4], NAMES[D1], "D4 has D1's name now")
        for _ in range(3):
            self.win.advance(DM.SETUP_SETTLE_MS)
            self.m.sync()
            self.assertEqual(self.monitor(hs[0]), MAIN, "on the main display meanwhile, never on D4 (its name)")
        self.win.screen_list.append(gone)
        self.m.sync()
        self.win.advance(DM.SETUP_SETTLE_MS)
        self.m.sync()
        self.assertEqual((self.at(hs[0]), self.monitor(hs[0])), ((D1, 0), D1), "back on D1")
        self.assertEqual((self.at(hs[1]), self.monitor(hs[1])), ((D4, 0), D4))


class UntitledAppWindows(Four):
    # A packaged WPF browser: its windows often have no title (its tab strip is drawn by itself), and each one's class has
    # a new GUID: HwndWrapper[WpfBrowser;;<GUID>]
    def wpf(self, dev, n, title="", version="0.184.3.0", show_cmd=3, **kw):
        h = self.open_on(dev, title, wpf_exe(version), 4100, n, cls=wpf_class(n), app=WPF_APP,
                         exstyle=N.WS_EX_APPWINDOW | 0x100, style=WS_OVERLAPPEDWINDOW, show_cmd=show_cmd, **kw)
        return h

    def test_an_untitled_app_window_is_managed(self):
        h = self.wpf(D2, 1)
        self.m.sync()
        self.assertEqual(self.at(h), (D2, 0), "on its display's desktop")
        self.desktops(D2, 2)
        self.m.switch_to(D2, 1)
        self.assertFalse(self.visible(h), "hidden with its desktop")
        self.m.switch_to(D2, 0)
        self.assertTrue(self.visible(h))

    def test_its_label_in_the_overview_is_its_program(self):
        h = self.wpf(D2, 1)
        names = {w.handle: w.title for mon in self.m.get_layout() for d in mon.desktops for w in d.windows}
        self.assertEqual(names[h], "WpfBrowser")

    def test_untitled_windows_that_aren_t_app_windows_stay_unmanaged(self):
        helper = self.open_on(D2, "", self.beta, 501)  # (no title, no WS_EX_APPWINDOW)
        frame = self.open_on(D2, "", r"C:\Windows\System32\ApplicationFrameHost.exe", 502, cls="ApplicationFrameWindow",
                             exstyle=N.WS_EX_APPWINDOW)  # (a Store app's frame before its title: its title is its app)
        self.m.sync()
        self.assertIsNone(self.at(helper))
        self.assertIsNone(self.at(frame))
        self.win.windows[frame].title = "Calculator"
        self.m.sync()
        self.assertEqual(self.at(frame), (D2, 0))

    def test_a_dialog_of_an_untitled_window_goes_with_it(self):
        h = self.wpf(D2, 1)
        dlg = self.open_on(D2, "Settings", wpf_exe(), 4100, 2, cls=wpf_class(99), anchor=h)
        self.m.sync()
        self.assertIsNone(self.at(dlg), "part of its window, not a window of its own")
        self.desktops(D2, 2)
        self.m.switch_to(D2, 1)
        self.assertFalse(self.visible(dlg), "hidden with it")
        self.m.switch_to(D2, 0)
        self.assertTrue(self.visible(dlg))

    def test_saved_and_loaded_across_displays(self):
        hs = []
        for i, (dev, desk) in enumerate(PLAN[:6]):
            hs.append(self.wpf(dev, i + 1, "Pine Docs - WPF Browser" if i % 2 else ""))
            self.m.sync()
        for h, (dev, desk) in zip(hs, PLAN):
            if desk:
                self.desktops(dev, desk + 1)
                self.m.move_window_to_desktop(h, dev, desk)
        saved = self.save(hs)
        self.all_to(hs)
        self.m.load_desktops()
        self.assert_back(hs, saved)
        self.show_each(hs, saved)

    def test_opened_again_with_new_classes_and_load_takes_them_back(self):
        hs = []
        for i, (dev, desk) in enumerate(PLAN[:4]):
            hs.append(self.wpf(dev, i + 1))
            self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(hs[1], D2, 1)
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        new = []
        for i in range(4):  # (it opens them all maximized on the main display, each with a new class)
            new.append(self.wpf(MAIN, 100 + i))
            self.m.sync()
        self.m.load_desktops()
        self.assert_back(new, dict(zip(new, places)))

    def test_after_an_update_to_a_new_folder_its_windows_still_go_back(self):
        hs = [self.wpf(D1, 1), self.wpf(D4, 2)]
        self.m.sync()
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        new = [self.wpf(MAIN, 10, version="0.185.1.0"), self.wpf(MAIN, 11, version="0.185.1.0")]
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(new, dict(zip(new, places)))

    def test_closed_and_opened_again_in_the_same_run_goes_back_by_itself(self):
        hs = [self.wpf(D1, 1), self.wpf(D2, 2), self.wpf(D4, 3)]
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        where = self.at(hs[1])
        self.win.close(hs[1])
        self.m.sync()
        new = self.wpf(MAIN, 50)
        self.win.advance(1000)
        self.m.sync()
        self.assertEqual(self.at(new), where, "the closed window's display and desktop")
        self.assertEqual(self.monitor(new), D2)

    def test_load_starts_it_by_its_app_id_when_it_doesn_t_run(self):
        hs = [self.wpf(D1, 1), self.wpf(D2, 2)]
        self.m.sync()
        self.save(hs)
        entries, _ = self.m._layout.saved()
        self.assertEqual({e.App for e in entries}, {WPF_APP}, "Save keeps a packaged app's id")
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(getattr(self.win, "started_apps", []), [WPF_APP])
        self.popen.assert_not_called()
        new = self.wpf(MAIN, 20)  # (its window opens on the main display)
        self.win.advance(500)
        self.m.sync()
        self.assertEqual(self.at(new), (D1, 0), "Load's started app: its window goes to the first place")
        self.assertEqual(self.monitor(new), D1)

    def test_a_save_without_its_app_id_starts_it_by_the_id_its_windows_had(self):
        hs = [self.wpf(D1, 1)]
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()  # (its window recorded, with its app id)
        self.save(hs)
        for e in self.m._layout.saved()[0]:
            e.App = ""  # (saved before Save kept the id of every packaged app)
        self.win.close(hs[0])
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(getattr(self.win, "started_apps", []), [WPF_APP])
        self.popen.assert_not_called()

    def test_allow_resize_stays_ticked_after_an_update(self):
        h = self.wpf(D1, 1, show_cmd=1)
        self.m.sync()
        self.save([h])
        self.assertEqual(self.m.set_resize(LY.resize_key(wpf_exe(), ""), True), 0)
        self.win.close(h)
        self.m.sync()
        h2 = self.wpf(MAIN, 2, version="0.185.1.0", show_cmd=1)
        self.m.sync()
        self.m.save_desktops()
        self.assertTrue(all(self.m._layout.resizes(e) for e in self.m._layout.saved()[0]))


class TooBigForItsDisplay(Four):
    # A window grown on a big display (4K) going back to a smaller one: at its saved top-left it would hang over onto
    # the display below so far that Windows counts it there (and so would DisplayDesktop's next sync)
    def test_it_is_moved_up_into_its_display_and_stays_there(self):
        h = self.open_on(D1, "Page", rect=rect_on(D1, 100, -WORK[D1][1], 1200, 400))  # (saved at D1's y 0, 400 px tall)
        self.m.sync()
        self.desktops(D1, 2)
        saved_top = self.win.windows[h].rect[1]
        self.assertEqual(self.m.save_desktops(), 1)
        self.m.move_window_to_desktop(h, MAIN, 0)
        self.win.windows[h].rect = (100, 100, 1800, 1400)  # (grown on the 4K: 1700 × 1300)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.monitor(h), D1, "on its saved display")
        self.assertEqual(self.at(h), (D1, 0))
        l, t, r, b = self.win.windows[h].rect
        self.assertEqual((r - l, b - t), (1700, 1300), "never resized")
        self.assertLess(t, saved_top, "moved up as far as needed")
        self.assertGreaterEqual(t, WORK[D1][1])
        for _ in range(3):
            self.win.advance(1000)
            self.m.sync()
        self.assertEqual(self.at(h), (D1, 0), "the next syncs leave it there")

    def test_on_a_hidden_desktop_too(self):
        h = self.open_on(D1, "Page", rect=rect_on(D1, 100, -WORK[D1][1], 1200, 400))
        self.m.sync()
        self.desktops(D1, 2)
        self.m.move_window_to_desktop(h, D1, 1)
        self.m.save_desktops()
        self.m.move_window_to_desktop(h, MAIN, 0)
        self.win.windows[h].rect = (100, 100, 1800, 1400)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.at(h), (D1, 1))
        self.assertFalse(self.visible(h))
        self.m.switch_to(D1, 1)
        self.assertTrue(self.visible(h))
        self.assertEqual(self.monitor(h), D1)
        self.assertEqual(self.at(h), (D1, 1))

    def test_a_window_that_fits_goes_exactly_to_its_saved_place(self):
        h = self.open_on(D1, "Page", rect=rect_on(D1, 100, -WORK[D1][1], 1200, 400))
        self.m.sync()
        rect = self.win.windows[h].rect
        self.m.save_desktops()
        self.m.move_window_to_desktop(h, MAIN, 0)
        self.m.load_desktops()
        self.assertEqual(self.win.windows[h].rect, rect)

class SavedWindowsKeepTheirPlaces(Four):
    # A window closed and opened again must not pop elsewhere on Load: the very windows Save saved, still open, each go
    # back to their own place; only the others (opened since) are matched by count
    def three(self):
        hs = [self.open_on(D1, "Page 1", i=0), self.open_on(D2, "Page 2", i=1), self.open_on(D4, "Page 3", i=2)]
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()  # (their places recorded)
        return hs

    def test_load_after_a_window_was_closed_and_opened_again_swaps_nothing(self):
        a, b, c = self.three()
        saved = self.save([a, b, c])
        rect_a = self.win.windows[a].rect
        self.win.close(a)
        self.m.sync()
        a2 = self.open_on(D1, "Page 1", rect=rect_a)  # (opened again where it was: the newest window now)
        self.win.advance(1000)
        self.m.sync()
        self.assertEqual(self.at(a2), (D1, 0))
        self.win.calls.clear()
        self.m.load_desktops()
        self.assert_back([a2, b, c], {a2: saved[a], b: saved[b], c: saved[c]})
        self.assertEqual([x for x in self.win.calls if x[0] in ("placement", "pos")], [], "nothing moved")

    def test_dragged_onto_each_other_s_places_each_goes_back_to_its_own(self):
        a, b, c = self.three()
        saved = self.save([a, b, c])
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(b, D2, 1)  # (b: its display, another desktop)
        self.m.move_window_to_desktop(a, D2, 0)  # (a: onto b's display)
        self.m.move_window_to_desktop(c, D1, 0)  # (c: onto a's display)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back([a, b, c], saved)


class MatchingKeys(unittest.TestCase):
    def test_class_key_drops_what_changes_from_run_to_run(self):
        for raw, want in (
                ("HwndWrapper[WpfBrowser;;0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0]", "HwndWrapper[WpfBrowser;;]"),
                ("HwndWrapper[App.exe;;0F1E2D3C-4B5A-4968-8776-A5B4C3D2E1F0]", "HwndWrapper[App.exe;;]"),
                ("Avalonia-0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0", "Avalonia-"),
                ("Afx:00007FF6A1B20000:8:0000000000010003:0000000000000000:0000000000000000", "Afx:"),
                ("ATL:00007FF6A1B2C2C0", "ATL:"),
                ("BrowserWindowClass", "BrowserWindowClass"),
                ("Browser_Widget_1", "Browser_Widget_1"),
                ("WindowsForms10.Window.8.app.0.1a2b3c4_r9_ad1", "WindowsForms10.Window.8.app.0.1a2b3c4_r9_ad1"),
                ("Not-a-guid-0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f", "Not-a-guid-0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f"),
                ("", "")):
            self.assertEqual(LY.class_key(raw), want, raw)

    def test_exe_key_drops_a_packaged_app_s_version(self):
        a = LY.exe_key(wpf_exe("0.184.3.0"))
        self.assertEqual(a, r"c:\program files\windowsapps\example.wpfbrowser_abcdefghjkmnp\browser\wpfbrowser.exe")
        self.assertEqual(LY.exe_key(wpf_exe("0.185.1.0")), a)
        self.assertEqual(LY.exe_key(a), a, "the same again")
        arm = wpf_exe("0.185.1.0").replace("_x64_", "_arm64_")
        self.assertEqual(LY.exe_key(arm), a)
        other = r"D:\WindowsApps\Example.Terminal_2.0.1.0_x64__qrstvwxyz2345\Terminal.exe"
        self.assertEqual(LY.exe_key(other), r"d:\windowsapps\example.terminal_qrstvwxyz2345\terminal.exe")
        for plain in (r"C:\Program Files\Example\Browser\browser.exe", r"C:\WindowsApps\odd\x.exe",
                      r"C:\Program Files\WindowsApps\a_b\x.exe", ""):
            self.assertEqual(LY.exe_key(plain), plain.lower())

    def test_programs_and_classes_still_tell_apps_apart(self):
        lay = LY.WindowLayout.__new__(LY.WindowLayout)
        self.assertNotEqual(lay._app_key(r"C:\A\browser.exe", "BrowserWindowClass", ""),
                            lay._app_key(r"C:\A\browser2.exe", "BrowserWindowClass", ""))
        self.assertNotEqual(lay._app_key(wpf_exe(), "HwndWrapper[WpfBrowser;;]", ""),
                            lay._app_key(wpf_exe().replace("WpfBrowser.exe", "WpfBrowser.Tray.exe"),
                                         "HwndWrapper[WpfBrowser;;]", ""))
        self.assertEqual(lay._app_key(wpf_exe(), wpf_class(1), ""), lay._app_key(wpf_exe("1.0.0.0"), wpf_class(2), ""))


if __name__ == "__main__":
    unittest.main()
