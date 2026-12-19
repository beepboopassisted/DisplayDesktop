# Full-screen apps that minimize themselves on losing the focus (games, SDL apps in exclusive full screen) moved between
# desktops: the Overview taking the focus, a switch focusing another window (some minimize even while hidden, showing
# themselves minimized). They stay on their desktop and come back full screen and in front there; one the user
# minimized stays minimized.
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from src import native as N
from src.overview import Overview

from test_desktop_manager import Base, D1

FULL = (0, 0, 1920, 1080)  # FakeWin's first monitor


class Games(Base):
    def setup_game(self, blur=1, **kw):
        # a full-screen game in front on desktop 1, an editor alone on desktop 2, DisplayDesktop's Overview window
        self.game = self.win.add("Game", rect=FULL, style=N.WS_POPUP, blur_minimizes=blur, **kw)
        self.editor = self.win.add("Editor")
        self.overview = self.win.add("Overview", pid=os.getpid())  # (ours: never managed)
        m = self.manager()
        m.sync()
        st = m._monitors[D1]
        st.desktops.append({})
        st.last_active.append(0)
        m.move_window_to_desktop(self.editor, D1, 1)
        self.win.set_foreground(self.game)
        return m

    def game_state(self):
        g = self.win.windows[self.game]
        return g.visible, g.show_cmd

    def where(self, m, h):
        return next((i for i, s in enumerate(m.desktops_of(D1)) if h in s), None)

    def open_overview(self, m):
        m.focus_leaving()
        self.win.set_foreground(self.overview)  # (it takes the focus: the game minimizes itself)

    def test_a_game_minimizing_itself_while_hidden_stays_on_its_desktop(self):
        m = self.setup_game(blur=2)
        m.switch_to(D1, 1)  # (the editor gets the focus: the hidden game shows itself minimized)
        self.assertEqual(self.game_state(), (True, 2))
        m.sync()
        self.assertEqual(self.where(m, self.game), 0, "kept on desktop 1, never adopted on desktop 2")
        self.assertFalse(self.visible(self.game), "hidden again")
        m.switch_to(D1, 0)
        self.assertEqual(self.game_state(), (True, 1), "shown full screen again, not minimized")
        self.assertEqual(self.win.foreground, self.game)

    def test_a_game_leaving_exclusive_full_screen_while_hidden_stays_on_its_desktop(self):
        m = self.setup_game(blur=3)
        m.switch_to(D1, 1)  # (the editor gets the focus: the hidden game shows itself as a window)
        self.assertTrue(self.visible(self.game))
        m.sync()
        self.assertEqual(self.where(m, self.game), 0, "kept on desktop 1, never adopted on desktop 2")
        self.assertFalse(self.visible(self.game), "hidden again")
        m.switch_to(D1, 0)
        self.assertTrue(self.visible(self.game))
        self.assertEqual(self.win.foreground, self.game, "in front: its app goes full screen again")

    def test_a_game_moved_from_the_overview_is_full_screen_and_in_front_on_its_new_desktop(self):
        m = self.setup_game(blur=1)
        self.open_overview(m)
        self.assertEqual(self.game_state(), (True, 2))
        m.move_window_to_desktop(self.game, D1, 1)
        self.assertFalse(self.visible(self.game))
        m.focus_back(True)  # (Esc)
        m.switch_to(D1, 1)
        self.assertEqual(self.where(m, self.game), 1)
        self.assertEqual(self.game_state(), (True, 1), "restored: full screen there")
        self.assertEqual(self.win.foreground, self.game, "the window moved there is in front, not the editor")

    def test_a_game_moved_while_in_front_gets_the_focus_on_its_new_desktop(self):
        m = self.setup_game(blur=1)
        m.move_window_to_desktop(self.game, D1, 1)
        m.switch_to(D1, 1)
        self.assertEqual(self.game_state(), (True, 1), "never minimized by the editor taking the focus")
        self.assertEqual(self.win.foreground, self.game)

    def test_esc_on_the_overview_gives_the_game_back(self):
        m = self.setup_game(blur=1)
        self.open_overview(m)
        m.focus_back(True)
        self.assertEqual(self.game_state(), (True, 1))
        self.assertEqual(self.win.foreground, self.game)

    def test_a_click_elsewhere_closing_the_overview_leaves_the_game_minimized(self):
        m = self.setup_game(blur=1)
        other = self.win.add("Notes")
        m.sync()
        self.open_overview(m)
        self.win.set_foreground(other)
        m.focus_back(False)
        self.assertEqual(self.game_state(), (True, 2), "the user went to another window")
        self.assertEqual(self.win.foreground, other)

    def test_a_game_left_by_a_switch_from_the_overview_comes_back_in_front(self):
        m = self.setup_game(blur=1)
        self.open_overview(m)
        m.switch_to(D1, 1)  # (a click on desktop 2's card)
        m.focus_back(False)
        m.switch_to(D1, 0)
        self.assertEqual(self.game_state(), (True, 1))
        self.assertEqual(self.win.foreground, self.game, "its desktop's last active window, never the Overview")

    def test_a_window_moved_to_a_desktop_is_in_front_there(self):
        m = self.setup_game(blur=0)
        notes = self.win.add("Notes")
        m.sync()
        m.switch_to(D1, 1)
        self.win.set_foreground(self.editor)
        m.switch_to(D1, 0)
        m.move_window_to_desktop(notes, D1, 1)
        m.switch_to(D1, 1)
        self.assertEqual(self.win.foreground, notes)

    def test_a_full_screen_window_the_user_minimized_stays_minimized(self):
        m = self.setup_game(blur=0)
        self.win.windows[self.game].show_cmd = 2  # (minimized by the user)
        m.switch_to(D1, 1)
        m.switch_to(D1, 0)
        self.assertEqual(self.game_state(), (True, 2))

    def test_an_ordinary_window_showing_itself_minimized_while_hidden_is_adopted_as_before(self):
        m = self.setup_game(blur=0)
        chat = self.win.add("Chat", blur_minimizes=2)  # (a title bar: not full screen)
        m.sync()
        self.win.set_foreground(chat)
        m.switch_to(D1, 1)
        m.sync()
        self.assertEqual(self.where(m, chat), 1, "its app showed it: on the desktop shown")

    def test_exit_shows_a_game_that_minimized_itself_while_hidden_full_screen(self):
        m = self.setup_game(blur=2)
        m.switch_to(D1, 1)
        m.sync()
        m.end()
        self.assertEqual(self.game_state(), (True, 1))

    def test_the_overview_learns_the_game_minimized_itself_as_it_opened(self):
        m = self.setup_game(blur=1)
        self.assertFalse(m.focus_minimized())
        self.open_overview(m)
        self.assertTrue(m.focus_minimized())
        m.focus_back(True)
        self.assertFalse(m.focus_minimized(), "once closed: never again")

    def test_a_window_without_a_title_bar_not_covering_a_monitor_is_not_full_screen(self):
        m = self.setup_game(blur=1)
        small = self.win.add("Popup", rect=(100, 100, 600, 400), style=N.WS_POPUP, blur_minimizes=1)
        m.sync()
        self.win.set_foreground(small)
        m.focus_leaving()
        self.win.set_foreground(self.overview)
        self.assertFalse(m.focus_minimized())

    def test_forgotten_once_shown_or_closed(self):
        m = self.setup_game(blur=2)
        m.switch_to(D1, 1)
        self.assertEqual(m._full_hidden, {self.game})
        m.switch_to(D1, 0)
        self.assertEqual(m._full_hidden, set())
        m.switch_to(D1, 1)
        self.win.close(self.game)
        m.sync()
        self.assertEqual(m._full_hidden, set())


class OverviewHooks(unittest.TestCase):
    def tearDown(self):
        Overview._open = None

    def test_the_overview_tells_the_manager_before_it_takes_the_focus(self):
        calls = []
        mgr = SimpleNamespace(focus_leaving=lambda: calls.append("leaving"))
        with mock.patch.object(Overview, "_setup", lambda ov, m, scr: calls.append("opened")), \
                mock.patch.object(N, "pick_screen", return_value=object()):
            Overview.toggle(mgr)
        self.assertEqual(calls, ["leaving", "opened"])

    def test_deactivated_by_the_game_minimizing_as_it_opens_it_takes_the_focus_back_once(self):
        from src import gui as G
        posted = []
        ov = SimpleNamespace(hwnd=7, _acting=False, _drag=None, _regained=False, _opened_at=10_000,
                             _focus_minimized=lambda: True)
        ov._takes_focus_back = lambda: Overview._takes_focus_back(ov)
        with mock.patch.object(G, "PostMessageW", lambda h, msg, wp, lp: posted.append(msg)), \
                mock.patch.object(N, "tick_count64", return_value=10_300):
            Overview.on_message(ov, G.WM_ACTIVATE, G.WA_INACTIVE, 0)
            Overview.on_message(ov, G.WM_ACTIVATE, G.WA_INACTIVE, 0)
        from src.overview import WM_REGAIN
        self.assertEqual(posted, [WM_REGAIN, G.WM_CLOSE], "taken back once; a second deactivation closes it")

    def test_after_its_first_second_or_without_a_minimized_game_a_deactivation_closes_it(self):
        from src import gui as G
        for now, minimized in ((11_500, True), (10_300, False)):
            posted = []
            ov = SimpleNamespace(hwnd=7, _acting=False, _drag=None, _regained=False, _opened_at=10_000,
                                 _focus_minimized=lambda: minimized)
            ov._takes_focus_back = lambda: Overview._takes_focus_back(ov)
            with mock.patch.object(G, "PostMessageW", lambda h, msg, wp, lp: posted.append(msg)), \
                    mock.patch.object(N, "tick_count64", return_value=now):
                Overview.on_message(ov, G.WM_ACTIVATE, G.WA_INACTIVE, 0)
            self.assertEqual(posted, [G.WM_CLOSE], (now, minimized))

    def test_closing_gives_the_focus_back_only_while_it_has_it(self):
        for fg, give_back, want in ((7, True, True), (9, True, False), (7, False, False)):
            got = []
            ov = SimpleNamespace(hwnd=7, _closing=False, destroy=lambda: got.append("destroyed"),
                                 _focus_back=lambda restore: got.append(restore))
            with mock.patch.object(N, "get_foreground", return_value=fg):
                Overview.close(ov, give_back)
            self.assertEqual(got, [want, "destroyed"], (fg, give_back))


if __name__ == "__main__":
    unittest.main()
