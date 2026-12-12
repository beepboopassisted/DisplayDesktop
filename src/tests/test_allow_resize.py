# Allow Resize (tray Edit): an app ticked gets its windows' saved size back too wherever DisplayDesktop puts a
# window back (Load, the startup put-back and its settle watch, reopened windows); every other app's windows
# keep their own size (NEVER RESIZE). One tick per app (program; Store apps by title, as matching counts
# them) for every display layout, kept in layout.json ("Resize", file format 10).
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import ctypes
import json
import os
import unittest
from unittest import mock

from src import layout as LY
from src import layout_editor as ED
from src import paths
from src.desktop_manager import STARTUP_GRACE_MS, DesktopManager
from src.paths import LAYOUT_FILE
from src.places import REFRESH_MS

from fakes import FakeScreen, FakeSnapshots
from test_desktop_manager import Base
from test_layout_editor import Base as EditorBase

D1, D2 = r"\\.\DISPLAY1", r"\\.\DISPLAY2"
BROWSER = dict(exe=r"C:\Program Files\Web Browser\browser.exe", cls="BrowserWindowClass")
OTHER = dict(exe=r"C:\Program Files\Other Browser\browser2.exe", cls="BrowserWindowClass2")
STORE = dict(exe=r"C:\Windows\System32\ApplicationFrameHost.exe", cls="ApplicationFrameWindow")
CALC = LY.resize_key(STORE["exe"], LY.title_hash("Calculator"))


def key(app: dict) -> tuple:
    return LY.resize_key(app["exe"], "")


def size(r):
    return r[2] - r[0], r[3] - r[1]


class Run(Base):
    def rect(self, h):
        return self.win.windows[h].rect

    def running(self) -> DesktopManager:
        m = self.manager()
        m.sync()
        self.win.advance(STARTUP_GRACE_MS + 1)  # (past the startup grace)
        m.sync()
        return m

    def step(self, m):
        self.win.advance(REFRESH_MS)
        m.sync()

    def data(self) -> dict:
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            return json.load(fh)


class LoadResizes(Run):
    def setUp(self):
        super().setUp()
        self.b1 = self.win.add("Page one", 0, rect=(100, 100, 900, 700), **BROWSER)
        self.b2 = self.win.add("Page two", 0, rect=(300, 200, 1500, 1000), **BROWSER)
        self.o = self.win.add("Other page", 1, rect=(2000, 100, 2800, 700), **OTHER)
        self.m = self.running()
        self.assertEqual(self.m.save_desktops(), 3)

    def moved_and_resized(self):
        self.win.windows[self.b1].rect = (500, 500, 900, 800)
        self.win.windows[self.b2].rect = (50, 50, 450, 350)
        self.win.windows[self.o].rect = (2100, 200, 2500, 500)
        self.m.sync()

    def test_load_gives_a_ticked_app_s_windows_their_saved_size(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.moved_and_resized()
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.rect(self.b1), (100, 100, 900, 700))
        self.assertEqual(self.rect(self.b2), (300, 200, 1500, 1000), "each window its own place and size")
        self.assertEqual(self.rect(self.o), (2000, 100, 2400, 400), "not ticked: saved position, its own size")

    def test_unticked_again_load_moves_only(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.assertEqual(self.m.set_resize(key(BROWSER), False), 0)
        self.moved_and_resized()
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.rect(self.b1), (100, 100, 500, 400))
        self.assertEqual(self.rect(self.b2), (300, 200, 700, 500))

    def test_a_saved_size_is_never_bigger_than_the_display(self):
        big = self.win.add("Big page", 1, rect=(1950, 20, 3790, 1020), **BROWSER)  # 1840x1000 on display 2
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 4)
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.win.screen_list[1] = FakeScreen(D2, (1920, 0, 3200, 720), (1920, 0, 3200, 680))  # now 1280x720
        self.win.windows[big].rect = (1950, 20, 2350, 320)
        self.m.sync()
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(size(self.rect(big)), (1280, 680), "the saved size, cut to the work area")

    def test_moves_never_resize_a_ticked_app_s_window(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.m.move_window_to_desktop(self.b2, D2, 0)
        self.assertEqual(size(self.rect(self.b2)), (1200, 800), "a move is not a put-back")


class StartupResizes(Run):
    # After a restart: the startup put-back gives a ticked app's window its last size, and puts it back
    # if the app sizes it right after (the settle watch); an app not ticked keeps its own size
    def restarted(self, tick=True):
        self.win.add("Page", 0, rect=(100, 100, 700, 600), **BROWSER)
        self.win.add("Other page", 0, rect=(1000, 100, 1600, 600), **OTHER)
        m = self.manager()
        m.settle_ms = 1000
        m.sync()
        if tick:
            self.assertEqual(m.set_resize(key(BROWSER), True), 0)
        self.win.advance(STARTUP_GRACE_MS + 1)
        m.sync()
        m.snapshot()
        m.restore_all()
        self.win.reboot()
        m = self.manager()  # (reads the tick back from layout.json)
        m.settle_ms = 1000
        m.sync()
        h = self.win.add("Page", 0, rect=(50, 50, 500, 500), **BROWSER)
        o = self.win.add("Other page", 0, rect=(60, 60, 460, 460), **OTHER)
        m.sync()
        return m, h, o

    def test_put_back_in_its_last_size(self):
        m, h, o = self.restarted()
        self.assertEqual(self.rect(h), (100, 100, 700, 600))
        self.assertEqual(self.rect(o), (1000, 100, 1400, 500), "not ticked: its own size")

    def test_an_app_sizing_its_window_right_after_gets_it_put_back(self):
        m, h, o = self.restarted()
        self.win.advance(100)
        self.win.windows[h].rect = (100, 100, 900, 800)  # (a browser restoring its own window bounds)
        self.win.windows[o].rect = (1000, 100, 1800, 800)
        m.sync()
        self.assertEqual(self.rect(h), (100, 100, 700, 600))
        self.assertEqual(self.rect(o), (1000, 100, 1800, 800), "not ticked: a size change alone is left alone")

    def test_not_ticked_nothing_is_resized(self):
        m, h, o = self.restarted(tick=False)
        self.assertEqual(self.rect(h), (100, 100, 550, 550))


class ReopenResizes(Run):
    def test_a_reopened_window_of_a_ticked_app_gets_its_size_back(self):
        m = self.running()
        self.assertEqual(m.set_resize(key(BROWSER), True), 0)
        b = self.win.add("Page", 0, rect=(100, 100, 900, 700), **BROWSER)
        o = self.win.add("Other page", 1, rect=(2100, 150, 2900, 750), **OTHER)
        self.step(m)
        self.win.close(b)
        self.win.close(o)
        self.step(m)
        b2 = self.win.add("Page", 0, rect=(300, 300, 700, 600), **BROWSER)
        o2 = self.win.add("Other page", 0, rect=(300, 300, 700, 600), **OTHER)
        self.step(m)
        self.assertEqual(self.rect(b2), (100, 100, 900, 700))
        self.assertEqual(self.rect(o2), (2100, 150, 2500, 450), "not ticked: its place, its own size")


class StoreApps(Run):
    def test_ticked_calculators_get_their_sizes_another_store_app_keeps_its_own(self):
        c1 = self.win.add("Calculator", 0, pid=31, rect=(100, 100, 500, 700), **STORE)
        c2 = self.win.add("Calculator", 0, pid=31, rect=(600, 100, 1100, 800), **STORE)
        c3 = self.win.add("Calculator", 1, pid=31, rect=(2000, 100, 2400, 600), **STORE)
        st = self.win.add("Settings", 0, pid=31, rect=(1200, 100, 1800, 700), **STORE)
        m = self.running()
        self.assertEqual(m.save_desktops(), 4)
        self.assertEqual(m.set_resize(CALC, True), 0)
        for h in (c1, c2, c3, st):
            self.win.windows[h].rect = (300, 300, 700, 650)
        m.sync()
        m.load_desktops()
        m.sync()
        self.assertEqual([self.rect(h) for h in (c1, c2, c3)],
                         [(100, 100, 500, 700), (600, 100, 1100, 800), (2000, 100, 2400, 600)])
        self.assertEqual(self.rect(st), (1200, 100, 1600, 450), "another Store app: its own size")


class File(Run):
    def setUp(self):
        super().setUp()
        self.win.add("Page", 0, rect=(100, 100, 900, 700), **BROWSER)
        self.m = self.running()
        self.assertEqual(self.m.save_desktops(), 1)

    def test_nothing_ticked_writes_no_key(self):
        self.assertNotIn("Resize", self.data())

    def test_ticks_are_written_and_read_by_the_next_run(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.assertEqual(self.m.set_resize(CALC, True), 0)
        d = self.data()
        self.assertEqual(d["Resize"], [{"Exe": r"c:\program files\web browser\browser.exe"},
                                       {"Exe": r"c:\windows\system32\applicationframehost.exe",
                                        "TitleHash": LY.title_hash("Calculator")}])
        self.assertEqual(d["Format"], paths.FORMAT)
        self.assertEqual(len(d["Setups"][0]["Windows"]), 1, "the save kept")
        self.assertEqual(self.manager().resize_apps(), {key(BROWSER), CALC})
        self.assertEqual(self.m.set_resize(CALC, False), 0)
        self.assertEqual(self.data()["Resize"], [{"Exe": r"c:\program files\web browser\browser.exe"}])
        self.assertEqual(self.m.set_resize(key(BROWSER), False), 0)
        self.assertNotIn("Resize", self.data())

    def test_a_tick_that_cant_be_written_changes_nothing(self):
        with mock.patch.object(LY, "write_json", return_value=False):
            self.assertEqual(self.m.set_resize(key(BROWSER), True), -1)
        self.assertEqual(self.m.resize_apps(), frozenset())
        self.assertNotIn("Resize", self.data())

    def test_a_save_that_cant_be_read_is_never_written_over(self):
        with mock.patch.object(self.m._layout, "read_problem", return_value=LY.NOT_READ_YET), \
                mock.patch.object(LY, "write_json") as write:
            self.assertEqual(self.m.set_resize(key(BROWSER), True), LY.NOT_READ_YET)
        write.assert_not_called()
        self.assertEqual(self.m.resize_apps(), frozenset())

    def test_save_and_edit_keep_the_ticks(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.assertEqual(self.m.save_desktops(), 1)
        self.assertIn("Resize", self.data())
        entries, showing = self.m._layout.saved()
        self.assertEqual(self.m.write_saved({entries[0]: {"Desktop": 0, "Left": 150}}, showing), 0)
        self.assertEqual(self.data()["Resize"], [{"Exe": r"c:\program files\web browser\browser.exe"}])

    def test_clear_keeps_them_clear_all_drops_them(self):
        self.assertEqual(self.m.set_resize(key(BROWSER), True), 0)
        self.m.clear_desktops()
        self.assertIn("Resize", self.data(), "Clear (the displays attached now): an app's tick serves every layout")
        self.assertEqual(self.m.resize_apps(), {key(BROWSER)})
        self.m.clear_desktops(every_setup=True)
        self.assertNotIn("Resize", self.data(), "Clear All: nothing of the saves is left")
        self.assertEqual(self.m.resize_apps(), frozenset())

    def write_raw(self, resize, fmt=None):
        d = self.data()
        d.pop("Resize", None)
        if resize is not None:
            d["Resize"] = resize
        if fmt is not None:
            d["Format"] = fmt
        with open(os.path.join(self.dir, LAYOUT_FILE), "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        self.m._layout._load_file()

    def test_odd_values_are_ignored_and_the_save_still_read(self):
        self.write_raw([1, {"Exe": 3}, {"Exe": ""}, {"Exe": r"C:\X\x.exe", "TitleHash": 7}, "y.exe"])
        self.assertEqual(self.m.resize_apps(), {(r"c:\x\x.exe", "")})
        self.assertEqual(len(self.m._layout.saved()[0]), 1)
        self.write_raw(5)
        self.assertEqual(self.m.resize_apps(), frozenset())
        self.assertEqual(len(self.m._layout.saved()[0]), 1)

    def test_a_format_9_file_has_no_ticks(self):
        self.assertGreaterEqual(paths.FORMAT, 10)
        self.assertIs(paths.MIGRATIONS[9], paths._from_9)
        self.write_raw(None, fmt=9)
        self.assertEqual(self.m.resize_apps(), frozenset())
        self.assertEqual(len(self.m._layout.saved()[0]), 1)


class EditorModel(EditorBase):
    # (alpha twice on display 1, beta on display 2, saved)
    def keys(self):
        return LY.resize_key(r"C:\Apps\alpha.exe", ""), LY.resize_key(r"C:\Apps\beta.exe", "")

    def test_each_saved_app_once_by_name(self):
        alpha, beta = self.keys()
        self.assertEqual([(k, name) for k, name, _ in self.model().apps()], [(alpha, "alpha"), (beta, "beta")])

    def test_a_tick_is_written_and_load_gives_the_saved_size(self):
        alpha, _ = self.keys()
        md = self.model()
        self.assertFalse(md.allows_resize(alpha))
        self.assertTrue(md.set_resize(alpha, True))
        self.assertTrue(md.allows_resize(alpha))
        self.assertEqual(self.m.resize_apps(), {alpha})
        self.win.windows[self.a1].rect = (500, 500, 700, 700)
        self.m.load_desktops()
        self.m.sync()
        self.assertEqual(self.win.windows[self.a1].rect, (100, 100, 900, 700))

    def test_a_tick_that_cant_be_written_is_told_and_shows_what_is_saved(self):
        alpha, _ = self.keys()
        md = self.model()
        with mock.patch.object(LY, "write_json", return_value=False), \
                mock.patch.object(ED.G, "message_box") as box:
            self.assertFalse(md.set_resize(alpha, True))
        box.assert_called_once()
        self.assertFalse(md.allows_resize(alpha))

    def test_one_tick_serves_every_layout(self):
        alpha, _ = self.keys()
        self.win.screen_list.pop(1)
        self.m.sync()
        self.win.advance(3000)
        self.m.sync()
        self.assertEqual(self.m.save_desktops(), 3)  # (display 1 alone: a save of its own)
        self.assertTrue(self.model().set_resize(alpha, True))
        other = ED.SavedDesktops(self.m, self.m.saved_layout(("MON-A", "MON-B")))
        self.assertFalse(other.attached)
        self.assertTrue(other.allows_resize(alpha))


class EditorWindow(EditorBase):
    def opened(self) -> ED.LayoutEditor:
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            self.assertEqual(ED.LayoutEditor.open(self.m), 0)
        self.addCleanup(ED.LayoutEditor.close_open)
        return ED.LayoutEditor.current()

    def box_pixel(self, ed, chip) -> int:
        # The checkbox's inside, away from the check mark, as drawn (0xBBGGRR)
        gdi = ctypes.WinDLL("gdi32")
        gdi.GetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        gdi.GetPixel.restype = ctypes.c_uint32
        s = ed.s
        x, y, w, h = chip.rect
        bs = s(14)
        bx, by = x + s(8), y + (h - bs) // 2
        screen = ED.G.GetDC(0)
        dc = ED.G.CreateCompatibleDC(screen)
        bmp = ED.G.CreateCompatibleBitmap(screen, x + w + 8, y + h + 8)
        old = ED.G.SelectObject(dc, bmp)
        try:
            ed._paint_extra(dc, 0)
            return gdi.GetPixel(dc, bx + int(bs * 0.7), by + int(bs * 0.75))
        finally:
            ED.G.SelectObject(dc, old)
            ED.G.DeleteObject(bmp)
            ED.G.DeleteDC(dc)
            ED.G.ReleaseDC(0, screen)

    def test_a_checkbox_per_saved_app_under_the_picker_and_a_click_ticks_it(self):
        ed = self.opened()
        self.assertEqual([c.label for c in ed._chips], ["alpha", "beta"])
        chip = ed._chips[0]
        px, py, pw, ph = ed._picker
        self.assertGreater(chip.rect[1], py + ph - 1, "under the Layout picker")
        self.assertLess(chip.rect[1] + chip.rect[3], min(c.rect[1] for c in ed.cards), "above the monitor rows")
        x, y = chip.rect[0] + chip.rect[2] // 2, chip.rect[1] + chip.rect[3] // 2
        self.assertEqual(ed.hit(x, y), ("resize", chip))
        ed._on_mouse_move(x, y)
        self.assertIs(ed._hover, chip, "drawn highlighted under the mouse")
        ed._on_mouse_move(px + 2, py + 2)
        self.assertIs(ed._hover, ed, "the Layout picker too")
        accent = ED.ACCENT[0] | ED.ACCENT[1] << 8 | ED.ACCENT[2] << 16
        self.assertNotEqual(self.box_pixel(ed, chip), accent, "unticked: an empty box")
        tips = ed._extra_tips(lambda r: r)
        self.assertEqual(len(tips), 2)
        self.assertTrue(tips[0][1].startswith("alpha\n") and "size" in tips[0][1])
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            ed._on_left_down(x, y)
            ed._on_left_up(x, y)
        alpha = LY.resize_key(r"C:\Apps\alpha.exe", "")
        self.assertEqual(self.m.resize_apps(), {alpha}, "written at once")
        with open(os.path.join(self.dir, LAYOUT_FILE), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["Resize"], [{"Exe": r"c:\apps\alpha.exe"}])
        chip = ed._chips[0]
        self.assertEqual(self.box_pixel(ed, chip), accent, "ticked: an accent box")
        with mock.patch.object(ED.G, "SetForegroundWindow"):
            ed._on_left_down(x, y)
            ed._on_left_up(x, y)
        self.assertEqual(self.m.resize_apps(), frozenset(), "a second click unticks it")

    def test_nothing_saved_no_checkboxes(self):
        os.remove(os.path.join(self.dir, LAYOUT_FILE))
        self.m = DesktopManager(win=self.win, snapshots=FakeSnapshots(), directory=self.dir)
        ed = self.opened()
        self.assertEqual(ed._chips, ())
        self.assertIsNone(ed._resize_label)


if __name__ == "__main__":
    unittest.main()
