# Tray "Edit": the Overview's look and moves over the SAVED desktops (layout.json, tray "Save") of the
# displays attached now, on a very dark blue background, titled "Edit Saved Layout". Drag a window onto
# another desktop (any display), drag a card title to swap two desktops or move one to another display,
# "+" adds a desktop, the trash deletes one (its windows join the desktop next to it), a window's
# right-click menu moves it or deletes it from the save, a click on a card makes it the desktop that
# display shows after Load. The Layout picker (under the legend) lists every profile with its saved display
# layouts (user's; each set of displays has its own save in each profile): a pick switches to it (its displays
# are drawn where they were when saved), the bin after a layout deletes it, the bin after a profile deletes the
# profile (both asked first). Under
# it, Allow Resize: a checkbox per saved app (layout.resize_key; one for every display layout): ticked, its
# windows get their saved size back too wherever DisplayDesktop puts a window back (Load, the startup
# put-back, reopened windows, displays back). Every change is written to layout.json at once;
# live windows are not touched (Load puts them there).
from __future__ import annotations

import os

from . import gui as G
from . import native as N
from . import strings as L
from . import tray_menu as TM
from .desktop_manager import MAX_DESKTOPS_PER_MONITOR, DesktopEntry, DesktopManager, MonitorEntry, WindowEntry
from .layout import SHARED_HOSTS, resize_key
from .overview import ACCENT, CAPTION_TEXT, TEXT_DIM, WHITE, Overview, _a, _c, fit

MF_CHECKED = 0x8
ID_ROW = 100  # the picker menu's rows: ID_ROW + i (LayoutEditor._choose_layout's rows[i])

# Very dark blue instead of the Overview's near-black (no mixing up the two)
BG = (8, 14, 38)
CARD_BG = (17, 27, 60)
CARD_BORDER = (40, 56, 102)
CHIP_BG = (26, 39, 80)
CHIP_HOVER = (38, 55, 108)
CHIP_BORDER = (54, 74, 130)
SCREEN_BG = (10, 18, 46)      # a tile's display outline
SCREEN_EDGE = (70, 92, 150)
WINDOW_FILL = (48, 86, 160)   # where the window is on its display

_PLACE = ("Display", "Desktop", "WorkLeft", "WorkTop", "Left", "Top", "Right", "Bottom")


class ResizeChip:
    # One app's Allow Resize checkbox (content coordinates)
    __slots__ = ("rect", "key", "label", "exe")

    def __init__(self, rect: tuple, key: tuple, label: str, exe: str):
        self.rect, self.key, self.label, self.exe = rect, key, label, exe


class SavedDesktops:
    # The saved desktops being edited, with the calls the Overview makes on a DesktopManager.
    # Windows: keys 1..n (WindowEntry.handle); each change is written at once (write_saved)

    def __init__(self, mgr: DesktopManager, saved):
        self._mgr = mgr
        self.real = mgr  # (the editor's Layout picker reads other saved layouts through it)
        self.resize = set(mgr.resize_apps())  # Allow Resize: apps (layout.resize_key) given their saved size
        self._load(saved)

    def _load(self, saved) -> None:
        self.setup = saved.setup  # the display setup edited (layout.setup_key)
        self.profile = getattr(saved, "profile", None)  # whose save (None: the profile in use)
        self.attached = saved.attached  # its displays are the ones attached now
        self.monitors = list(saved.monitors)  # SavedMonitor: device ordinal name work, in screen order
        self.shift = saved.shift
        self._by_device = {m.device: m for m in self.monitors}
        self._by_name = {m.name: m for m in self.monitors}
        self.entries: dict[int, object] = {}
        self.place: dict[int, dict] = {}  # key -> its (edited) _PLACE fields
        self.removed: list = []  # entries deleted, written by the next _commit
        self.desks: dict[str, list[list[int]]] = {m.name: [] for m in self.monitors}
        self.showing = {k: v for k, v in saved.showing.items() if k in self._by_name}
        ordered = sorted((e for e in saved.entries if e.Display in self._by_name), key=lambda e: e.Order)
        for key, e in enumerate(ordered, start=1):
            self.entries[key] = e
            self.place[key] = {k: getattr(e, k) for k in _PLACE}
            d = self.desks[e.Display]
            i = min(max(0, e.Desktop), MAX_DESKTOPS_PER_MONITOR - 1)
            while len(d) <= i:
                d.append([])
            d[i].append(key)
        for name, d in self.desks.items():
            while len(d) <= self.showing.get(name, 0):
                d.append([])

    def count(self) -> int:
        return len(self.entries)

    # ---- what the Overview shows

    def get_layout(self) -> list[MonitorEntry]:
        result, number = [], 0
        for m in self.monitors:
            desktops = []
            shown = self.showing.get(m.name, 0)
            for i, keys in enumerate(self.desks[m.name]):
                number += 1
                desktops.append(DesktopEntry(i, number, i == shown, [WindowEntry(k, self.label(k)) for k in keys]))
            result.append(MonitorEntry(m.device, m.ordinal, desktops, m.name))
        return result

    def label(self, key: int) -> str:
        # No titles are saved (only a hash): the program's name; a Store app's name from its saved app id
        # (shortcut.app_name; unknown to Windows now: its package name; saved before ids were: "Store app")
        e = self.entries[key]
        exe = os.path.basename(e.Exe)
        if exe.lower() in SHARED_HOSTS:
            if not e.App:
                return L.t("ed.storeApp")
            from .shortcut import app_name
            return app_name(e.App) or e.App.split("!")[0].rsplit("_", 1)[0].split(".")[-1] or L.t("ed.storeApp")
        return os.path.splitext(exe)[0] or e.Class

    def exe(self, key: int) -> str:
        return self.entries[key].Exe

    def apps(self) -> list[tuple[tuple, str, str]]:
        # The saved apps of this layout, once each, by name: (resize_key, name as on its tiles, program)
        seen = {}
        for k, e in self.entries.items():
            rk = resize_key(e.Exe, e.TitleHash)
            if rk not in seen:
                seen[rk] = (rk, self.label(k), e.Exe)
        return sorted(seen.values(), key=lambda a: (a[1].lower(), a[0]))

    def allows_resize(self, key: tuple) -> bool:
        return key in self.resize

    def set_resize(self, key: tuple, on: bool) -> bool:
        # Allow Resize ticked or unticked: written at once; on failure the user is told and what is on
        # disk shown again
        if self._mgr.set_resize(key, on) == 0:
            self.resize = set(self._mgr.resize_apps())
            return True
        G.message_box(L.t("ed.writeFailed"), G.MB_OK | G.MB_ICONWARNING)
        self.resize = set(self._mgr.resize_apps())
        return False

    def where(self, key: int):
        # (work area of its display, the window's normal rect in screen coordinates, maximized)
        p = self.place[key]
        m = self._by_name.get(p["Display"])
        if m is None:
            return None
        work = m.work
        dx, dy = work[0] - p["WorkLeft"] + self.shift[0], work[1] - p["WorkTop"] + self.shift[1]
        rect = (p["Left"] + dx, p["Top"] + dy, p["Right"] + dx, p["Bottom"] + dy)
        return work, rect, self.entries[key].ShowCmd == N.SW_SHOWMAXIMIZED

    # ---- changes (the Overview's calls), each written at once

    def _name(self, device: str) -> str | None:
        m = self._by_device.get(device)
        return m.name if m is not None else None

    def _move_place(self, key: int, name: str) -> None:
        # Onto another display: same relative position, same size (as a live move)
        p = self.place[key]
        if p["Display"] == name:
            return
        got = self.where(key)
        dst = self._by_name[name].work
        if got is not None:
            work, rect, _ = got
            l, t, r, b = DesktopManager._fit(rect, work, dst)
            sx, sy = self.shift
            p.update(Left=l - sx, Top=t - sy, Right=r - sx, Bottom=b - sy)
        p.update(Display=name, WorkLeft=dst[0], WorkTop=dst[1])

    def _find(self, key: int):
        for name, d in self.desks.items():
            for i, keys in enumerate(d):
                if key in keys:
                    return name, i
        return None, None

    def move_window_to_desktop(self, key: int, device: str, local: int) -> None:
        name, i = self._find(key)
        dst = self._name(device)
        if name is None or dst is None or not 0 <= local < len(self.desks[dst]) or (name, i) == (dst, local):
            return
        self.desks[name][i].remove(key)
        self.desks[dst][local].append(key)
        self._move_place(key, dst)
        self._commit()

    def swap_desktops(self, device: str, a: int, b: int) -> None:
        name = self._name(device)
        d = self.desks.get(name) if name else None
        if d is None or a == b or not (0 <= a < len(d) and 0 <= b < len(d)):
            return
        d[a], d[b] = d[b], d[a]
        shown = self.showing.get(name, 0)
        if shown in (a, b):  # the shown desktop moves with its windows
            self.showing[name] = b if shown == a else a
        self._commit()

    def move_desktop_to_monitor(self, device: str, local: int, dst_device: str) -> None:
        name, dst = self._name(device), self._name(dst_device)
        if name is None or dst is None or name == dst or not 0 <= local < len(self.desks[name]):
            return
        if len(self.desks[dst]) >= MAX_DESKTOPS_PER_MONITOR:
            return
        keys = self.desks[name].pop(local)
        if not self.desks[name]:
            self.desks[name].append([])  # (a display keeps one desktop)
        self._removed(name, local)
        self.desks[dst].append(keys)
        for k in keys:
            self._move_place(k, dst)
        self._commit()

    def create_desktop_and_switch(self, device: str) -> None:
        # The "+": a new empty desktop (nothing to switch: the saved layout only)
        name = self._name(device)
        if name is not None and len(self.desks[name]) < MAX_DESKTOPS_PER_MONITOR:
            self.desks[name].append([])

    def delete_desktop(self, device: str, local: int) -> None:
        name = self._name(device)
        d = self.desks.get(name) if name else None
        if d is None or len(d) < 2 or not 0 <= local < len(d):
            return
        keys = d.pop(local)
        d[local - 1 if local > 0 else 0].extend(keys)  # its windows join the left one (right for the first)
        self._removed(name, local)
        self._commit()

    def delete_window(self, key: int) -> None:
        # The window's menu "Delete": it leaves the save (Load no longer places that window)
        name, i = self._find(key)
        if name is None:
            return
        self.desks[name][i].remove(key)
        self.removed.append(self.entries.pop(key))
        del self.place[key]
        self._commit()

    def _removed(self, name: str, local: int) -> None:
        shown = self.showing.get(name, 0)
        if shown > local or shown >= len(self.desks[name]):
            self.showing[name] = max(0, shown - 1)

    def set_shown(self, device: str, local: int) -> None:
        name = self._name(device)
        if name is not None and 0 <= local < len(self.desks[name]) and self.showing.get(name, 0) != local:
            self.showing[name] = local
            self._commit()

    def _commit(self) -> bool:
        # Writes what changed; on failure the save as it is on disk is shown again and the user told
        fields = {}
        for name, d in self.desks.items():
            for i, keys in enumerate(d):
                for k in keys:
                    p = self.place[k]
                    p["Desktop"] = i
                    e = self.entries[k]
                    f = {key: v for key, v in p.items() if getattr(e, key) != v}
                    if f:
                        fields[e] = f
        removed, self.removed = self.removed, []
        result = self._mgr.write_saved(fields, dict(self.showing), removed, self.setup, self.profile)
        if result == 0:
            return True
        G.message_box(L.t("ed.writeFailed"), G.MB_OK | G.MB_ICONWARNING)
        again = self._mgr.saved_layout(self.setup, self.profile)
        if not isinstance(again, int):
            self._load(again)
        return False


class LayoutEditor(Overview):
    _open: "LayoutEditor | None" = None
    CLASS_NAME = "DisplayDesktop.Editor"
    TITLE, LEGEND, ACTIVE = "ed.title", "ed.legend", "ed.shown"
    MENU_ACTIVE = "ed.menu.shownSuffix"
    TIP_WINDOW, TIP_HEADER, TIP_ADD, TIP_TRASH = "ed.tip.window", "ov.tip.header", "ed.tip.add", "ov.tip.trash"
    CAN_GOTO = False
    CAN_DELETE = True
    HOVER_KINDS = Overview.HOVER_KINDS + ("picker", "resize")
    _picker: tuple | None = None  # the Layout picker's rect (content coordinates) once laid out
    _resize_label: tuple | None = None  # "Allow Resize:" (content coordinates), None without saved apps
    _chips: tuple = ()  # ResizeChip per saved app
    _menu_painter = None  # (the picker's menu while it is open: tray_menu.MenuPainter)
    BG_COLOR, CARD_COLOR, CARD_EDGE = BG, CARD_BG, CARD_BORDER
    CHIP_COLOR, CHIP_HOVER_COLOR, CHIP_EDGE = CHIP_BG, CHIP_HOVER, CHIP_BORDER

    @classmethod
    def open(cls, mgr: DesktopManager) -> int:
        # Opens it (an open one comes to the front): 0, or why the saved desktops can't be read (< 0)
        if cls._open is not None:
            G.SetForegroundWindow(cls._open.hwnd)
            return 0
        scr = N.pick_screen(N.screens(), N.cursor_pos())
        if scr is None:
            return 0  # no display reported right now (Windows is reconfiguring them)
        saved = mgr.saved_layout()
        if isinstance(saved, int):
            return saved
        cls(SavedDesktops(mgr, saved), scr)
        return 0

    @classmethod
    def close_open(cls) -> None:
        if cls._open is not None:
            cls._open.close()

    def _focus_back(self, restore: bool) -> None:
        pass  # (it never takes the focus for a full-screen window: Overview.toggle's focus_leaving only)

    def _focus_minimized(self) -> bool:
        return False

    def _notice(self) -> str:
        return "" if self._mgr.count() or not self._mgr.attached else L.t("ed.nothing")

    # ---- the Layout picker: which saved display layout is edited

    @staticmethod
    def layout_name(setup: tuple, attached: bool) -> str:
        # its displays by name ("A + B"), the one attached now marked
        names = " + ".join(setup) if setup else L.t("ed.noDisplays")
        return L.f("ed.layoutNow", names) if attached else names

    @staticmethod
    def profile_label(profile: str) -> str:
        return profile or L.t("menu.profileDefault")

    def _shown_profile(self) -> str:
        # the profile whose layout is shown ("": Default)
        md = self._mgr
        return md.real.profile if md.profile is None else md.profile

    def _picker_text(self) -> str:
        # (the layout shown: its profile, its displays in screen order, as the rows below)
        md = self._mgr
        names = tuple(m.name for m in md.monitors) if len(md.monitors) == len(md.setup) else md.setup
        return L.f("ed.layout", f"{self.profile_label(self._shown_profile())}:  "
                                f"{self.layout_name(names, md.attached)}")

    def _top_extra(self, hdc, x0: int, y: int, max_w: int) -> int:
        s = self.s
        tw, th = G.measure_text(hdc, self._picker_text(), self.font(10, bold=True))
        self._picker = (x0 + s(4), y, min(tw + s(28), max_w - s(4)), th + s(12))
        y += th + s(12) + s(12)
        return self._layout_chips(hdc, x0, y, max_w)

    def _layout_chips(self, hdc, x0: int, y: int, max_w: int) -> int:
        # Allow Resize: "Allow Resize:" then a checkbox chip per saved app, wrapping onto more lines
        s = self.s
        apps = self._mgr.apps()
        self._resize_label, self._chips = None, ()
        if not apps:
            return y
        f = self.font(9.5)
        lw, lh = G.measure_text(hdc, L.t("ed.resize"), self.font(9.5, bold=True))
        ch = max(lh, s(16)) + s(10)
        self._resize_label = (x0 + s(4), y, lw, ch)
        left = x0 + s(4) + lw + s(10)
        cx, chips = left, []
        for key, label, exe in apps:
            tw, _ = G.measure_text(hdc, label, f)
            icon_w = s(16) + s(6) if self._exe_icon(exe) else 0  # (no icon: no gap)
            cw = min(s(8) + s(14) + s(6) + icon_w + tw + s(10), max_w - (left - x0))
            if cx + cw > x0 + max_w and cx > left:
                cx, y = left, y + ch + s(6)
            chips.append(ResizeChip((cx, y, cw, ch), key, label, exe))
            cx += cw + s(8)
        self._chips = tuple(chips)
        return y + ch + s(12)

    def _paint_extra(self, dc: int, sc: int) -> None:
        if self._picker is None:
            return
        s = self.s
        x, y, w, h = self._picker
        y -= sc
        with G.Shapes(dc) as sh:
            sh.fill_round((x, y, x + w, y + h), s(4), _a(CHIP_HOVER if self._hover is self else CHIP_BG))
            sh.draw_round((x, y, x + w, y + h), s(4), _a(CHIP_BORDER), s(1))
        G.draw_text(dc, self._picker_text(), self.font(10, bold=True), (x + s(10), y, x + w - s(4), y + h),
                    _c(CAPTION_TEXT), G.DT_LEFT | G.DT_VCENTER | G.DT_SINGLELINE | G.DT_END_ELLIPSIS)
        if self._resize_label is not None:
            lx, ly, lw, lh = self._resize_label
            G.draw_text(dc, L.t("ed.resize"), self.font(9.5, bold=True), (lx, ly - sc, lx + lw, ly - sc + lh),
                        _c(CAPTION_TEXT), G.DT_LEFT | G.DT_VCENTER | G.DT_SINGLELINE)
        for chip in self._chips:
            self._paint_chip(dc, chip, sc)

    def _paint_chip(self, dc: int, chip: ResizeChip, sc: int) -> None:
        # [checkbox] icon name: ticked = accent box with a white check mark
        s = self.s
        x, y, w, h = chip.rect
        y -= sc
        on = self._mgr.allows_resize(chip.key)
        bs = s(14)
        bx, by = x + s(8), y + (h - bs) // 2
        with G.Shapes(dc) as sh:
            sh.fill_round((x, y, x + w, y + h), s(4), _a(CHIP_HOVER if self._hover is chip else CHIP_BG))
            sh.draw_round((x, y, x + w, y + h), s(4), _a(ACCENT if self._hover is chip else CHIP_BORDER), s(1))
            if on:
                sh.fill_round((bx, by, bx + bs, by + bs), s(3), _a(ACCENT))
                sh.draw_lines(((bx + bs * 0.22, by + bs * 0.52), (bx + bs * 0.42, by + bs * 0.72),
                               (bx + bs * 0.78, by + bs * 0.30)), _a(WHITE), s(1.8))
            else:
                sh.draw_round((bx, by, bx + bs, by + bs), s(3), _a(TEXT_DIM), s(1.2))
        tx = bx + bs + s(6)
        icon = self._exe_icon(chip.exe)
        if icon:
            G.DrawIconEx(dc, tx, y + (h - s(16)) // 2, icon, s(16), s(16), 0, 0, 3)
            tx += s(16) + s(6)
        G.draw_text(dc, chip.label, self.font(9.5), (tx, y, x + w - s(6), y + h), _c(CAPTION_TEXT),
                    G.DT_LEFT | G.DT_VCENTER | G.DT_SINGLELINE | G.DT_END_ELLIPSIS)

    def _extra_tips(self, r) -> list:
        tip = L.t("ed.tip.resize")
        return [(r(c.rect), c.label + "\n" + tip) for c in self._chips]

    def hit(self, x: int, y: int):
        p = self._picker
        if p is not None and p[0] <= x < p[0] + p[2] and p[1] <= y + self._scroll < p[1] + p[3]:
            return ("picker", self)
        for c in self._chips:
            cx, cy, cw, ch = c.rect
            if cx <= x < cx + cw and cy <= y + self._scroll < cy + ch:
                return ("resize", c)
        return super().hit(x, y)

    def picker_rows(self) -> tuple[list, list]:
        # The picker menu (user's: every layout and profile): (its items for tray_menu, rows: (profile, setup or
        # None for the profile's own row)). Each profile (Default first, the others A-Z; the one in use marked)
        # with a bin unless Default, then its layouts indented (the check column), the one shown ticked, each with
        # a bin; a line between profiles
        real = self._mgr.real
        in_use, now = real.profile, real.attached_setup
        shown = (self._shown_profile(), self._mgr.setup)
        items, rows = [], []
        for profile, setups in real.saved_profiles():
            if items:
                items.append(None)
            label = self.profile_label(profile)
            rows.append((profile, None))
            items.append(TM.Item(ID_ROW + len(rows) - 1, L.f("ed.inUse", label) if profile == in_use else label,
                                 trash=bool(profile)))
            for setup in setups:
                rows.append((profile, setup))
                items.append(TM.Item(ID_ROW + len(rows) - 1, self.layout_name(setup, setup == now),
                                     check=(profile, setup) == shown, trash=True))
        return items, rows

    def _choose_layout(self) -> None:
        # The picker's menu (picker_rows): a layout picked is read and shown for editing; a profile's row: its
        # first layout; a bin (where the click was: tray_menu's trash_at) deletes that layout or profile, asked first
        items, rows = self.picker_rows()
        x, y, _, h = self._picker
        sx, sy = G.client_to_screen(self.hwnd, x, y + h - self._scroll)
        painter = self._menu_painter = TM.MenuPainter(self.hwnd, TM.all_items(items), TM.dpi_at((sx, sy)))
        menu = 0
        self._acting = True  # the menu must not close the editor
        try:
            menu = TM.build_menu(items)
            chosen = G.TrackPopupMenu(menu, G.TPM_RETURNCMD | G.TPM_RIGHTBUTTON, sx, sy, 0, self.hwnd, None)
            trash = chosen >= ID_ROW and painter.trash_at(chosen, N.cursor_pos())
        finally:
            self._acting = False
            if menu:
                G.DestroyMenu(menu)
            painter.close()
            self._menu_painter = None
        if not ID_ROW <= chosen < ID_ROW + len(rows):
            return
        profile, setup = rows[chosen - ID_ROW]
        if trash:
            self._delete(profile, setup)
            return
        if setup is None:
            setups = next((s for p, s in self._mgr.real.saved_profiles() if p == profile), [])
            if not setups:
                return
            setup = setups[0]
        self.show_layout(profile, setup)

    def show_layout(self, profile: str, setup: tuple) -> bool:
        # A profile's saved layout of a display setup shown for editing; whether it is
        real = self._mgr.real
        if (profile, setup) == (self._shown_profile(), self._mgr.setup):
            return True
        saved = real.saved_layout(setup, None if profile == real.profile else profile)
        if isinstance(saved, int):
            G.message_box(L.t("ed.readFailed"), G.MB_OK | G.MB_ICONWARNING)
            return False
        self._mgr = SavedDesktops(real, saved)
        self._scroll = 0
        self._build()
        return True

    def _ask(self, text: str) -> bool:
        # Yes/No, No the default; the editor stays open meanwhile
        self._acting = True
        try:
            return G.message_box(text, G.MB_YESNO | G.MB_ICONQUESTION | G.MB_DEFBUTTON2) == G.IDYES
        finally:
            self._acting = False

    def _delete(self, profile: str, setup: tuple | None) -> None:
        # A bin in the picker menu: that layout (setup) of the profile, or (None) the profile itself, deleted
        # after a Yes; the layout shown gone: the profile in use's of the displays attached now shown instead
        real = self._mgr.real
        label = self.profile_label(profile)
        if setup is None:
            text = L.f("prof.deleteConfirm", label) + (L.t("prof.deleteInUse") if profile == real.profile else "")
        else:
            text = L.f("ed.deleteLayout", self.layout_name(setup, setup == real.attached_setup), label)
        if not self._ask(text):
            return
        shown, in_use = self._shown_profile(), real.profile
        result = real.delete_profile(profile) if setup is None else \
            real.delete_layout(setup, None if profile == real.profile else profile)
        if result < 0:
            G.message_box(L.t("ed.deleteFailed"), G.MB_OK | G.MB_ICONWARNING)
            return
        if shown == profile and (setup is None or setup == self._mgr.setup):
            saved = real.saved_layout()
            if not isinstance(saved, int):
                self._mgr = SavedDesktops(real, saved)
                self._scroll = 0
        elif real.profile != in_use:
            # (the profile in use changed: the layout shown is read again; its entries are the save in use's now)
            saved = real.saved_layout(self._mgr.setup, shown)
            if not isinstance(saved, int):
                self._mgr = SavedDesktops(real, saved)
        self._build()

    def on_message(self, msg, wp, lp):
        if msg in (TM.WM_MEASUREITEM, TM.WM_DRAWITEM) and self._menu_painter is not None:
            p = self._menu_painter
            return 1 if (p.measure(lp) if msg == TM.WM_MEASUREITEM else p.draw(lp)) else None
        return super().on_message(msg, wp, lp)

    def _layout_tile(self, win: WindowEntry, b):
        # (no live preview: these are saved places, not windows)
        from .overview import Tile
        s = self.s
        return Tile(win, b, (b[0] + s(4), b[1] + s(4), b[2] - s(8), max(1, b[3] - s(8) - s(22))))

    def _icon(self, key: int) -> int:
        return self._exe_icon(self._mgr.exe(key))

    def _exe_icon(self, exe: str) -> int:
        exe = exe.lower()
        if exe not in self._icons:
            self._icons[exe] = N.exe_small_icon(exe)
        return self._icons[exe]

    def _clicked(self, kind: str, item) -> None:
        if kind == "card":
            self.act(lambda: self._mgr.set_shown(item.mon.device, item.desk.local_index))
        elif kind == "more":
            self.act(lambda: self._mgr.set_shown(item.device, item.local))
        elif kind in ("add", "trash"):
            super()._clicked(kind, item)
        elif kind == "picker":
            self._choose_layout()
        elif kind == "resize":
            md = self._mgr
            self.act(lambda: md.set_resize(item.key, not md.allows_resize(item.key)))
        # (a window: nothing to go to)

    def _paint_tile_content(self, dc: int, t, sc: int) -> None:
        # Its display as an outline with the window's saved place in it, the program's icon on top
        s = self.s
        tx, ty, tw, th = t.rect
        ty -= sc
        px, py, pw, ph = t.preview
        py -= sc
        icon = self._icon(t.win.handle)
        got = self._mgr.where(t.win.handle)
        cx, cy = px + pw // 2, py + ph // 2
        if got is not None:
            work, rect, maxed = got
            ww, wh = max(1, work[2] - work[0]), max(1, work[3] - work[1])
            bx, by, bw, bh = fit(ww, wh, (px + s(4), py + s(2), pw - s(8), ph - s(4)))
            if maxed:
                rect = work
            l = bx + (max(work[0], min(rect[0], work[2])) - work[0]) * bw // ww
            r = bx + (max(work[0], min(rect[2], work[2])) - work[0]) * bw // ww
            u = by + (max(work[1], min(rect[1], work[3])) - work[1]) * bh // wh
            d = by + (max(work[1], min(rect[3], work[3])) - work[1]) * bh // wh
            r, d = max(r, l + s(6)), max(d, u + s(6))
            with G.Shapes(dc) as sh:
                sh.fill_round((bx, by, bx + bw, by + bh), s(3), _a(SCREEN_BG))
                sh.draw_round((bx, by, bx + bw, by + bh), s(3), _a(SCREEN_EDGE), s(1))
                sh.fill_round((l, u, r, d), s(2), _a(WINDOW_FILL))
                sh.draw_round((l, u, r, d), s(2), _a(ACCENT), s(1.5))
            cx, cy = (l + r) // 2, (u + d) // 2
        if icon:
            size = min(s(32), pw, ph)
            G.DrawIconEx(dc, cx - size // 2, cy - size // 2, icon, size, size, 0, 0, 3)
        x, y = tx + s(6), ty + th - s(22)
        if icon:
            G.DrawIconEx(dc, x, y + s(3), icon, s(16), s(16), 0, 0, 3)
            x += s(20)
        G.draw_text(dc, t.win.title, self.font(8.8), (x, y, tx + tw - s(4), y + s(22)), _c(CAPTION_TEXT),
                    G.DT_LEFT | G.DT_VCENTER | G.DT_SINGLELINE | G.DT_END_ELLIPSIS)
