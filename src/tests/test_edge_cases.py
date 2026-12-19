# Edge cases on several displays: multiple instances of one application, applications with no title, full-screen
# applications, DisplayDesktop closed and opened again (quit, crash, start by hand, start at sign-in). The fake Windows
# has the four mixed displays of test_multi_monitor (two 3840×2160, two 1920×1080, all of one model). Every name, path
# and id here is made up.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import os
import unittest

from src import desktop_manager as DM
from src import layout as LY
from src import native as N
from src.desktop_manager import MAX_DESKTOPS_PER_MONITOR, STARTUP_GRACE_MS

from fakes import FakeScreen
from test_multi_monitor import BOUNDS, D1, D2, D3, D4, MAIN, WORK, WS_OVERLAPPEDWINDOW, Four, rect_on, wpf_class

UNTITLED = dict(exstyle=N.WS_EX_APPWINDOW, style=WS_OVERLAPPEDWINDOW)


class Edge(Four):
    def fs(self, dev, title="Video", exe=None, pid=401, **kw):
        return self.open(title, exe or self.beta, pid, rect=BOUNDS[dev], style=N.WS_POPUP, **kw)

    def is_full(self, h, dev):
        return self.frame(h) == BOUNDS[dev] and self.monitor(h) == dev

    def quit_dd(self, m=None):
        # every exit: the last record, every window shown, the record written
        m = m or self.m
        m.snapshot(defer=True)
        m.end()
        m.write_snapshot()

    def start_dd(self, at_signin=False):
        # a new DisplayDesktop process: windows first seen anew; at sign-in it puts the last session back
        LY._order.clear()
        m = self.manager(restore_apps=False)
        m.restore_at_start = at_signin
        m.sync()
        return m

    def state(self, hs, m=None):
        return [(self.at(h, m), self.win.windows[h].rect, self.win.windows[h].show_cmd, self.visible(h)) for h in hs]

    def settle(self, m, seconds=5):
        for _ in range(seconds):
            self.win.advance(1000)
            m.sync()


class ManyInstances(Edge):
    def test_ten_windows_of_one_app_over_four_displays_and_three_desktops_survive_a_full_shuffle(self):
        plan = [(d, k) for k in range(3) for d in (D1, D2, D3, D4)][:10]
        hs = self.spread(plan)
        saved = self.save(hs)
        for i, h in enumerate(hs):  # each onto the next one's place
            dev, desk = plan[(i + 1) % len(plan)]
            self.desktops(dev, desk + 1)
            self.m.move_window_to_desktop(h, dev, desk)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back(hs, saved)
        self.show_each(hs, saved)

    def test_one_program_in_two_folders_is_two_apps(self):
        other = os.path.join(self.dir, "Other", "alpha.exe")  # (same file name, another program)
        os.makedirs(os.path.dirname(other))
        open(other, "wb").close()
        a = self.open_on(D1, "A", self.alpha, 101, 0)
        b = self.open_on(D2, "B", other, 102, 1)
        self.m.sync()
        saved = self.save([a, b])
        self.m.move_window_to_desktop(a, D2, 0)
        self.m.move_window_to_desktop(b, D1, 0)
        self.m.sync()
        self.win.close(a)
        self.m.sync()
        a2 = self.open_on(D2, "A", self.alpha, 103, 2)  # (alpha opened again on b's display)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.at(a2), saved[a][0], "alpha's place, never the other alpha's")
        self.assertEqual(self.at(b), saved[b][0])

    def test_one_program_with_two_kinds_of_windows_counts_each_kind_apart(self):
        docs = [self.open_on(D1, "Doc 1", i=0, cls="DocWindow"), self.open_on(D2, "Doc 2", i=1, cls="DocWindow")]
        tool = self.open_on(D4, "Inspector", i=2, cls="InspectorWindow")
        self.m.sync()
        saved = self.save(docs + [tool])
        for h in docs + [tool]:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        tool2 = self.open_on(MAIN, "Inspector", i=3, cls="InspectorWindow")  # (opened first: still the inspector's place)
        self.m.sync()
        docs2 = [self.open_on(MAIN, "Doc 1", i=4, cls="DocWindow"), self.open_on(MAIN, "Doc 2", i=5, cls="DocWindow")]
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.at(tool2), saved[tool][0])
        self.assertEqual([self.at(h) for h in docs2], [saved[h][0] for h in docs])

    def test_more_instances_than_places_and_then_fewer(self):
        hs = self.spread([(D2, 0), (D1, 1), (D4, 0)])
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        many = []
        for i in range(6):
            many.append(self.open_on(MAIN, f"Page {i}", i=i))
            self.m.sync()
        self.m.load_desktops()
        self.assertEqual([self.at(h) for h in many[:3]], [p[0] for p in places], "the first three: the saved places")
        self.assertEqual([self.at(h) for h in many[3:]], [(MAIN, 0)] * 3, "the rest: where they opened")
        for h in many[:5]:
            self.win.close(h)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual(self.at(many[5]), places[0][0], "the only one left: the first place")

    def test_instances_closed_in_reverse_and_opened_again_take_their_numbers_lowest_first(self):
        hs = self.spread([(D1, 0), (D2, 1), (D4, 0)])
        self.win.advance(3000)
        self.m.sync()
        places = [(self.at(h), self.win.windows[h].rect) for h in hs]
        for h in reversed(hs):
            self.win.close(h)
            self.m.sync()
        new = []
        for i in range(3):
            new.append(self.open_on(MAIN, f"Page {i}", i=i + 5))
            self.win.advance(1000)
            self.m.sync()
        for i, h in enumerate(new):
            self.assertEqual(self.at(h), places[i][0], f"#{i + 1}: its display and desktop")
            self.assertEqual(self.win.windows[h].rect[:2], places[i][1][:2])

    def test_a_middle_instance_closed_and_two_opened_the_second_has_no_place(self):
        hs = self.spread([(D1, 0), (D2, 0), (D4, 0)])
        self.win.advance(3000)
        self.m.sync()
        where2 = self.at(hs[1])
        self.win.close(hs[1])
        self.m.sync()
        a = self.open_on(MAIN, "New 1", i=6)
        self.win.advance(1000)
        self.m.sync()
        b = self.open_on(MAIN, "New 2", i=7)
        self.win.advance(1000)
        self.m.sync()
        self.assertEqual(self.at(a), where2, "#2's place")
        self.assertEqual(self.at(b), (MAIN, 0), "#4: nothing was closed there: stays where it opened")

    def test_an_instance_hidden_by_its_app_keeps_its_number_and_is_never_shown_by_dd(self):
        hs = self.spread([(D1, 0), (D2, 0)])
        self.win.advance(3000)
        self.m.sync()
        self.win.windows[hs[0]].visible = False  # (close to tray)
        self.m.sync()
        self.assertIsNone(self.at(hs[0]), "dropped: its app hid it")
        new = self.open_on(MAIN, "New", i=5)
        self.win.advance(1000)
        self.m.sync()
        self.assertEqual(self.at(new), (MAIN, 0), "#1 is still the hidden one's: no closed window's place")
        self.desktops(D1, 2)
        self.m.switch_to(D1, 1)
        self.m.switch_to(D1, 0)
        self.assertFalse(self.visible(hs[0]), "never shown by DisplayDesktop")

    def test_store_app_instances_are_told_apart_by_title_and_counted_per_app(self):
        store = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
        c1 = self.open_on(D1, "Calculator", pid=31, i=0, **store)
        c2 = self.open_on(D2, "Calculator", pid=31, i=1, **store)
        p1 = self.open_on(D4, "Photos", pid=31, i=2, **store)
        self.m.sync()
        saved = self.save([c1, c2, p1])
        for h in (c1, c2, p1):
            self.m.move_window_to_desktop(h, MAIN, 0)
        self.m.sync()
        self.m.load_desktops()
        self.assert_back([c1, c2, p1], saved)

    def test_one_app_minimized_maximized_full_screen_and_normal_at_once(self):
        n = self.open_on(D1, "Normal", self.beta, 401, 0)
        mx = self.open_on(D2, "Max", self.beta, 401, 1, show_cmd=3)
        mn = self.open_on(D4, "Min", self.beta, 401, 2, show_cmd=2)
        f = self.fs(MAIN, pid=401)
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(mx, D2, 1)
        saved = self.save([n, mx, mn, f])
        for h in (n, mx, mn):
            self.m.move_window_to_desktop(h, MAIN, 0)
        self.m.move_window_to_desktop(f, D1, 0)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual([self.at(h) for h in (n, mx, mn, f)], [saved[h][0] for h in (n, mx, mn, f)])
        self.assertTrue(self.is_full(f, MAIN), "the full-screen one covers its monitor again")
        self.assertEqual(self.win.windows[mn].show_cmd, 2)
        self.m.switch_to(D2, 1)
        self.assertEqual((self.win.windows[mx].show_cmd, self.monitor(mx)), (3, D2))

    def test_desktops_past_the_cap_are_never_made(self):
        h = self.open_on(D1, "Page")
        self.m.sync()
        self.desktops(D1, 2)
        self.m.move_window_to_desktop(h, D1, 1)
        self.save([h])
        e = self.m._layout.saved()[0][0]
        e.Desktop = 50  # (a damaged or edited save)
        self.m.move_window_to_desktop(h, MAIN, 0)
        self.m.load_desktops()
        self.assertEqual(len(self.m.desktops_of(D1)), MAX_DESKTOPS_PER_MONITOR)
        self.assertEqual(self.at(h), (D1, MAX_DESKTOPS_PER_MONITOR - 1))


class UntitledWindows(Edge):
    def test_a_title_that_comes_and_goes_keeps_it_the_same_managed_window(self):
        h = self.open_on(D2, "", i=0, **UNTITLED)
        self.m.sync()
        self.assertEqual(self.at(h), (D2, 0))
        for title in ("Pine Docs - WPF Browser", "", "Another page"):
            self.win.windows[h].title = title
            self.win.advance(1000)
            self.m.sync()
            self.assertEqual(self.at(h), (D2, 0), f"title {title!r}: still managed, where it was")
        self.desktops(D2, 2)
        self.m.switch_to(D2, 1)
        self.assertFalse(self.visible(h))
        self.m.switch_to(D2, 0)
        self.assertTrue(self.visible(h))

    def test_untitled_tool_windows_and_untitled_popups_are_not_managed(self):
        tool = self.open_on(D2, "", i=0, exstyle=N.WS_EX_TOOLWINDOW)
        popup = self.open_on(D2, "", i=1, style=N.WS_POPUP)
        both = self.open_on(D2, "", i=2, exstyle=N.WS_EX_TOOLWINDOW | N.WS_EX_APPWINDOW)  # (asks for a taskbar button)
        self.m.sync()
        self.assertEqual((self.at(tool), self.at(popup)), (None, None))
        self.assertEqual(self.at(both), (D2, 0))

    def test_an_untitled_window_owned_by_a_titled_one_floats_with_it(self):
        main = self.open_on(D1, "Editor", i=0)
        child = self.open_on(D1, "", i=1, anchor=main, **UNTITLED)
        self.m.sync()
        self.assertIsNone(self.at(child))
        self.desktops(D1, 2)
        self.m.switch_to(D1, 1)
        self.assertFalse(self.visible(child), "hidden with its window")

    def test_untitled_windows_hidden_on_other_desktops_come_back_at_exit(self):
        hs = [self.open_on(D1, "", i=0, **UNTITLED), self.open_on(D2, "", i=1, **UNTITLED)]
        self.m.sync()
        for h, dev in zip(hs, (D1, D2)):
            self.desktops(dev, 2)
            self.m.move_window_to_desktop(h, dev, 1)
        self.assertFalse(any(self.visible(h) for h in hs))
        self.quit_dd()
        self.assertTrue(all(self.visible(h) for h in hs))
        self.assertEqual([self.monitor(h) for h in hs], [D1, D2], "on their own displays")

    def test_untitled_windows_hidden_when_dd_crashed_are_shown_by_the_next_start(self):
        hs = [self.open_on(D1, "", i=0, **UNTITLED), self.open_on(D4, "", i=1, **UNTITLED)]
        self.m.sync()
        for h, dev in zip(hs, (D1, D4)):
            self.desktops(dev, 2)
            self.m.move_window_to_desktop(h, dev, 1)
        self.assertFalse(any(self.visible(h) for h in hs))
        m2 = self.start_dd()  # (no exit: the crash journal tells what was hidden)
        self.assertTrue(all(self.visible(h) for h in hs), "never lost")
        self.assertEqual([self.at(h, m2) for h in hs], [(D1, 0), (D4, 0)])

    def test_edit_names_an_untitled_window_by_its_program(self):
        from src import layout_editor as ED
        h = self.open_on(D2, "", self.program("WpfBrowser.exe"), 4100, 0, **UNTITLED)
        self.m.sync()
        self.save([h])
        md = ED.SavedDesktops(self.m, self.m.saved_layout())
        self.assertEqual([md.label(k) for k in md.entries], ["WpfBrowser"])

    def test_untitled_wpf_windows_of_several_processes_count_as_one_app(self):
        hs = [self.open_on(dev, "", self.alpha, 600 + i, i, cls=wpf_class(i + 1), **UNTITLED)
              for i, dev in enumerate((D1, D2, D4))]
        self.m.sync()
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        for h in hs:
            self.win.close(h)
        self.m.sync()
        self.m = self.new_run()
        new = []
        for i in range(3):
            new.append(self.open_on(MAIN, "", self.alpha, 700 + i, i, cls=wpf_class(50 + i), **UNTITLED))
            self.m.sync()
        self.m.load_desktops()
        self.assertEqual([self.at(h) for h in new], [p[0] for p in places])


class FullScreenWindows(Edge):
    def test_a_desktop_moved_to_another_monitor_takes_its_full_screen_window_along_covering_it(self):
        f = self.fs(D1)
        n = self.open_on(D1, "Notes", i=1)
        self.m.sync()
        self.m.move_desktop_to_monitor(D1, 0, D2)
        self.m.sync()
        self.assertEqual(self.at(f)[0], D2)
        self.assertTrue(self.is_full(f, D2), "covers the bigger monitor")
        l, t, r, b = self.win.windows[n].rect
        self.assertEqual((r - l, b - t), (900, 600), "the other window keeps its size")

    def test_swapping_desktops_leaves_a_full_screen_window_full_screen(self):
        f = self.fs(D2)
        self.m.sync()
        self.desktops(D2, 3)
        self.m.swap_desktops(D2, 0, 2)
        self.m.switch_to(D2, self.at(f)[1])
        self.assertTrue(self.visible(f) and self.is_full(f, D2))

    def test_a_hung_full_screen_window_is_moved_without_waiting(self):
        f = self.fs(D1, hung=True)
        self.m.sync()
        self.win.calls.clear()
        self.m.move_window_to_desktop(f, D2, 0)
        pos = [c for c in self.win.calls if c[0] == "pos" and c[1] == f]
        self.assertTrue(pos and pos[-1][6] & N.SWP_ASYNCWINDOWPOS, "asynchronously")
        self.assertTrue(self.is_full(f, D2))

    def test_a_window_spanning_two_monitors_is_not_full_screen(self):
        l, t = BOUNDS[D1][0], BOUNDS[D1][1]
        h = self.open("Span", self.beta, 401, rect=(l, t, BOUNDS[D4][2], BOUNDS[D4][3]), style=N.WS_POPUP)
        self.m.sync()
        self.m.move_window_to_desktop(h, MAIN, 0)
        rl, rt, rr, rb = self.win.windows[h].rect
        self.assertEqual((rr - rl, rb - rt), (1920, 2160), "an ordinary window: its size kept")

    def test_a_dpi_unaware_full_screen_window_covers_the_target_in_its_own_coordinates(self):
        f = self.fs(D1, dpi_scale=0.5)
        self.m.sync()
        self.m.move_window_to_desktop(f, D2, 0)
        self.assertEqual(self.win.windows[f].rect, BOUNDS[D2], "physical: the whole monitor")

    def test_a_full_screen_game_holding_its_display_mode_moves_and_switches_quietly(self):
        f = self.fs(D1, holds_mode=True)
        self.m.sync()
        self.desktops(D1, 2)
        self.m.switch_to(D1, 1)
        self.m.switch_to(D1, 0)
        self.assertEqual(self.win.windows[f].mode_changes, 0, "hidden and shown quietly")
        self.m.move_window_to_desktop(f, D4, 0)
        self.assertTrue(self.is_full(f, D4))

    def test_full_screen_on_a_hidden_desktop_comes_back_full_screen_at_exit(self):
        f = self.fs(D4)
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(f, D2, 1)
        self.assertFalse(self.visible(f))
        self.quit_dd()
        self.assertTrue(self.visible(f) and self.is_full(f, D2))

    def test_its_saved_display_missing_at_load_it_waits_then_goes_back_full_screen(self):
        f = self.fs(D4)
        self.m.sync()
        self.save([f])
        self.m.move_window_to_desktop(f, MAIN, 0)
        self.m.load_desktops()
        self.assertTrue(self.is_full(f, D4))
        gone = next(s for s in self.win.screen_list if s.device == D4)
        self.win.screen_list.remove(gone)
        self.m.sync()
        self.assertTrue(self.is_full(f, MAIN), "unplugged: onto the main display")
        self.settle(self.m)
        self.assertTrue(self.is_full(f, MAIN))
        self.win.screen_list.append(gone)
        self.m.sync()
        self.settle(self.m, 3)
        self.assertTrue(self.is_full(f, D4), "back on its monitor, full screen")

    def test_a_docked_bar_on_the_main_display_changes_nothing_for_full_screen_and_windows(self):
        # (placements count from the main display's work area: a bar docked at its top moves that origin)
        main = next(s for s in self.win.screen_list if s.device == MAIN)
        main.work = (0, 72, 3840, 2160)
        f = self.fs(D1)
        w = self.open_on(D2, "Page", i=0)
        self.m.sync()
        saved = self.save([f, w])
        self.m.move_window_to_desktop(f, MAIN, 0)
        self.m.move_window_to_desktop(w, MAIN, 0)
        self.m.load_desktops()
        self.assertTrue(self.is_full(f, D1))
        self.assertEqual(self.win.windows[w].rect, saved[w][1], "exactly its saved place")


class ClosingAndReopeningDD(Edge):
    def mixed(self):
        # every kind at once: copies of one app on every display and desktop, untitled, full screen, maximized, minimized
        hs = self.spread([(D1, 0), (D2, 1), (D3, 0), (D4, 2)])
        hs.append(self.open_on(D2, "", i=5, **UNTITLED))
        hs.append(self.fs(D4, pid=402))
        hs.append(self.open_on(D1, "Max", self.beta, 403, 6, show_cmd=3))
        hs.append(self.open_on(MAIN, "Min", self.beta, 404, 7, show_cmd=2))
        self.m.sync()
        self.desktops(D1, 2)
        self.m.move_window_to_desktop(hs[-2], D1, 1)
        self.m.switch_to(D4, 2)  # (D4 shows its desktop 3)
        self.settle(self.m, 3)
        return hs

    def test_quit_and_start_by_hand_three_times_nothing_moves(self):
        hs = self.mixed()
        before = [(self.win.windows[h].rect, self.win.windows[h].show_cmd) for h in hs]
        for _ in range(3):
            self.quit_dd()
            self.assertTrue(all(self.visible(h) for h in hs), "exit shows every window")
            shown = [(self.win.windows[h].rect, self.win.windows[h].show_cmd) for h in hs]
            self.m = self.start_dd()
            self.settle(self.m, 10)  # (well past the displays' settle time)
            self.assertEqual([(self.win.windows[h].rect, self.win.windows[h].show_cmd) for h in hs], shown,
                             "a start by hand moves nothing")
            self.assertTrue(all(self.visible(h) for h in hs))
        self.assertEqual([r for r, _ in shown], [r for r, _ in before])

    def test_quit_and_start_at_sign_in_puts_every_kind_back_on_its_display_and_desktop(self):
        hs = self.mixed()
        before = self.state(hs)
        self.quit_dd()
        self.m = self.start_dd(at_signin=True)
        self.settle(self.m, 3)
        self.assertEqual(self.state(hs), before)
        self.assertTrue(self.is_full(hs[5], D4))

    def test_restarted_at_sign_in_twice_nothing_drifts(self):
        hs = self.mixed()
        before = self.state(hs)
        for _ in range(2):
            self.quit_dd()
            self.m = self.start_dd(at_signin=True)
            self.settle(self.m, 3)
        self.assertEqual(self.state(hs), before)

    def test_a_crash_shows_every_hidden_window_and_a_start_by_hand_leaves_them_shown(self):
        hs = self.mixed()
        hidden = [h for h in hs if not self.visible(h)]
        self.assertTrue(hidden)
        self.m = self.start_dd()  # (no exit)
        self.settle(self.m, 5)
        self.assertTrue(all(self.visible(h) for h in hs))
        self.assertTrue(self.is_full(hs[5], D4), "the full-screen one still covers its monitor")

    def test_a_crash_then_a_sign_in_start_puts_them_back_on_their_desktops(self):
        hs = self.mixed()
        self.win.advance(3000)
        self.m.sync()  # (recorded)
        before = self.state(hs)
        self.m = self.start_dd(at_signin=True)  # (no exit: the records of the crashed run)
        self.settle(self.m, 3)
        self.assertEqual(self.state(hs), before)

    def test_closed_while_dd_was_off_and_opened_again_after_load_takes_them_back(self):
        hs = self.spread([(D1, 0), (D2, 1), (D4, 0)])
        saved = self.save(hs)
        places = [saved[h] for h in hs]
        self.quit_dd()
        for h in hs:
            self.win.close(h)
        self.m = self.start_dd()
        new = []
        for i in range(3):
            new.append(self.open_on(MAIN, f"Page {i}", i=i))
            self.m.sync()
        self.settle(self.m, 3)
        self.assertTrue(all(self.at(h) == (MAIN, 0) for h in new), "nothing restores by itself on a start by hand")
        self.m.load_desktops()
        self.assert_back(new, dict(zip(new, places)))

    def test_load_right_after_a_restart_by_hand_keeps_windows_already_in_place(self):
        hs = self.spread([(D1, 0), (D2, 0), (D4, 0)])
        saved = self.save(hs)
        self.quit_dd()
        self.m = self.start_dd()
        self.win.calls.clear()
        self.m.load_desktops()
        self.assertEqual([c for c in self.win.calls if c[0] in ("placement", "pos")], [], "nothing to move")
        self.assert_back(hs, saved)

    def test_started_at_sign_in_with_a_display_missing_its_windows_go_back_when_it_returns(self):
        hs = self.spread([(D1, 0), (D4, 1), (D2, 0)])
        before = self.state(hs)
        self.quit_dd()
        gone = next(s for s in self.win.screen_list if s.device == D4)
        self.win.screen_list.remove(gone)
        self.m = self.start_dd(at_signin=True)
        self.settle(self.m, 3)
        self.assertTrue(self.visible(hs[1]), "its display is missing: in view somewhere, never hidden away")
        self.win.foreground = hs[0]  # (the window in use stays in view: another one)
        self.win.screen_list.append(gone)
        self.m.sync()
        self.settle(self.m, 4)
        self.assertEqual(self.state(hs), before, "every window on its display and desktop again")

    def test_the_window_in_use_when_its_display_returns_stays_in_view_on_it(self):
        hs = self.spread([(D1, 0), (D4, 1)])
        self.quit_dd()
        gone = next(s for s in self.win.screen_list if s.device == D4)
        self.win.screen_list.remove(gone)
        self.m = self.start_dd(at_signin=True)
        self.settle(self.m, 3)
        self.win.foreground = hs[1]
        self.win.screen_list.append(gone)
        self.m.sync()
        self.settle(self.m, 4)
        self.assertEqual(self.at(hs[1]), (D4, self.m.current_of(D4)), "on its display, on the desktop shown")
        self.assertTrue(self.visible(hs[1]) and self.monitor(hs[1]) == D4)

    def test_quit_while_a_window_is_hung_on_a_hidden_desktop_keeps_it_on_record(self):
        h = self.open_on(D2, "Busy", i=0)
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(h, D2, 1)
        self.win.windows[h].hung = True
        self.win.windows[h].visible = False  # (its show will come later: the app doesn't answer)
        self.quit_dd()
        m2 = self.start_dd()
        self.win.windows[h].hung = False
        self.settle(m2, 2)
        self.assertTrue(self.visible(h), "shown once it answers (the journal kept it)")



class ReviewPass1(Edge):
    def test_after_add_profile_load_keeps_the_saved_windows_on_their_own_places(self):
        a, b = self.open_on(D1, "A", i=0), self.open_on(D2, "B", i=1)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.assertEqual(self.m.create_profile("Work"), 2)
        rect_a = self.win.windows[a].rect
        self.win.close(a)
        self.m.sync()
        a2 = self.open_on(D1, "A", rect=rect_a)  # (opened again: the newest window)
        self.win.advance(1000)
        self.m.sync()
        self.m.load_desktops()
        self.assertEqual((self.at(a2), self.at(b)), ((D1, 0), (D2, 0)), "no swap")

    def test_a_window_waiting_for_its_display_writes_no_journal_while_idle(self):
        h = self.open_on(D1, "Page", i=0)
        self.m.sync()
        self.desktops(D1, 2)
        self.desktops(D4, 2)
        self.m.move_window_to_desktop(h, D1, 1)
        self.win.advance(3000)
        self.m.sync()
        gone = next(s for s in self.win.screen_list if s.device == D1)
        self.win.screen_list.remove(gone)
        self.m.sync()
        self.assertIn(h, self.m._displaced)
        self.settle(self.m, 3)
        writes = []
        real = self.m._write_records
        self.m._write_records = lambda *a, **k: writes.append(1) or real(*a, **k)
        self.settle(self.m, 5)
        self.assertEqual(writes, [], "nothing to write while it waits")

    def test_a_load_right_after_a_reopen_is_not_undone(self):
        h = self.open_on(D1, "Page", i=0)
        self.m.sync()
        saved = self.save([h])
        self.win.windows[h].rect = rect_on(D1, 500, 300)  # (moved since Save, recorded)
        self.win.advance(3000)
        self.m.sync()
        self.win.close(h)
        self.m.sync()
        h2 = self.open_on(MAIN, "Page", i=3)
        self.win.advance(1000)
        self.m.sync()
        self.assertEqual(self.win.windows[h2].rect[:2], rect_on(D1, 500, 300)[:2], "reopened where it was closed")
        self.m.load_desktops()  # (within Layout Restore Delay of that)
        for _ in range(4):
            self.win.advance(250)
            self.m.sync()
        self.assertEqual(self.win.windows[h2].rect[:2], saved[h][1][:2], "Load's place, not undone")

    def test_load_never_runs_a_recorded_command_line_of_another_program(self):
        from unittest import mock
        h = self.open("Alpha", self.alpha, 101)
        self.win.command_lines[101] = r"C:\Windows\System32\cmd.exe /c del everything"  # (places.json edited)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.save([h])
        self.win.close(h)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [[self.alpha]], "the program alone")

    def test_a_recorded_command_line_of_the_program_itself_is_used(self):
        from unittest import mock
        h = self.open("Alpha", self.alpha, 101, cmd=f'"{self.alpha}" --profile work')
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.save([h])
        self.win.close(h)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [f'"{self.alpha}" --profile work'])


class DistinctDisplays(Edge):
    # displays with names of their own: a laptop's own display A and externals B and C
    def setUp(self):
        super().setUp()
        self.win.screen_list = [FakeScreen(r"\\.\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), True),
                                FakeScreen(r"\\.\DISPLAY2", (1920, 0, 3840, 1080), (1920, 0, 3840, 1040)),
                                FakeScreen(r"\\.\DISPLAY3", (3840, 0, 5760, 1080), (3840, 0, 5760, 1040))]
        self.win.monitor_ids = {r"\\.\DISPLAY1": "LAPTOP", r"\\.\DISPLAY2": "DESK-B", r"\\.\DISPLAY3": "DESK-C"}
        self.win.monitor_names = {}
        self.win.cursor_device = r"\\.\DISPLAY1"
        self.m = self.new_run()

    def test_back_on_its_display_when_that_one_returns_alone(self):
        b = self.win.add("On B", 1, pid=101)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        gone = self.win.screen_list[1:]
        self.win.screen_list = self.win.screen_list[:1]  # (undocked)
        self.m.sync()
        self.settle(self.m, 3)
        self.assertEqual(self.monitor(b), r"\\.\DISPLAY1")
        self.win.screen_list.append(gone[0])  # (docked where only B is)
        self.m.sync()
        self.settle(self.m, 3)
        self.assertEqual(self.monitor(b), r"\\.\DISPLAY2", "back on B (C isn't needed)")


class ReviewPass2(Edge):
    CALC = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"

    def test_load_clicked_twice_starts_a_packaged_app_once(self):
        from unittest import mock
        store = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
        c = self.open_on(D2, "Calculator", pid=31, i=0, app=self.CALC, **store)
        self.m.sync()
        self.save([c])
        self.win.close(c)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()
            self.win.advance(1000)  # (no window of it yet: explorer starts it a moment later)
            self.m.load_desktops()
        self.assertEqual(getattr(self.win, "started_apps", []), [self.CALC])

    def test_load_s_own_placements_of_open_windows_are_never_watched(self):
        from unittest import mock
        a = self.open("Alpha", self.alpha, 101, rect=rect_on(D1))
        b = self.open("Beta", self.beta, 102, rect=rect_on(D2))
        self.m.sync()
        self.save([a, b])
        self.win.close(b)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()  # (starts beta: Load's grace begins)
        self.m.move_window_to_desktop(a, MAIN, 0)
        self.win.advance(1000)
        self.m.load_desktops()  # (within that grace)
        self.assertNotIn(a, self.m._settling, "the same as any Load: an open window placed, not watched")


class OwnCommand(unittest.TestCase):
    def test_a_command_line_runs_only_its_own_program(self):
        exe = r"C:\Tools\alpha.exe"
        for cmd, want in ((f'"{exe}" --x', f'"{exe}" --x'),
                          (r"C:\Tools\alpha.exe --x", r"C:\Tools\alpha.exe --x"),
                          ("C:/Tools/alpha.exe --x", "C:/Tools/alpha.exe --x"),
                          ("alpha --x", f'"{exe}" --x'),
                          ("alpha.exe", f'"{exe}"'),
                          (r"C:\Windows\System32\cmd.exe /c del", [exe]),
                          (r"C:\Evil\alpha.exe --x", [exe]),
                          ("cmd /c alpha.exe", [exe]),
                          (r"..\Tools\alpha.exe", [exe]),
                          ("", [exe])):
            self.assertEqual(DM.own_command(cmd, exe), want, cmd)

    def test_a_script_started_by_its_interpreter_keeps_its_script(self):
        py = r"C:\Python\python.exe"
        self.assertEqual(DM.own_command(r"python C:\tools\app.py --fast", py), f'"{py}" C:\\tools\\app.py --fast')
        self.assertEqual(DM.own_command(r'"python.exe" C:\tools\app.py', py), f'"{py}" C:\\tools\\app.py')


class DisplaysBackKeepWaitingWindows(unittest.TestCase):
    # (code review: Load on a display change cleared the windows waiting for their display)
    def test_a_window_not_in_the_save_goes_back_to_its_display_when_it_returns(self):
        import shutil
        import tempfile
        from unittest import mock
        from fakes import FakeSnapshots, FakeWin
        from src import datafolder
        d = tempfile.mkdtemp(prefix="dd-edge-")
        self.addCleanup(shutil.rmtree, d, True)
        for name, value in (("left_working", True), ("kept_new", False),
                            ("KEY", r"Software\DisplayDesktop (unit test)")):
            p = mock.patch.object(datafolder, name, value)
            p.start()
            self.addCleanup(p.stop)
        mock.patch("subprocess.Popen").start()
        self.addCleanup(mock.patch.stopall)
        win = FakeWin()
        b_screen = win.screen_list.pop(1)
        m = DM.DesktopManager(win=win, snapshots=FakeSnapshots(), directory=d)
        m.restore_apps, m.restore_at_start, m.restore_on_return = False, False, True
        x = win.add("X", 0, exe=r"C:\Apps\x.exe", pid=11)
        m.sync()
        self.assertEqual(m.save_desktops(), 1)  # (a save for display A alone)
        win.screen_list.append(b_screen)
        m.sync()
        win.advance(DM.SETUP_SETTLE_MS)
        m.sync()
        self.assertEqual(m.save_desktops(), 1)  # (a save for A + B: X only)
        y = win.add("Y", 1, exe=r"C:\Apps\y.exe", pid=12)  # (opened since, on B)
        m.sync()
        win.advance(3000)
        m.sync()
        win.foreground = x
        win.screen_list.pop(1)  # B unplugged: Y onto A, waiting for B
        m.sync()
        win.advance(DM.SETUP_SETTLE_MS)
        m.sync()  # (A's save loaded)
        win.screen_list.append(b_screen)
        m.sync()
        win.advance(DM.SETUP_SETTLE_MS)
        m.sync()  # (A + B's save loaded)
        win.advance(1000)
        m.sync()
        self.assertEqual(win.monitor_device_of_window(y), b_screen.device, "Y back on B")


class ReviewPass3(Edge):
    def test_a_window_of_an_app_load_started_goes_to_its_saved_place_not_its_closed_one_s(self):
        from unittest import mock
        a = self.open("Alpha", self.alpha, 101, rect=rect_on(D1))
        self.m.sync()
        self.desktops(D1, 2)
        self.m.move_window_to_desktop(a, D1, 1)
        self.save([a])
        self.m.move_window_to_desktop(a, D1, 0)  # (then on desktop 1, recorded there, and closed)
        self.win.advance(3000)
        self.m.sync()
        self.win.close(a)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()
        self.assertEqual(len(self.popen.call_args_list), 1, "Load started alpha")
        a2 = self.open("Alpha", self.alpha, 102, rect=rect_on(MAIN))
        self.win.advance(500)
        self.m.sync()
        self.assertEqual(self.at(a2), (D1, 1), "the saved place (never the closed window's: Load's)")

    def test_the_window_in_use_stays_in_view_when_a_display_return_loads_the_save(self):
        w = self.open_on(D2, "Page", i=0)
        self.m.sync()
        self.desktops(D2, 2)
        self.m.move_window_to_desktop(w, D2, 1)  # (saved on D2's desktop 2 while desktop 1 is shown)
        self.save([w])
        self.m.move_window_to_desktop(w, D2, 0)
        self.m.restore_on_return = True
        self.win.foreground = w  # (the user works in it)
        gone = next(s for s in self.win.screen_list if s.device == D2)
        self.win.screen_list.remove(gone)
        self.m.sync()
        self.settle(self.m, 3)
        self.win.screen_list.append(gone)
        self.m.sync()
        self.settle(self.m, 3)
        self.assertTrue(self.visible(w), "never hidden away under the user")
        self.assertEqual(self.at(w), (D2, self.m.current_of(D2)))
        self.assertEqual(self.monitor(w), D2)

    def test_load_starts_an_app_that_runs_on_dds_own_interpreter(self):
        from unittest import mock
        own = self.open("DisplayDesktop", self.alpha, os.getpid(), visible=False)  # (DD's own hidden window: its interpreter)
        a = self.open("Tk App", self.alpha, 101, rect=rect_on(D1))
        self.m.sync()
        self.save([a])
        self.win.close(a)
        self.m.sync()
        with mock.patch.object(DM.paths, "is_test_mode", return_value=False):
            self.m.load_desktops()
        self.assertEqual([c.args[0] for c in self.popen.call_args_list], [[self.alpha]],
                         "DisplayDesktop's own process doesn't count as the app running")
        self.assertTrue(self.win.is_window(own))



if __name__ == "__main__":
    unittest.main()
