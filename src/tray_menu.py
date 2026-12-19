# The tray menu's items, drawn by the app (owner-drawn) so the keyboard shortcuts can sit in a
# right-aligned column with clear arrow keys.
#
# A standard menu draws every item in one font, and Segoe UI's arrows (← ↑ →) are thin; ↑ is narrow
# enough to look squished. Here the label and "Ctrl+Alt+" use Segoe UI at FONT_PT (Windows' 9 pt menu font) and the
# arrow
# uses Segoe Fluent Icons (else Segoe MDL2 Assets; plain Segoe UI arrows if neither exists),
# whose arrows are even and easy to see. The background comes from the Windows menu theme (uxtheme
# "MENU"); the hover highlight and separators are drawn in the Windows 11 style (a light rounded
# highlight, a thin line), because the theme's own versions are the older flat blue/grey ones. Separators
# are owner-drawn too (ID 0): mixed with owner-drawn items the system draws them as grey bands.
# Sizes follow the DPI of the monitor the menu opens on (the one under the mouse).
# A SUBMENU (the profile item's) opens ON THE LEFT (user's rule): Windows opens one on the right while it fits and has
# no flag for the side, but the submenus of a right-to-left menu (TPM_LAYOUTRTL) open on the left (checked: on the
# left with room on the right too; the menu itself still opens with its left edge at the point). Its items are drawn
# left to right all the same: draw() paints each into a bitmap of its own, put in place unflipped (no window
# needed: the fade-in paints the menu into a bitmap). An item with a submenu shows a left
# chevron at its right end (the system's own arrow is kept off it). Submenu rows have a check column (the one ticked)
# and may have a delete glyph at their right end: trash_at() tells whether the click that chose a row was on it.
from __future__ import annotations

import ctypes
from collections import namedtuple
from ctypes import POINTER, Structure, byref, c_long, c_size_t, c_uint, c_wchar_p, sizeof

from . import gui as G
from . import native as N

WM_DRAWITEM, WM_MEASUREITEM = 0x002B, 0x002C
MF_GRAYED, MF_OWNERDRAW, MF_SEPARATOR = 0x0001, 0x0100, 0x0800
MIIM_ID, MIIM_SUBMENU, MIIM_FTYPE = 0x0002, 0x0004, 0x0100
TPM_LAYOUTRTL = 0x8000
LAYOUT_RTL = 0x1
SEPARATOR_ID = 0
HOVER_ARGB = 0x0F000000     # black at 6% over the menu background (Windows 11 menu hover)
LINE_COLOR = 0xE0E0E0      # separator line (COLORREF: same in BGR)
ODT_MENU = 1
ODS_SELECTED = 0x0001
MENU_POPUPBACKGROUND, MENU_POPUPITEM = 9, 14
MPI_NORMAL, MPI_DISABLED = 1, 3
TMT_TEXTCOLOR = 3803
COLOR_MENU, COLOR_MENUTEXT, COLOR_GRAYTEXT = 4, 7, 17
TEXT_LEFT, TEXT_RIGHT = 12, 12  # text insets at 96 DPI
FONT_PT = 9        # Windows' default menu font size
ARROW_PT = 9 * 1.25  # (user) the shortcut arrows stay this size: even and easy to see
ITEM_HEIGHT = 21   # at 96 DPI (for the 9 pt font)
SHORTCUT_GAP = 24  # least space between a label and its shortcut at 96 DPI (the menu is as wide as it needs)
GLYPH_PT = 9       # the check mark, delete glyph and chevron
CHECK_W = 22       # the check column at 96 DPI (the label starts after it)
GLYPH_GAP = 20     # least space between a label and its delete glyph or chevron at 96 DPI
TRASH_PAD = 6      # a click this far left of the delete glyph still deletes (96 DPI); right of it: to the edge

ICON_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")
ICON_ARROWS = {"left": "", "up": "", "right": ""}  # Back, Up, Forward
TEXT_ARROWS = {"left": "←", "up": "↑", "right": "→"}  # fallback (no icon font)
GLYPHS = {"check": ("\ue73e", "\u2713"), "trash": ("\ue74d", "\u00d7"), "sub": ("\ue76b", "\u2039")}  # (icon font:
# CheckMark, Delete, ChevronLeft; else ✓ × ‹)


# keys: e.g. "Ctrl+Alt+" (shown right-aligned, before the arrow); arrow: "left", "up" or "right"; check: None (no
# check column), False, True (ticked); trash: a delete glyph at the right end; sub: the items of its submenu (None =
# separator); grey: greyed (can't be chosen)
Item = namedtuple("Item", "id label keys arrow check trash sub grey", defaults=("", "", None, False, None, False))


class MENUITEMINFOW(Structure):
    _fields_ = [("cbSize", c_uint), ("fMask", c_uint), ("fType", c_uint), ("fState", c_uint), ("wID", c_uint),
                ("hSubMenu", N.H), ("hbmpChecked", N.H), ("hbmpUnchecked", N.H), ("dwItemData", c_size_t),
                ("dwTypeData", c_wchar_p), ("cch", c_uint), ("hbmpItem", N.H)]


class MEASUREITEMSTRUCT(Structure):
    _fields_ = [("CtlType", c_uint), ("CtlID", c_uint), ("itemID", c_uint), ("itemWidth", c_uint),
                ("itemHeight", c_uint), ("itemData", c_size_t)]


class DRAWITEMSTRUCT(Structure):
    _fields_ = [("CtlType", c_uint), ("CtlID", c_uint), ("itemID", c_uint), ("itemAction", c_uint),
                ("itemState", c_uint), ("hwndItem", N.H), ("hDC", N.H), ("rcItem", N.RECT),
                ("itemData", c_size_t)]


_ux = N._load("uxtheme.dll")
_OpenThemeDataForDpi = N._f(_ux, "OpenThemeDataForDpi", N.H, N.H, c_wchar_p, c_uint)
_CloseThemeData = N._f(_ux, "CloseThemeData", c_long, N.H)
_DrawThemeBackground = N._f(_ux, "DrawThemeBackground", c_long, N.H, N.H, ctypes.c_int, ctypes.c_int,
                            POINTER(N.RECT), POINTER(N.RECT))
_GetThemeColor = N._f(_ux, "GetThemeColor", c_long, N.H, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                      POINTER(N.DWORD))
_GetDpiForMonitor = N._f(N._load("shcore.dll"), "GetDpiForMonitor", c_long, N.H, ctypes.c_int,
                         POINTER(c_uint), POINTER(c_uint))
_GetSysColor = N._f(N.user32, "GetSysColor", N.DWORD, ctypes.c_int)
_GetTextFaceW = N._f(N.gdi32, "GetTextFaceW", ctypes.c_int, N.H, ctypes.c_int, c_wchar_p)
_GetTextExtentPoint32W = N._f(N.gdi32, "GetTextExtentPoint32W", N.BOOL, N.H, c_wchar_p, ctypes.c_int,
                              POINTER(N.POINT))
_GetLayout = N._f(N.gdi32, "GetLayout", N.DWORD, N.H)
_SetLayout = N._f(N.gdi32, "SetLayout", N.DWORD, N.H, N.DWORD)
_LPtoDP = N._f(N.gdi32, "LPtoDP", N.BOOL, N.H, POINTER(N.POINT), ctypes.c_int)
_DPtoLP = N._f(N.gdi32, "DPtoLP", N.BOOL, N.H, POINTER(N.POINT), ctypes.c_int)
_ExcludeClipRect = N._f(N.gdi32, "ExcludeClipRect", ctypes.c_int, N.H, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int)
_WindowFromDC = N._f(N.user32, "WindowFromDC", N.H, N.H)
_MapWindowPoints = N._f(N.user32, "MapWindowPoints", ctypes.c_int, N.H, N.H, POINTER(N.RECT), c_uint)
_InsertMenuItemW = N._f(N.user32, "InsertMenuItemW", N.BOOL, N.H, c_uint, N.BOOL, POINTER(MENUITEMINFOW))
_MONITOR_DEFAULTTONEAREST = 2


def dpi_at(pos: tuple[int, int]) -> int:
    # Effective DPI of the monitor at a screen point (96 if unknown).
    x, y = c_uint(96), c_uint(96)
    hmon = N._MonitorFromPoint(N.POINT(*pos), _MONITOR_DEFAULTTONEAREST)
    return x.value if hmon and _GetDpiForMonitor(hmon, 0, byref(x), byref(y)) == 0 else 96


_icon_face: str | None = None


def icon_face() -> str:
    # The first installed icon font, or "" (then plain arrows are used).
    global _icon_face
    if _icon_face is None:
        _icon_face = ""
        dc = G.CreateCompatibleDC(0)
        try:
            for face in ICON_FONTS:
                f = G.CreateFontW(-16, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, face)
                old = G.SelectObject(dc, f)
                buf = ctypes.create_unicode_buffer(64)
                _GetTextFaceW(dc, 64, buf)
                G.SelectObject(dc, old)
                G.DeleteObject(f)
                if buf.value.lower() == face.lower():  # GDI substitutes a missing font silently
                    _icon_face = face
                    break
        finally:
            G.DeleteDC(dc)
    return _icon_face


def arrow_glyph(arrow: str) -> tuple[str, bool]:
    # (character, uses the icon font).
    if icon_face():
        return ICON_ARROWS[arrow], True
    return TEXT_ARROWS[arrow], False


def append_submenu(menu: int, item_id: int, sub: int) -> bool:
    # An owner-drawn item opening `sub`, under an ID of its own (AppendMenu would give it the submenu's handle)
    mii = MENUITEMINFOW(sizeof(MENUITEMINFOW), MIIM_FTYPE | MIIM_ID | MIIM_SUBMENU, MF_OWNERDRAW, 0, item_id, sub)
    return bool(_InsertMenuItemW(menu, 0xFFFFFFFF, True, byref(mii)))  # (by position, past the end: appended)


def build_menu(items: list) -> int:
    # A popup menu of owner-drawn items (None = separator; an item's `sub`: its submenu, destroyed with it)
    menu = G.CreatePopupMenu()
    for it in items:
        if it is None:
            G.AppendMenuW(menu, MF_OWNERDRAW | MF_SEPARATOR, SEPARATOR_ID, None)
        elif it.sub:
            sub = build_menu(it.sub)
            if not append_submenu(menu, it.id, sub):
                G.DestroyMenu(sub)  # (not attached: never destroyed with the menu)
        else:
            G.AppendMenuW(menu, MF_OWNERDRAW | (MF_GRAYED if it.grey else 0), it.id, None)
    return menu


def all_items(items: list) -> list:
    # Every item of a menu and of its submenus (separators left out)
    out = []
    for it in items:
        if it is not None:
            out.append(it)
            out += all_items(it.sub or ())
    return out


class MenuPainter:
    # Measures and draws the owner-drawn items of one popup menu and its submenus (one per show_menu call).

    def __init__(self, hwnd: int, items: list[Item], dpi: int):
        self.items = {it.id: it for it in items}
        self.dpi = dpi
        self.theme = _OpenThemeDataForDpi(hwnd, "MENU", dpi)
        self.font = G.font(FONT_PT, dpi)
        face = icon_face()
        self.icon_font = G.CreateFontW(-int(round(ARROW_PT * dpi / 72.0)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                                       face) if face else 0
        self.glyph_font = G.CreateFontW(-int(round(GLYPH_PT * dpi / 72.0)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0,
                                        face) if face else 0
        self.trash: dict[int, tuple[int, int, int, int]] = {}  # item ID: its delete glyph's screen rect (as drawn)

    def s(self, v: float) -> int:
        return int(round(v * self.dpi / 96.0))

    def close(self) -> None:
        if self.theme:
            _CloseThemeData(self.theme)
            self.theme = 0
        for name in ("icon_font", "glyph_font"):
            if getattr(self, name):
                G.DeleteObject(getattr(self, name))
                setattr(self, name, 0)

    def glyph(self, kind: str) -> tuple[str, int]:
        # (character, font) of "check", "trash" or "sub"
        icon, text = GLYPHS[kind]
        return (icon, self.glyph_font) if self.glyph_font else (text, self.font)

    def trash_at(self, item_id: int, pos) -> bool:
        # Whether screen point `pos` is on that item's delete glyph (as last drawn)
        r = self.trash.get(item_id)
        return bool(r and pos) and r[0] <= pos[0] < r[2] and r[1] <= pos[1] < r[3]

    def _width(self, dc: int, text: str, font: int) -> int:
        if not text:
            return 0
        old = G.SelectObject(dc, font)
        size = N.POINT()
        _GetTextExtentPoint32W(dc, text, len(text), byref(size))
        G.SelectObject(dc, old)
        return size.x

    def _shortcut_width(self, dc: int, it: Item) -> int:
        if not it.keys and not it.arrow:
            return 0
        w = self._width(dc, it.keys, self.font)
        if it.arrow:
            glyph, icon = arrow_glyph(it.arrow)
            w += self.s(2) + self._width(dc, glyph, self.icon_font if icon else self.font)
        return w

    @staticmethod
    def _end(it: Item) -> str:
        # the glyph at the item's right end: "trash", "sub" (its submenu's chevron) or ""
        return "trash" if it.trash else "sub" if it.sub else ""

    # ------------------------------------------------------------ messages

    def measure(self, lp: int) -> bool:
        mis = MEASUREITEMSTRUCT.from_address(lp)
        if mis.CtlType != ODT_MENU:
            return False
        if mis.itemID == SEPARATOR_ID:
            mis.itemWidth, mis.itemHeight = 0, self.s(7)
            return True
        it = self.items.get(mis.itemID)
        if it is None:
            return False
        end = self._end(it)
        dc = G.CreateCompatibleDC(0)
        try:
            label = self._width(dc, it.label, self.font)
            keys = self._shortcut_width(dc, it)
            end_w = self._width(dc, *self.glyph(end)) if end else 0
        finally:
            G.DeleteDC(dc)
        gap = self.s(SHORTCUT_GAP) if keys else 0
        mis.itemWidth = (self.s(TEXT_LEFT) + (self.s(CHECK_W) if it.check is not None else 0) + label + gap + keys
                         + (self.s(GLYPH_GAP) + end_w if end else 0) + self.s(TEXT_RIGHT))
        mis.itemHeight = self.s(ITEM_HEIGHT)
        return True

    def _background(self, dc: int, rc: N.RECT) -> None:
        if self.theme:
            _DrawThemeBackground(self.theme, dc, MENU_POPUPBACKGROUND, 0, byref(rc), None)
        else:
            G.fill_rect(dc, (rc.left, rc.top, rc.right, rc.bottom), _GetSysColor(COLOR_MENU))

    def draw(self, lp: int) -> bool:
        dis = DRAWITEMSTRUCT.from_address(lp)
        if dis.CtlType != ODT_MENU:
            return False
        it = self.items.get(dis.itemID) if dis.itemID != SEPARATOR_ID else None
        if it is None and dis.itemID != SEPARATOR_ID:
            return False
        dc, rc = dis.hDC, dis.rcItem
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w <= 0 or h <= 0:
            return True
        # Drawn left to right into a bitmap of its own, then copied into place. A right-to-left menu's DC is mirrored
        # (TPM_LAYOUTRTL): its place there = where that DC puts the item's last pixel column (its leftmost there,
        # LPtoDP), copied with the mirroring off (never flipped). Nothing about a window is needed: the fade-in
        # paints into a bitmap of the menu, with no window (undoing the mirroring by the window's width drew
        # nothing there: the menu white until each item was hovered). (LAYOUT_BITMAPORIENTATIONPRESERVED instead:
        # one pixel to the left; checked)
        mem = G.CreateCompatibleDC(0)
        bmp, _ = G.create_dib(w, h)
        old = G.SelectObject(mem, bmp)
        try:
            trash_x = self._draw(dis, mem, N.RECT(0, 0, w, h), it)
            layout = _GetLayout(dc)
            at = N.POINT(rc.left, rc.top)
            if layout & LAYOUT_RTL:
                at = N.POINT(rc.right - 1, rc.top)
                _LPtoDP(dc, byref(at), 1)
                _SetLayout(dc, 0)
                _DPtoLP(dc, byref(at), 1)
            try:
                G.BitBlt(dc, at.x, at.y, w, h, mem, 0, 0, G.SRCCOPY)
            finally:
                if layout & LAYOUT_RTL:
                    _SetLayout(dc, layout)
        finally:
            G.SelectObject(mem, old)
            G.DeleteObject(bmp)
            G.DeleteDC(mem)
        if trash_x is not None:
            self._note_trash(dc, it.id, trash_x, rc)
        if it is not None and it.sub:  # (else the system draws its own submenu arrow over it)
            _ExcludeClipRect(dc, rc.left, rc.top, rc.right, rc.bottom)
        return True

    def _note_trash(self, dc: int, item_id: int, x0: int, rc: N.RECT) -> None:
        # The delete glyph's area, x0 (from the item's left as drawn) to the item's right end, in screen coordinates
        # (none without a window: a hover draws it again on the window)
        hwnd = _WindowFromDC(dc)
        if not hwnd:
            return
        r = N.RECT(rc.left, rc.top, rc.right, rc.bottom)
        _MapWindowPoints(hwnd, 0, byref(r), 2)  # (two points: a rect, kept left < right on a mirrored window)
        self.trash[item_id] = (r.left + x0, r.top, r.right, r.bottom)

    def _draw(self, dis, dc: int, rc: N.RECT, it: Item | None) -> int | None:
        # Returns where its delete glyph's area starts (None: it has none)
        trash_x = None
        if it is None:
            self._background(dc, rc)
            y = (rc.top + rc.bottom) // 2
            G.fill_rect(dc, (rc.left + self.s(4), y, rc.right - self.s(4), y + max(1, self.s(1))), LINE_COLOR)
            return trash_x
        hot = bool(dis.itemState & ODS_SELECTED) and not it.grey
        color = N.DWORD(_GetSysColor(COLOR_GRAYTEXT if it.grey else COLOR_MENUTEXT))
        self._background(dc, rc)
        if self.theme:
            _GetThemeColor(self.theme, MENU_POPUPITEM, MPI_DISABLED if it.grey else MPI_NORMAL, TMT_TEXTCOLOR,
                           byref(color))
        if hot:
            with G.Shapes(dc) as sh:
                sh.fill_round((rc.left + self.s(4), rc.top + self.s(1), rc.right - self.s(4), rc.bottom - self.s(1)),
                              self.s(4), HOVER_ARGB)
        flags = G.DT_SINGLELINE | G.DT_VCENTER
        left, right = rc.left + self.s(TEXT_LEFT), rc.right - self.s(TEXT_RIGHT)
        if it.check is not None:
            if it.check:
                glyph, gfont = self.glyph("check")
                G.draw_text(dc, glyph, gfont, (left, rc.top, left + self.s(CHECK_W), rc.bottom), color.value,
                            flags | G.DT_LEFT)
            left += self.s(CHECK_W)
        end = self._end(it)
        if end:
            glyph, gfont = self.glyph(end)
            gw = self._width(dc, glyph, gfont)
            G.draw_text(dc, glyph, gfont, (right - gw, rc.top, right, rc.bottom), color.value, flags | G.DT_LEFT)
            if it.trash:
                trash_x = right - gw - self.s(TRASH_PAD)
            right -= gw + self.s(GLYPH_GAP)
        G.draw_text(dc, it.label, self.font, (left, rc.top, right, rc.bottom), color.value, flags | G.DT_LEFT)
        if it.arrow:
            glyph, icon = arrow_glyph(it.arrow)
            gfont = self.icon_font if icon else self.font
            gw = self._width(dc, glyph, gfont)
            G.draw_text(dc, glyph, gfont, (right - gw, rc.top, right, rc.bottom), color.value, flags | G.DT_LEFT)
            right -= gw + self.s(2)
        if it.keys:
            G.draw_text(dc, it.keys, self.font, (left, rc.top, right, rc.bottom), color.value, flags | G.DT_RIGHT)
        return trash_x
