# Tray "Edit": the Overview's look and moves over the SAVED desktops (layout.json, tray "Save") of the
# displays attached now, on a very dark blue background, titled "Edit Saved Layout". Drag a window onto
# another desktop (any display), drag a card title to swap two desktops or move one to another display,
# "+" adds a desktop, the trash deletes one (its windows join the desktop next to it), a click on a card
# makes it the desktop that display shows after Load. Every change is written to layout.json at once;
# live windows are not touched (Load puts them there).
from __future__ import annotations

import os

from . import gui as G
from . import native as N
from . import strings as L
from .desktop_manager import MAX_DESKTOPS_PER_MONITOR, DesktopEntry, DesktopManager, MonitorEntry, WindowEntry
from .layout import SHARED_HOSTS
from .overview import ACCENT, CAPTION_TEXT, Overview, _a, _c, fit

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


class SavedDesktops:
    # The saved desktops being edited, with the calls the Overview makes on a DesktopManager.
    # Windows: keys 1..n (WindowEntry.handle); each change is written at once (write_saved)

    def __init__(self, mgr: DesktopManager, saved):
        self._mgr = mgr
        self._load(saved)

    def _load(self, saved) -> None:
        self.monitors = list(saved.monitors)  # SavedMonitor: device ordinal name work, in screen order
        self.shift = saved.shift
        self._by_device = {m.device: m for m in self.monitors}
        self._by_name = {m.name: m for m in self.monitors}
        self.entries: dict[int, object] = {}
        self.place: dict[int, dict] = {}  # key -> its (edited) _PLACE fields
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
            result.append(MonitorEntry(m.device, m.ordinal, desktops))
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
        # Onto another display: same relative position, size kept where it fits (as a live move)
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
        result = self._mgr.write_saved(fields, dict(self.showing))
        if result == 0:
            return True
        G.message_box(L.t("ed.writeFailed"), G.MB_OK | G.MB_ICONWARNING)
        again = self._mgr.saved_layout()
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

    def _notice(self) -> str:
        return "" if self._mgr.count() else L.t("ed.nothing")

    def _layout_tile(self, win: WindowEntry, b):
        # (no live preview: these are saved places, not windows)
        from .overview import Tile
        s = self.s
        return Tile(win, b, (b[0] + s(4), b[1] + s(4), b[2] - s(8), max(1, b[3] - s(8) - s(22))))

    def _icon(self, key: int) -> int:
        exe = self._mgr.exe(key).lower()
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
