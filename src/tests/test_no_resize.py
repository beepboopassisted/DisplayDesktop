# DisplayDesktop never changes a window's size: it moves windows (monitor, desktop, position, state) only.
# Every test here failed on the code that resized (fitting a window to a smaller display, Load and the
# startup put-back applying the saved width and height).
from __future__ import annotations

import unittest

from src import native as N
from src.desktop_manager import STARTUP_GRACE_MS, DesktopManager

from fakes import FakeScreen
from test_desktop_manager import Base

D1, D2 = r"\\.\DISPLAY1", r"\\.\DISPLAY2"


def size(r):
    return r[2] - r[0], r[3] - r[1]


class NoResize(Base):
    def small_second_display(self):
        # D2: a 1280x720 display (work area 1280x680) right of D1
        self.win.screen_list[1] = FakeScreen(D2, (1920, 0, 3200, 720), (1920, 0, 3200, 680))

    def test_a_move_to_a_smaller_display_keeps_the_size(self):
        self.small_second_display()
        a = self.win.add("Big", 0, rect=(100, 100, 1700, 1000))  # 1600x900: bigger than D2's work area
        m = self.manager()
        m.sync()
        m.move_window_to_desktop(a, D2, 0)
        r = self.win.windows[a].rect
        self.assertEqual(size(r), (1600, 900), "never shrunk to fit")
        self.assertEqual(r[:2], (1920, 0), "at the display's top-left corner")

    def test_a_move_that_fits_keeps_the_relative_position_and_size(self):
        a = self.win.add("A", 0, rect=(960, 520, 1460, 820))
        m = self.manager()
        m.sync()
        m.move_window_to_desktop(a, D2, 0)
        self.assertEqual(self.win.windows[a].rect, (1920 + 960, 520, 1920 + 1460, 820))

    def test_an_unplugged_display_s_window_keeps_its_size_on_the_main_display(self):
        self.win.screen_list[1] = FakeScreen(D2, (1920, 0, 4480, 1440), (1920, 0, 4480, 1400))  # a 2560x1440 display
        a = self.win.add("Big", 1, rect=(2000, 100, 4400, 1300))  # 2400x1200: bigger than the main display
        m = self.manager()
        m.sync()
        del self.win.screen_list[1]
        m.sync()
        r = self.win.windows[a].rect
        self.assertEqual(size(r), (2400, 1200), "never shrunk to fit")
        self.assertEqual(r[:2], (0, 0), "at the main display's top-left corner")
        self.assertTrue(self.visible(a))

    def test_load_puts_a_window_back_at_its_saved_position_in_its_own_size(self):
        a = self.win.add("A", 0, rect=(100, 100, 900, 700))
        m = self.manager()
        m.sync()
        m.save_desktops()
        self.win.windows[a].rect = (700, 300, 1200, 700)  # the user moved and resized it
        m.load_desktops()
        self.assertEqual(self.win.windows[a].rect, (100, 100, 600, 500), "saved position, its own 500x400")

    def test_load_keeps_the_size_of_a_maximized_window_s_restored_position(self):
        a = self.win.add("A", 0, rect=(100, 100, 900, 700))
        m = self.manager()
        m.sync()
        m.save_desktops()
        self.win.windows[a].rect = (700, 300, 1200, 700)
        self.win.windows[a].show_cmd = N.SW_SHOWMAXIMIZED
        m.load_desktops()
        self.assertNotEqual(self.win.windows[a].show_cmd, N.SW_SHOWMAXIMIZED, "the saved state: normal")
        self.assertEqual(self.win.windows[a].rect, (100, 100, 600, 500))


class NoResizeAtStart(Base):
    # A window put back after a restart: the saved position, the size the app opened it in; an app
    # resizing its window right after is left alone (only a move is put back)

    def restarted(self):
        self.win.add("Page", 0, cls="BrowserWindowClass", rect=(100, 100, 700, 600))
        m = self.manager()
        m.settle_ms = 1000
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        m = self.manager()
        m.settle_ms = 1000
        m.sync()
        h = self.win.add("Page", 0, cls="BrowserWindowClass", rect=(50, 50, 500, 500))
        m.sync()
        return m, h

    def test_put_back_at_its_place_in_the_size_it_opened_in(self):
        m, h = self.restarted()
        self.assertEqual(self.win.windows[h].rect, (100, 100, 550, 550))

    def test_an_app_resizing_its_window_right_after_is_left_alone(self):
        m, h = self.restarted()
        self.win.advance(100)
        self.win.windows[h].rect = (100, 100, 900, 800)  # the app sizes its window
        m.sync()
        self.assertEqual(self.win.windows[h].rect, (100, 100, 900, 800))

    def test_an_app_moving_its_window_right_after_gets_it_moved_back_in_its_size(self):
        m, h = self.restarted()
        self.win.advance(100)
        self.win.windows[h].rect = (600, 300, 1400, 1000)  # the app moves and sizes its window
        m.sync()
        self.assertEqual(self.win.windows[h].rect, (100, 100, 900, 800))


class NoResizeInEdit(unittest.TestCase):
    def test_moving_a_saved_window_to_a_smaller_display_keeps_its_size(self):
        r = DesktopManager._fit((100, 100, 1700, 1000), (0, 0, 1920, 1040), (1920, 0, 3200, 680))
        self.assertEqual(r, (1920, 0, 3520, 900))


if __name__ == "__main__":
    unittest.main()
