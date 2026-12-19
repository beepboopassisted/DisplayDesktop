# The owner-drawn tray menu items (tray_menu.py): measured and drawn into an off-screen bitmap
# (nothing is shown on screen).
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import ctypes
import unittest
from unittest import mock

from src import gui as G
from src import tray as T
from src import tray_menu as TM

ARROW = TM.Item(1, "Overview", "Ctrl+Alt+", "up")
PLAIN = TM.Item(2, "Settings")
# the profile submenu's kinds of row, and its item in the menu
TICKED = TM.Item(3, "Work", check=True, trash=True)
UNTICKED = TM.Item(4, "Work", check=False, trash=True)
NO_CHECK = TM.Item(5, "Work", trash=True)
SUB = TM.Item(6, "Default", sub=(TM.Item(7, "Inside"),))
GREY = TM.Item(8, "Add Profile", check=False, grey=True)
NOT_GREY = TM.Item(9, "Add Profile", check=False)
SET_LAYOUT = TM._SetLayout  # (the real one, also while a test replaces the painter's)


def painter(dpi: int = 96) -> TM.MenuPainter:
    # no window: the plain (unthemed) background is used
    return TM.MenuPainter(0, [ARROW, PLAIN, TICKED, UNTICKED, NO_CHECK, SUB, GREY, NOT_GREY], dpi)


def measure(p: TM.MenuPainter, item_id: int) -> tuple[int, int]:
    mis = TM.MEASUREITEMSTRUCT(TM.ODT_MENU, 0, item_id, 0, 0, 0)
    assert p.measure(ctypes.addressof(mis))
    return mis.itemWidth, mis.itemHeight


def render(p: TM.MenuPainter, item_id: int, w: int, h: int, hot: bool = False, rtl: bool = False) -> list[list[int]]:
    # Draws one item into a w x h bitmap; returns rows of 0xRRGGBB pixels. `rtl`: into a mirrored DC with no window,
    # as a right-to-left menu's fade-in paints it
    dc = G.CreateCompatibleDC(0)
    bmp, bits = G.create_dib(w, h)
    old = G.SelectObject(dc, bmp)
    try:
        G.fill_rect(dc, (0, 0, w, h), G.rgb(255, 0, 255))  # anything not drawn stays magenta
        dis = TM.DRAWITEMSTRUCT(TM.ODT_MENU, 0, item_id, 0, TM.ODS_SELECTED if hot else 0, 0, dc,
                                G.N.RECT(0, 0, w, h), 0)
        if rtl:
            SET_LAYOUT(dc, TM.LAYOUT_RTL)
            assert p.draw(ctypes.addressof(dis))
            assert TM._GetLayout(dc) == TM.LAYOUT_RTL, "the DC's layout given back"
        else:
            assert p.draw(ctypes.addressof(dis))
        px = (ctypes.c_uint32 * (w * h)).from_address(bits)
        return [[px[y * w + x] & 0xFFFFFF for x in range(w)] for y in range(h)]
    finally:
        G.SelectObject(dc, old)
        G.DeleteObject(bmp)
        G.DeleteDC(dc)


def dark(c: int) -> bool:
    return sum((c >> s) & 0xFF for s in (0, 8, 16)) < 3 * 128


class MenuItems(unittest.TestCase):
    def setUp(self):
        self.p = painter()
        self.addCleanup(self.p.close)

    def test_sizes(self):
        aw, ah = measure(self.p, ARROW.id)
        pw, ph = measure(self.p, PLAIN.id)
        self.assertGreater(aw, pw, "the shortcut column makes the item wider")
        self.assertEqual(ah, ph)
        _, sh = measure(self.p, TM.SEPARATOR_ID)
        self.assertLess(sh, ph, "a divider is thinner than an item")
        big = painter(192)
        self.addCleanup(big.close)
        self.assertEqual(measure(big, PLAIN.id)[1], ph * 2, "sizes follow the monitor's DPI")

    def test_width_fits_the_text_snugly(self):
        # No fixed minimum: the item is the text plus the insets (and the gap before a shortcut).
        dc = G.CreateCompatibleDC(0)
        try:
            label = self.p._width(dc, ARROW.label, self.p.font)
            keys = self.p._shortcut_width(dc, ARROW)
            plain = self.p._width(dc, PLAIN.label, self.p.font)
        finally:
            G.DeleteDC(dc)
        inset = self.p.s(TM.TEXT_LEFT) + self.p.s(TM.TEXT_RIGHT)
        self.assertEqual(measure(self.p, ARROW.id)[0], inset + label + self.p.s(TM.SHORTCUT_GAP) + keys)
        self.assertEqual(measure(self.p, PLAIN.id)[0], inset + plain)
        self.assertLessEqual(TM.SHORTCUT_GAP, 24, "a short gap: shorter labels give a narrower menu")

    def test_label_left_shortcut_and_arrow_right(self):
        w, h = 260, measure(self.p, ARROW.id)[1]
        rows = render(self.p, ARROW.id, w, h)
        self.assertFalse(any(c == 0xFF00FF for r in rows for c in r), "the whole item is painted")
        ink = [x for r in rows for x, c in enumerate(r) if dark(c)]
        self.assertTrue(ink and min(ink) >= self.p.s(TM.TEXT_LEFT) - 1, "label starts at the text inset")
        right_edge = w - self.p.s(TM.TEXT_RIGHT)
        self.assertTrue(any(right_edge - self.p.s(14) <= x <= right_edge for x in ink), "ink at the right edge")
        with mock.patch.object(TM, "arrow_glyph", return_value=(" ", False)):  # same item, no arrow
            no_arrow = render(self.p, ARROW.id, w, h)
        cols = range(right_edge - self.p.s(10), right_edge)
        self.assertTrue(any(rows[y][x] != no_arrow[y][x] for y in range(h) for x in cols),
                        "the arrow is drawn at the right edge")

    def test_icon_font_arrows_with_a_fallback(self):
        self.assertIn(TM.icon_face(), TM.ICON_FONTS + ("",))
        with mock.patch.object(TM, "_icon_face", ""):
            self.assertEqual(TM.arrow_glyph("up"), ("↑", False))
        with mock.patch.object(TM, "_icon_face", "Segoe Fluent Icons"):
            self.assertEqual(TM.arrow_glyph("left"), ("", True))

    def test_hover_highlights_the_item(self):
        w, h = 260, measure(self.p, PLAIN.id)[1]
        normal = render(self.p, PLAIN.id, w, h)
        hot = render(self.p, PLAIN.id, w, h, hot=True)
        y, x = h // 2, w - 30  # inside the highlight, away from the text
        self.assertNotEqual(normal[y][x], hot[y][x])

    def test_divider_is_a_thin_line(self):
        w, h = 200, measure(self.p, TM.SEPARATOR_ID)[1]
        rows = render(self.p, TM.SEPARATOR_ID, w, h)
        lines = [y for y, r in enumerate(rows) if r[w // 2] != rows[0][w // 2]]
        self.assertTrue(1 <= len(lines) <= 2, f"one thin line ({lines})")

    def test_tray_window_passes_the_menu_messages_to_the_painter(self):
        p = mock.Mock()
        p.measure.return_value = p.draw.return_value = True
        app = mock.Mock(_menu_painter=p)
        self.assertEqual(T.TrayApp.on_message(app, TM.WM_MEASUREITEM, 0, 123), 1)
        self.assertEqual(T.TrayApp.on_message(app, TM.WM_DRAWITEM, 0, 456), 1)
        p.measure.assert_called_once_with(123)
        p.draw.assert_called_once_with(456)
        app._menu_painter = None  # no menu open: default handling
        self.assertIsNone(T.TrayApp.on_message(app, TM.WM_DRAWITEM, 0, 456))


def ink_x(rows) -> list[int]:
    return [x for r in rows for x, c in enumerate(r) if dark(c)]


class SubmenuRows(unittest.TestCase):
    # The profile submenu: a check column, a delete glyph at the right end, a greyed Add Profile; its item in the
    # menu: a chevron at the right end (no system arrow over it); all drawn left to right in a right-to-left menu
    def setUp(self):
        self.p = painter()
        self.addCleanup(self.p.close)

    def test_widths(self):
        dc = G.CreateCompatibleDC(0)
        try:
            label = self.p._width(dc, "Work", self.p.font)
            trash = self.p._width(dc, *self.p.glyph("trash"))
        finally:
            G.DeleteDC(dc)
        inset = self.p.s(TM.TEXT_LEFT) + self.p.s(TM.TEXT_RIGHT)
        self.assertEqual(measure(self.p, NO_CHECK.id)[0], inset + label + self.p.s(TM.GLYPH_GAP) + trash)
        self.assertEqual(measure(self.p, UNTICKED.id)[0], measure(self.p, NO_CHECK.id)[0] + self.p.s(TM.CHECK_W),
                         "the check column")
        self.assertEqual(measure(self.p, TICKED.id), measure(self.p, UNTICKED.id))
        self.assertEqual(measure(self.p, SUB.id)[1], measure(self.p, PLAIN.id)[1], "one height")

    def test_the_tick_is_in_the_check_column_and_the_label_after_it(self):
        w, h = 200, measure(self.p, TICKED.id)[1]
        ticked, unticked = render(self.p, TICKED.id, w, h), render(self.p, UNTICKED.id, w, h)
        left, col = self.p.s(TM.TEXT_LEFT), self.p.s(TM.CHECK_W)
        self.assertTrue(any(left <= x < left + col for x in ink_x(ticked)), "the tick")
        self.assertFalse(any(x < left + col for x in ink_x(unticked)), "no tick: the column stays empty")
        self.assertGreaterEqual(min(ink_x(unticked)), left + col - 1, "the label starts after the column")

    def test_the_delete_glyph_sits_at_the_right_end(self):
        w, h = 200, measure(self.p, NO_CHECK.id)[1]
        rows = render(self.p, NO_CHECK.id, w, h)
        right = w - self.p.s(TM.TEXT_RIGHT)
        with mock.patch.dict(TM.GLYPHS, trash=(" ", " ")):
            without = render(self.p, NO_CHECK.id, w, h)
        changed = {x for y in range(h) for x in range(w) if rows[y][x] != without[y][x]}
        self.assertTrue(changed and min(changed) >= right - self.p.s(16) and max(changed) <= right, sorted(changed))

    def test_the_submenu_item_has_a_chevron_and_no_system_arrow(self):
        w, h = 200, measure(self.p, SUB.id)[1]
        with mock.patch.object(TM, "_ExcludeClipRect") as keep_off:
            rows = render(self.p, SUB.id, w, h)
            self.assertEqual(keep_off.call_args[0][1:], (0, 0, w, h), "the whole item: the system draws nothing on it")
            keep_off.reset_mock()
            render(self.p, PLAIN.id, w, h)
            keep_off.assert_not_called()
        right = w - self.p.s(TM.TEXT_RIGHT)
        self.assertTrue(any(right - self.p.s(12) <= x <= right for x in ink_x(rows)), "the chevron at the right end")
        self.assertEqual(TM.GLYPHS["sub"][0], "\ue76b", "ChevronLeft: it opens on the left")

    def test_a_greyed_item_is_lighter_and_never_highlighted(self):
        w, h = 200, measure(self.p, GREY.id)[1]
        grey, normal = render(self.p, GREY.id, w, h), render(self.p, NOT_GREY.id, w, h)

        def darkest(rows):
            return min(sum((c >> s) & 0xFF for s in (0, 8, 16)) for r in rows for c in r)
        self.assertGreater(darkest(grey), darkest(normal) + 60)
        self.assertEqual(render(self.p, GREY.id, w, h, hot=True), grey, "no hover highlight")
        self.assertNotEqual(render(self.p, NOT_GREY.id, w, h, hot=True), normal)

    def test_a_right_to_left_menu_draws_its_items_left_to_right_even_with_no_window(self):
        # (the fade-in paints the menu into a bitmap: no window there. Its items once came out blank, the menu white
        # until each item was hovered)
        for it in (TICKED, SUB, ARROW, PLAIN):
            w, h = 220, measure(self.p, it.id)[1]
            with self.subTest(item=it.label):
                self.assertEqual(render(self.p, it.id, w, h, rtl=True), render(self.p, it.id, w, h))
        w, h = 220, measure(self.p, SUB.id)[1]
        with mock.patch.object(TM, "_SetLayout"):  # (the mirroring left on while copied: it comes out wrong)
            mirrored = render(self.p, SUB.id, w, h, rtl=True)
        self.assertNotEqual(mirrored, render(self.p, SUB.id, w, h))

    def test_items_land_at_their_own_place_in_a_mirrored_menu(self):
        w, h = 220, measure(self.p, PLAIN.id)[1]

        def menu(rtl):
            dc = G.CreateCompatibleDC(0)
            bmp, bits = G.create_dib(w, 2 * h)
            old = G.SelectObject(dc, bmp)
            try:
                if rtl:
                    SET_LAYOUT(dc, TM.LAYOUT_RTL)
                for i, it in enumerate((PLAIN, SUB)):
                    dis = TM.DRAWITEMSTRUCT(TM.ODT_MENU, 0, it.id, 0, 0, 0, dc, G.N.RECT(0, i * h, w, (i + 1) * h), 0)
                    assert self.p.draw(ctypes.addressof(dis))
                return list((ctypes.c_uint32 * (w * 2 * h)).from_address(bits))
            finally:
                G.SelectObject(dc, old)
                G.DeleteObject(bmp)
                G.DeleteDC(dc)
        self.assertEqual(menu(True), menu(False), "the second item under the first, each left to right")

    def test_an_item_lands_where_the_mirrored_dc_puts_its_rect(self):
        # (where the DC's own fill of the item's rect goes: also with its origin moved, as a WM_PRINT of the menu
        # into a bitmap may have)
        w, h = 200, measure(self.p, SUB.id)[1]
        size = w + 12
        drawn = render(self.p, SUB.id, w, h)
        set_origin = G.N._f(G.N.gdi32, "SetViewportOrgEx", G.N.BOOL, G.N.H, ctypes.c_int, ctypes.c_int,
                            ctypes.c_void_p)

        def paint(item):
            dc = G.CreateCompatibleDC(0)
            bmp, bits = G.create_dib(size, h)
            old = G.SelectObject(dc, bmp)
            try:
                G.fill_rect(dc, (0, 0, size, h), G.rgb(255, 0, 255))
                SET_LAYOUT(dc, TM.LAYOUT_RTL)
                set_origin(dc, origin, 0, None)
                if item:
                    dis = TM.DRAWITEMSTRUCT(TM.ODT_MENU, 0, SUB.id, 0, 0, 0, dc, G.N.RECT(0, 0, w, h), 0)
                    assert self.p.draw(ctypes.addressof(dis))
                else:
                    G.fill_rect(dc, (0, 0, w, h), 0)
                px = (ctypes.c_uint32 * (size * h)).from_address(bits)
                return [[px[y * size + x] & 0xFFFFFF for x in range(size)] for y in range(h)]
            finally:
                G.SelectObject(dc, old)
                G.DeleteObject(bmp)
                G.DeleteDC(dc)
        for origin in (0, 5, 12):  # (12: the bitmap's spare width, the rect at its left edge)
            with self.subTest(origin=origin):
                place = [x for x in range(size) if paint(False)[0][x] != 0xFF00FF]
                got = paint(True)
                self.assertEqual(len(place), w)
                self.assertEqual([[r[x] for x in place] for r in got], drawn, "there, left to right")
                self.assertTrue(all(r[x] == 0xFF00FF for r in got for x in range(size) if x not in place),
                                "nothing elsewhere")

    def test_where_a_click_on_the_delete_glyph_is(self):
        w, h = 200, measure(self.p, NO_CHECK.id)[1]

        def to_screen(hwnd, to, rect, n):
            r = rect._obj
            r.left, r.top, r.right, r.bottom = r.left + 1000, r.top + 500, r.right + 1000, r.bottom + 500
            return 1
        self.assertFalse(self.p.trash_at(NO_CHECK.id, (1000, 500)), "not drawn yet")
        with mock.patch.object(TM, "_WindowFromDC", return_value=1), \
                mock.patch.object(TM, "_MapWindowPoints", side_effect=to_screen):
            render(self.p, NO_CHECK.id, w, h)
        right = w - self.p.s(TM.TEXT_RIGHT)
        self.assertTrue(self.p.trash_at(NO_CHECK.id, (1000 + right - 4, 500 + h // 2)), "on the glyph")
        self.assertTrue(self.p.trash_at(NO_CHECK.id, (1000 + w - 1, 500)), "right of it, to the item's end")
        self.assertFalse(self.p.trash_at(NO_CHECK.id, (1000 + self.p.s(TM.TEXT_LEFT) + 4, 500 + h // 2)), "the label")
        self.assertFalse(self.p.trash_at(NO_CHECK.id, (1000 + right - 4, 500 + h)), "under the item")
        self.assertFalse(self.p.trash_at(NO_CHECK.id, None))
        self.assertFalse(self.p.trash_at(TICKED.id, (1000 + right - 4, 500 + h // 2)), "another row")


class BuildMenu(unittest.TestCase):
    # Real menus (never shown): owner-drawn items in order, the submenu under its item's own ID, greyed items
    def test_a_menu_with_its_submenu(self):
        get_info = G.N._f(G.N.user32, "GetMenuItemInfoW", G.N.BOOL, G.N.H, ctypes.c_uint, G.N.BOOL,
                          ctypes.POINTER(TM.MENUITEMINFOW))
        count = G.N._f(G.N.user32, "GetMenuItemCount", ctypes.c_int, G.N.H)
        is_menu = G.N._f(G.N.user32, "IsMenu", G.N.BOOL, G.N.H)

        def info(menu, i):
            mii = TM.MENUITEMINFOW(ctypes.sizeof(TM.MENUITEMINFOW), TM.MIIM_FTYPE | TM.MIIM_ID | TM.MIIM_SUBMENU | 0x1)
            self.assertTrue(get_info(menu, i, True, ctypes.byref(mii)))
            return mii.fType, mii.wID, mii.hSubMenu, mii.fState
        items = [TM.Item(1, "A"), None, TM.Item(11, "Default", sub=[
            TM.Item(100, "Default", check=True), None, TM.Item(12, "Add Profile", check=False, grey=True)])]
        menu = TM.build_menu(items)
        try:
            self.assertEqual(count(menu), 3)
            self.assertEqual(info(menu, 0)[:3], (TM.MF_OWNERDRAW, 1, 0))
            self.assertTrue(info(menu, 1)[0] & TM.MF_SEPARATOR)
            ftype, wid, sub, _ = info(menu, 2)
            self.assertEqual((ftype, wid), (TM.MF_OWNERDRAW, 11), "the submenu's item keeps its own ID")
            self.assertTrue(sub and count(sub) == 3)
            self.assertEqual(info(sub, 0)[1], 100)
            self.assertFalse(info(sub, 0)[3] & TM.MF_GRAYED)
            self.assertTrue(info(sub, 2)[3] & TM.MF_GRAYED, "greyed")
        finally:
            G.DestroyMenu(menu)
        self.assertFalse(is_menu(sub), "destroyed with its menu")

    def test_every_item_for_the_painter(self):
        items = [TM.Item(1, "A"), None, TM.Item(11, "B", sub=[TM.Item(100, "C"), None, TM.Item(12, "D")])]
        self.assertEqual([it.id for it in TM.all_items(items)], [1, 11, 100, 12])


if __name__ == "__main__":
    unittest.main()
