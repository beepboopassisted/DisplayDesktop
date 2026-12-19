# The saved desktops (layout.json): which monitor, desktop and position every window was on,
# and which desktop each monitor was showing. Saved only when the user chooses "Save"
# in the tray menu (save) or erased by "Clear Desktops" (clear); nothing is recorded automatically.
# Used to put windows back when they open again (also after a restart). The desktop each monitor
# showed last is remembered separately, automatically (last_shown.py, showing.json).
#
# PROFILES (tray menu, the item above Load; profiles.py): independent saves, each like the whole save before
# them. The file's own "Setups" = the default profile ("Default"); "Profiles": [{"Name", "Setups"}] the others,
# in the order made; "Profile": the one in use (none: the default). Memory holds the profile in use's save
# parsed (Save, Load, Edit and Clear work on it as before) and every other profile's "Setups" as read
# (`_stash`, written back as it is). Allow Resize ("Resize") is one list for every profile.
#
# HWNDs change when an app or Windows restarts, so windows are matched by program and window class,
# by count: the program's first window goes to the first one's place, the second to the second's,
# whatever their titles (Order: when each window first appeared). Store apps all share one program:
# they are counted per title, kept only as a hash (titles can contain private text).
# Positions are kept in the window's own DPI coordinates (see native.in_window_dpi_context).
from __future__ import annotations

import functools
import json
import os
import time
from collections import namedtuple

from . import native as N
from . import paths
from .paths import LAYOUT_FILE, is_int, write_json

try:  # Python's built-in SHA-256 (not hashlib's OpenSSL: its DLL costs ~0.5 MB and is slower on titles)
    from _sha256 import sha256 as _sha256
except ImportError:  # (3.12+: _sha2)
    try:
        from _sha2 import sha256 as _sha256
    except ImportError:
        from hashlib import sha256 as _sha256

# Programs whose windows belong to many different apps: every Store app's window (Calculator,
# Settings, Photos...) is an ApplicationFrameWindow of ApplicationFrameHost.exe. The title (the app's
# name) is what tells those apps apart: their windows are counted per title too.
SHARED_HOSTS = frozenset({"applicationframehost.exe"})
NOT_READ_YET = -2  # WindowLayout.save: the save there can't be read right now (not written)
NOT_READABLE = -3  # ... and not because it is in use (a cloud file not available, no read right)
LOCKED = -4        # ... because it is encrypted (Encrypt Settings) and no known key opens it
CHANGED = -5       # write_edit: the save was read again meanwhile (the edit is of entries no longer there)
NO_PROFILE = -6    # use_profile / delete_profile: no profile of that name (the save was read again meanwhile)
BAD_NAME = -7      # create_profile: the name can't be a profile's (profiles.name_problem)
TOO_MANY = -8      # create_profile: there are MAX_PROFILES already
MAX_PROFILES = 10  # profiles besides the default one (user's rule: 10 at most)
# (user's) NEVER OFF SCREEN: a window DisplayDesktop places (apply: the startup restore, Load, a reopened window, a
# display back; DesktopManager._keep_on after it) that would hang off the screen, past every display's edge, is moved
# (never resized) into its display's work area as far as it fits; one bigger than it goes to its top-left (title bar
# on screen). Windows 11's invisible resize border lets a window flush with a screen edge hang over by 7 px at 96 DPI
# on its sides and bottom: up to EDGE_SLACK px at 96 DPI (scaled to the window's DPI) doesn't count
EDGE_SLACK = 8

_FIELDS = ("Exe", "Class", "TitleHash", "Display", "Desktop", "WorkLeft", "WorkTop", "ShowCmd",
           "Left", "Top", "Right", "Bottom", "Order", "App")
# App: a packaged app window's app id (a Store app's (SHARED_HOSTS): tray "Edit" shows that app's name; Load starts a
# packaged app by it), written only when set


def resize_key(exe: str, title_hash_: str) -> tuple:
    # An app as Allow Resize (tray Edit) knows it: its program (exe_key; Store apps, SHARED_HOSTS: with their title
    # hash, as matching counts them), whatever its window class and display layout
    exe = exe_key(exe)
    return (exe, title_hash_ if os.path.basename(exe) in SHARED_HOSTS else "")


@functools.lru_cache(maxsize=1024)
def exe_key(exe: str) -> str:
    # A program as matching knows it: its path lowercased. A packaged app's (under WindowsApps) package folder without
    # its version and processor (Name_Version_Arch_ResourceId_PublisherId -> Name_PublisherId): an update moves the
    # app to a new folder (packaged browsers, terminals) and its saved windows must still match
    low = exe.lower()
    i = low.find("\\windowsapps\\")
    if i < 0:
        return low
    i += 13
    j = low.find("\\", i)
    parts = low[i:j].split("_") if j > i else ()
    if len(parts) != 5 or not parts[0] or not parts[4]:
        return low
    return low[:i] + parts[0] + "_" + parts[4] + low[j:]


_HEX = frozenset("0123456789abcdefABCDEF")


def _guid_at(s: str, i: int) -> bool:
    # s[i:i + 36] is a GUID (8-4-4-4-12 hex digits)
    for k in range(36):
        c = s[i + k]
        if (c != "-") if k in (8, 13, 18, 23) else (c not in _HEX):
            return False
    return True


@functools.lru_cache(maxsize=1024)
def class_key(cls: str) -> str:
    # A window class as matching knows it, without what frameworks change from run to run: a GUID (WPF's
    # HwndWrapper[App;;<GUID>]: a new one for every window; Avalonia), a load address
    # (ATL:<address>), handles (MFC's Afx:<instance>:<style>:<cursor>:<brush>:<icon>)
    if cls.startswith(("Afx:", "ATL:")):
        return cls[:4]
    if len(cls) < 36 or "-" not in cls:
        return cls
    out, i, n = [], 0, len(cls)
    while i < n:
        if i + 36 <= n and cls[i + 8] == "-" and _guid_at(cls, i):
            i += 36
        else:
            out.append(cls[i])
            i += 1
    return "".join(out)


def setup_key(names) -> tuple:
    # A display setup: the names of the displays attached, sorted (each setup keeps its own places).
    return tuple(sorted({n for n in names if n}))


def read_setups(data: dict) -> list[tuple[tuple, dict]]:
    # The setups of a file: (setup, its object) for each {"Displays": [...], ...}; odd ones skipped.
    out = []
    for s in data.get("Setups") or []:
        if isinstance(s, dict) and isinstance(s.get("Displays"), list):
            out.append((setup_key(str(n) for n in s["Displays"] if isinstance(n, str)), s))
    return out


def read_profiles(data: dict) -> tuple[list[str], dict[str, list]]:
    # The profiles of a layout.json ("Profiles": [{"Name", "Setups"}]): their names in the file's order and
    # name -> its "Setups"; odd ones (no name that can be shown, a name used twice) skipped
    listed = data.get("Profiles")
    if not isinstance(listed, list) or not listed:
        return [], {}
    from . import profiles  # (only for a file with profiles: unicodedata)
    names, setups, keys = [], {}, set()
    for p in listed:
        if not isinstance(p, dict) or not isinstance(p.get("Name"), str):
            continue
        name = profiles.clean(p["Name"])
        key = profiles.name_key(name)
        if not profiles.usable(name) or key in keys:
            continue
        keys.add(key)
        names.append(name)
        s = p.get("Setups")
        setups[name] = s if isinstance(s, list) else []
    return names, setups


def clean_name(name: str) -> str:
    from . import profiles
    return profiles.clean(name)


def parse_setups(setups) -> tuple[list[tuple["Entry", dict]], dict, dict]:
    # One profile's "Setups": ([(entry, its object)], {setup: {display: desktop shown}}, {setup: (work areas,
    # shift)}); a bad window raises ValueError (the file is damaged)
    pairs, showing, works = [], {}, {}
    for setup, s in read_setups({"Setups": setups}):
        pairs += [(Entry.from_json(e, setup), e) for e in s.get("Windows") or []]
        shown = {str(k): int(v) for k, v in (s.get("Showing") or {}).items() if is_int(v)}
        if shown:
            showing[setup] = shown
        work = s.get("Work")
        if isinstance(work, dict):
            rects = {str(k): tuple(v) for k, v in work.items()
                     if isinstance(v, list) and len(v) == 4 and all(is_int(n) for n in v)}
            shift = s.get("Shift")
            shift = tuple(shift) if isinstance(shift, list) and len(shift) == 2 and all(
                is_int(n) for n in shift) else (0, 0)
            if rects:
                works[setup] = (rects, shift)
    return pairs, showing, works

class Entry:
    # One saved window. Identity semantics: two entries with equal data are still different windows.
    # Display: the display's name (unique in its setup); Desktop: desktop index on that display
    # (0-based); WorkLeft/WorkTop: top-left of the display's work area when saved; Order: when its window
    # first appeared (order_of; only compared between windows of one program); Setup: the display setup
    # it belongs to (setup_key; not a field: the file groups entries by setup).
    __slots__ = _FIELDS + ("Setup",)

    def __init__(self, Exe: str = "", Class: str = "", TitleHash: str = "", Display: str = "",  # noqa: N803
                 Desktop: int = 0, WorkLeft: int = 0, WorkTop: int = 0, ShowCmd: int = 0, Left: int = 0,  # noqa: N803
                 Top: int = 0, Right: int = 0, Bottom: int = 0, Order: int = 0, App: str = "",  # noqa: N803
                 Setup: tuple = ()):
        self.Exe, self.Class, self.TitleHash, self.Display = Exe, Class, TitleHash, Display
        self.Desktop, self.WorkLeft, self.WorkTop, self.ShowCmd = Desktop, WorkLeft, WorkTop, ShowCmd
        self.Left, self.Top, self.Right, self.Bottom = Left, Top, Right, Bottom
        self.Order = Order
        self.App = App
        self.Setup = Setup

    def __repr__(self) -> str:
        return "Entry(" + ", ".join(f"{k}={getattr(self, k)!r}" for k in self.__slots__) + ")"

    def to_json(self) -> dict:
        d = {k: getattr(self, k) for k in _FIELDS}
        if not self.App:
            del d["App"]  # (every window but a Store app's: the file as before)
        return d

    @staticmethod
    def from_json(d: dict, setup: tuple = ()) -> "Entry":
        e = Entry(Setup=setup)
        for k in _FIELDS:
            if k in d and d[k] is not None:
                v = d[k]
                default = getattr(e, k)
                if isinstance(default, int) and not is_int(v):
                    raise ValueError(f"bad {k}")
                if isinstance(default, str) and not isinstance(v, str):
                    raise ValueError(f"bad {k}")
                setattr(e, k, v)
        return e


Place = namedtuple("Place", "window display device desktop")  # a window to save: where it is now


EXE_CACHE_MAX = 1024  # program paths kept per (window, process)


@functools.lru_cache(maxsize=1024)  # titles repeat on every 2 s record (room for many open windows' titles)
def edge_slack(h: int, win) -> int:
    # EDGE_SLACK in the window's own coordinates (its DPI)
    return (EDGE_SLACK * win.window_dpi(h) + 95) // 96


def on_screen(rect, work, screens, slack: int) -> tuple[int, int, int, int]:
    # NEVER OFF SCREEN: `rect` (screen coordinates) as it is while all of it, less `slack` on its sides and bottom, is
    # on the displays (`screens`' bounds: behind a taskbar counts); else moved into `work` as far as it fits (its
    # sides and bottom up to `slack` over), its size kept
    l, t, r, b = rect
    sl, sr, sb = l + slack, r - slack, b - slack
    if sr > sl and sb > t and sum(max(0, min(sr, x2) - max(sl, x1)) * max(0, min(sb, y2) - max(t, y1))
                                  for x1, y1, x2, y2 in {s.bounds for s in screens}) >= (sr - sl) * (sb - t):
        return l, t, r, b
    width, height = r - l, b - t
    lo = work[0] - slack
    x = min(max(l, lo), max(lo, work[2] + slack - width))
    y = min(max(t, work[1]), max(work[1], work[3] + slack - height))
    return x, y, x + width, y + height


def workspace_shift(h: int, win, screens) -> tuple[int, int]:
    # A window's placement (Get/SetWindowPlacement) is in workspace coordinates unless it is a tool window: screen
    # coordinates measured from the top-left of the main display's work area, which is not the screen origin when
    # something is docked at the main display's top or left. Returns what to add to a placement for screen
    # coordinates (`screens` read in the same DPI context as the placement)
    if win.get_exstyle(h) & N.WS_EX_TOOLWINDOW:
        return 0, 0
    main = next((s for s in screens if s.primary), None)
    return (main.work[0], main.work[1]) if main is not None else (0, 0)


def title_hash(title: str) -> str:
    # First 12 bytes of SHA-256 of the UTF-8 title, as uppercase hex (same as the C# version).
    return _sha256(title.encode("utf-8", "surrogatepass")).hexdigest()[:24].upper()


ORDER_MAX = 1024  # windows whose first sight is kept (closed ones dropped past this)
# (window, its process) -> when DisplayDesktop first saw it (a counter: the spawn order). With the
# process: a handle used again by another window never inherits the old one's number
_order: dict[tuple[int, int], int] = {}
_next_order = [1]


def order_of(h: int, win) -> int:
    # When the window first appeared, as a count (shared by the saved desktops and the last known
    # places): the first window of a program goes back to the place of the first one recorded, etc.
    key = (h, win.get_pid(h))
    o = _order.get(key)
    if o is None:
        if len(_order) >= ORDER_MAX:
            for k in [k for k in _order if not win.is_window(k[0])]:
                del _order[k]
        o = _order[key] = _next_order[0]
        _next_order[0] += 1
    return o


def number_new(windows, win) -> None:
    # Windows seen for the first time together, oldest first (reverse z-order): numbered by their
    # process's start (an app started earlier opened its windows earlier), then in that order, so a
    # window first noticed by a record (not by a placement) keeps the order it opened in. Windows has
    # no creation time for a window: among one process's windows open before DisplayDesktop started,
    # z-order is the best guess.
    new = [h for h in windows if (h, win.get_pid(h)) not in _order]
    if len(new) > 1:
        started: dict[int, int] = {}
        for h in new:
            pid = win.get_pid(h)
            if pid not in started:
                started[pid] = win.process_started(pid) or 0
        new.sort(key=lambda h: started[win.get_pid(h)])  # (stable: one process's keep their order)
    for h in new:
        order_of(h, win)


def seed_order(h: int, order: int, win) -> None:
    # The same window as a recorded one (same boot, same handle and process: DisplayDesktop alone
    # restarted): it keeps that record's number, and windows seen later count after it.
    key = (h, win.get_pid(h))
    if key not in _order and isinstance(order, int) and order > 0:
        _order[key] = order
        _next_order[0] = max(_next_order[0], order + 1)


def group_setups(entries, row) -> dict:
    # Setup -> {"Displays": [...], "Windows": [row(e), ...]}, in the entries' order.
    setups: dict[tuple, dict] = {}
    for e in entries:
        setups.setdefault(e.Setup, {"Displays": list(e.Setup), "Windows": []})["Windows"].append(row(e))
    return setups


class WindowLayout:
    FILE_NAME = LAYOUT_FILE

    def __init__(self, directory: str, win=N):
        self._win = win
        self._file = os.path.join(directory, self.FILE_NAME)
        self._exe_cache: dict[tuple[int, int], str] = {}  # (window, pid) -> program path
        self._entries: list[Entry] = []  # every setup's (Entry.Setup)
        self._showing: dict[tuple, dict[str, int]] = {}  # setup -> display name -> desktop shown
        # setup -> ({display name: its work area (l, t, r, b) when saved}, the main display's work-area
        # top-left then): Edit draws a saved layout whose displays aren't attached ("Work", "Shift")
        self._works: dict[tuple, tuple[dict[str, tuple], tuple[int, int]]] = {}
        # display setups Clear Desktops emptied whose file write is still owed (clear): a read meanwhile
        # (the file was held or offline) gets them dropped again; emptied once written
        self._cleared: set[tuple] = set()
        # Allow Resize (tray Edit): the apps (resize_key) whose windows get their saved size back too, in
        # every display setup ("Resize"; every other window keeps its own size)
        self._resize: frozenset[tuple] = frozenset()
        self._profile = ""  # the profile in use ("": the default one, the file's own "Setups")
        self._profiles: list[str] = []  # every other profile's name, in the file's order
        self._stash: dict[str, list] = {}  # name ("": the default) -> its "Setups" as read, for each one not in use
        self._setup: tuple = ()  # the display setup attached now (use_setup)
        self._names: dict[str, str] = {}  # device -> display name, in that setup
        self._bound: dict[int, Entry] = {}  # live window -> its entry (of the setup in use)
        # id(entry) -> (entry, window, pid) of the windows Save saved (still open: each goes back to its own place on
        # Load, however it was dragged; the entry is held so its id can't be another's)
        self._saved_by: dict[int, tuple] = {}
        self._load_file()

    def relocate(self, directory: str) -> None:
        # The data folder moved: read and write the file there from now on (WindowPlaces too,
        # through FILE_NAME).
        self._file = os.path.join(directory, self.FILE_NAME)
        self._unread = False  # (the old folder's file no longer matters)
        self._locked = False  # (nor what its last read found)

    def adopt_file(self, theirs_chosen: bool = False) -> None:
        # After a move: the new folder's saved desktops are used when it has them (the user chose
        # that folder's data; when ours were copied there, they are the same and nothing changes).
        # Otherwise the saved desktops still known are written there (the old folder could not be
        # read), and so is a Save or Clear not written yet, unless the user chose that folder's own
        # data (`theirs_chosen`). layout.json is otherwise only written by Save, Edit, Clear and the profile submenu.
        self._unread = False  # (another folder: what memory holds is this run's own)
        if getattr(self, "_dirty", False) and not theirs_chosen:
            self._dirty = not self._write()  # (an unwritten Clear must not come back from the copy)
            return
        self._dirty = False
        if not os.path.exists(self._file):
            if theirs_chosen:
                # that folder's data has no saved desktops: none (the old save is not carried over)
                self._forget_all()
                self._bound.clear()
                self._loaded({}, [])
            elif self._entries or self._showing or self._resize or self._profiles:
                self._dirty = not self._write()  # (a failed write is made again by flush)
            return
        mine = json.dumps(self._data(), sort_keys=True)
        try:
            theirs = json.dumps(paths.read_json(self._file), sort_keys=True)
        except (OSError, ValueError):
            theirs = None
        if theirs != mine:
            self._bound.clear()  # (entries of another save: windows are matched afresh on Load)
            self._load_file()
            if self._unread and theirs_chosen:
                # its own save, not readable yet: not ours either (read later, by retry_read)
                self._forget_all()
                self._loaded({}, [])

    def _forget_all(self) -> None:
        # nothing saved: no windows, shown desktops, work areas, Allow Resize ticks nor profiles
        self._entries, self._showing, self._works, self._resize = [], {}, {}, frozenset()
        self._profile, self._profiles, self._stash = "", [], {}

    def _load_file(self) -> None:
        # Reads the file. One that can't be read now (held, or its folder offline: then it looks
        # missing) leaves memory as it is and `_unread` set: nothing is written over it until it is
        # read (retry_read). Only a file missing from a folder that is there means "nothing saved".
        self._locked = False  # (the last read decides: set again below if it fails so)
        try:
            if not os.path.exists(self._file):
                # (the folder gone from a drive that answers: nothing saved, a write makes it again;
                # only an offline drive or share means "can't read now")
                folder = os.path.dirname(self._file)
                self._unread = not os.path.isdir(folder) and paths.offline(folder)
                self._held_since, self._held = None, False  # (not "in use": not there)
                return
            data = paths.read_json(self._file)
            names, stash = read_profiles(data)  # (places.json has none)
            chosen = data.get("Profile")
            chosen = clean_name(chosen) if names and isinstance(chosen, str) else ""
            if chosen in stash:  # (a profile in use: the default one's save is kept as read)
                own, stash[""] = stash.pop(chosen), data.get("Setups") if isinstance(data.get("Setups"), list) else []
            else:
                own, chosen = data.get("Setups"), ""
            pairs, showing, works = parse_setups(own)
            for other in stash.values():
                parse_setups(other)  # (a bad window in any profile: the file is damaged, as one in the default's)
            resize = set()
            listed = data.get("Resize")
            for r in listed if isinstance(listed, list) else ():
                if isinstance(r, dict) and isinstance(r.get("Exe"), str) and r["Exe"]:
                    th = r.get("TitleHash")
                    resize.add(resize_key(r["Exe"], th if isinstance(th, str) else ""))
            self._entries, self._showing, self._works = [e for e, _ in pairs], showing, works
            self._resize = frozenset(resize)
            self._profile, self._profiles, self._stash = chosen, names, stash
            if self._cleared:
                self._drop_cleared()  # (a Clear not written yet: what it emptied stays empty)
            self._unread = False
            self._held_since = None
            self._loaded(data, pairs)
        except OSError as exc:
            self._unread = paths.unreadable(self._file, exc)
            # In use (a retry may work) only while refused for less than HELD_REFUSED_S: open() gives
            # the same PermissionError for a file held and one with no read right
            now = time.monotonic()
            from . import crypto
            self._locked = isinstance(exc, crypto.Locked)  # (encrypted: the key is needed)
            if not isinstance(exc, PermissionError):
                self._held_since = None
                self._held = False
            else:
                self._held_since = getattr(self, "_held_since", None) or now
                self._held = now - self._held_since < paths.HELD_REFUSED_S
        except Exception:  # noqa: BLE001 - damaged: nothing saved
            self._unread = False
            self._forget_all()
            self._loaded({}, [])

    def _loaded(self, data: dict, pairs: list[tuple[Entry, dict]]) -> None:
        # Hook for subclasses: the file was read (data) or could not be ({}).
        pass

    # ---- queries

    def showing_desktop(self, display: str) -> int | None:
        # The desktop index the display was showing when saved (in the setup in use), if any.
        return self._showing.get(self._setup, {}).get(display)

    def use_setup(self, setup: tuple, names: dict[str, str]) -> None:
        # The displays attached now (setup_key; `names`: device -> display name): matching,
        # saving and recording use that setup's places only; every other setup's stay as they are.
        self._names = dict(names)
        if setup != self._setup:
            self._setup = setup
            self._bound.clear()  # (entries of another setup)

    def is_bound(self, h: int) -> bool:
        return h in self._bound

    def bound_entry(self, h: int) -> Entry | None:
        return self._bound.get(h)

    def bound_entries(self) -> list[Entry]:
        # the entries open windows took (Load: the others' programs may start)
        return list(self._bound.values())

    def unbind(self, h: int) -> None:
        # The window is gone (closed, or hidden by its own app): its entry stays saved,
        # free to be matched by the next window that opens with the same identity.
        self._bound.pop(h, None)

    def unbind_all(self) -> None:
        # Every entry can be matched afresh (tray "Load").
        self._bound.clear()

    def _exe_of(self, h: int) -> str:
        # The window's program path. A window's process never changes, so it is read once per
        # (window, pid) instead of opening the process on every record.
        key = (h, self._win.get_pid(h))
        exe = self._exe_cache.get(key)
        if exe is None:
            exe = self._win.get_exe_path(h)
            if exe:  # not cached when it could not be read: try again next time
                if len(self._exe_cache) >= EXE_CACHE_MAX:  # (closed windows' entries go now and then)
                    # (only closed windows' entries: a busy desktop never asks every window's program again)
                    w = self._win
                    self._exe_cache = {k: v for k, v in self._exe_cache.items() if w.is_window(k[0])}
                    if len(self._exe_cache) >= EXE_CACHE_MAX:
                        self._exe_cache.clear()  # (that many windows open at once: start over)
                self._exe_cache[key] = exe
        return exe

    # ---- matching

    def _app_key(self, exe: str, cls: str, title_hash_: str) -> tuple:
        # What windows are counted by: program and class (exe_key, class_key: the same across app updates and runs;
        # Store apps, SHARED_HOSTS: their title too).
        exe, cls = exe_key(exe), class_key(cls)
        return (exe, cls, title_hash_) if os.path.basename(exe) in SHARED_HOSTS else (exe, cls)

    def app_key_of(self, h: int) -> tuple:
        # The app key (_app_key) of an open window.
        w = self._win
        return self._app_key(self._exe_of(h), w.get_class(h), title_hash(w.get_title(h)))

    def assign(self, windows: list[int]) -> list[tuple[int, Entry]]:
        # Matches newly seen windows to free entries of the same program and class by count, never
        # by title: the program's first window (in the order they first appeared, order_of) takes the
        # free place recorded first (Order), the second the next, and so on. A window with no place
        # left (more windows than places) is not matched: it stays where Windows opened it. Store apps
        # (SHARED_HOSTS: one program for all of them) are counted per title (the app's name).
        # First the very windows Save saved, still open (same handle and process): each its own place. A window closed and
        # opened again since is the newest, and by count alone it swapped places with the others (windows already on their
        # right display and desktop popped elsewhere on Load)
        w = self._win
        number_new(reversed(windows), w)  # (first seen together: the one lowest in z-order is the oldest)
        bound = {id(e) for e in self._bound.values()}
        free: dict[tuple, list[Entry]] = {}
        for e in self._candidates():
            if id(e) not in bound:
                free.setdefault(self._app_key(e.Exe, e.Class, e.TitleHash), []).append(e)
        for places in free.values():
            places.sort(key=lambda e: e.Order)  # (stable: equal ones keep the file's order)
        new: dict[tuple, list[int]] = {}
        for h in windows:
            if h in self._bound:
                continue
            key = self.app_key_of(h)
            if key in free:
                new.setdefault(key, []).append(h)
        result = []
        saved_by = self._saved_by
        for key, hs in new.items():
            hs.sort(key=lambda h: order_of(h, w))
            places = free[key]
            if saved_by:
                # the very window Save saved in a place (same handle and process): that place
                mine = {(v[1], v[2]): e for e in places for v in (saved_by.get(id(e)),) if v and v[0] is e}
                for h in hs:
                    e = mine.pop((h, w.get_pid(h)), None) if mine else None
                    if e is not None:
                        self._bound[h] = e
                        result.append((h, e))
                if result:
                    taken = {id(e) for _, e in result}
                    hs = [h for h in hs if h not in self._bound]
                    places = [e for e in places if id(e) not in taken]
            for h, e in zip(hs, places):
                self._bound[h] = e
                result.append((h, e))
        return result

    def _candidates(self) -> list[Entry]:
        # Entries a newly seen window may be matched to: the setup in use's.
        setup = self._setup
        return [e for e in self._entries if e.Setup == setup]

    def _entry_for(self, p: Place) -> Entry | None:
        # An entry for where the window is now (None if its placement cannot be read).
        w = self._win
        with w.in_window_dpi_context(p.window):
            wp = w.get_placement(p.window)
            work = w.get_work_area(p.device)
        if wp is None or not work or work == (0, 0, 0, 0) or not p.display:
            return None
        r = wp.rcNormalPosition
        title = w.get_title(p.window)
        exe = self._exe_of(p.window)
        # (a packaged app's window (Store apps, packaged programs): its app id, so Edit can name a Store app and Load
        # can start it (a packaged program can't start by its file); read on Save only)
        app = w.window_app_id(p.window)
        return Entry(Exe=exe, Class=w.get_class(p.window),
                     TitleHash=title_hash(title), Display=p.display, Setup=self._setup,
                     Desktop=p.desktop, WorkLeft=work[0], WorkTop=work[1], ShowCmd=wp.showCmd,
                     Left=r.left, Top=r.top, Right=r.right, Bottom=r.bottom, Order=order_of(p.window, w),
                     App=app or "")

    # ---- saving (manual only)

    def save(self, windows: list[Place], showing: dict[str, int], works: dict | None = None,
             shift: tuple = (0, 0)) -> int:
        # Tray "Save": replaces the save of the display setup in use with where the given windows
        # are now and which desktop each display shows, and writes layout.json. Other setups' saves are
        # kept. Returns the number of windows saved, -1 if layout.json could not be written, or
        # NOT_READ_YET while the save there can't be read (writing would drop the other setups' saves:
        # try again shortly).
        problem = self.read_problem()
        if problem:
            return problem
        setup = self._setup
        mine, bound = self._entries_for(windows)
        entries = [e for e in self._entries if e.Setup != setup] + mine
        new_showing = {k: v for k, v in self._showing.items() if k != setup}
        if showing:
            new_showing[setup] = dict(showing)
        new_works = {k: v for k, v in self._works.items() if k != setup}
        if works:  # (each display's work area now: Edit draws this layout while other displays are attached)
            new_works[setup] = ({k: tuple(v) for k, v in works.items()}, tuple(shift))
        if not write_json(self._file, self._data(entries, new_showing, new_works)):
            return -1  # not written: the last real save stays what Load uses
        self._entries, self._bound, self._showing, self._works = entries, bound, new_showing, new_works
        self._saved_by = {id(e): (e, h, self._win.get_pid(h)) for h, e in bound.items()}
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return len(mine)

    def _entries_for(self, windows: list[Place]) -> tuple[list[Entry], dict[int, Entry]]:
        # Entries for where the given windows are now (the setup in use), and window -> its entry
        entries, bound = [], {}
        for p in windows:
            e = self._entry_for(p)
            if e is not None:
                entries.append(e)
                bound[p.window] = e
        return entries, bound

    # ---- profiles (the tray menu's profile submenu)

    @property
    def profile(self) -> str:
        # the profile in use ("": the default one)
        return self._profile

    def profile_names(self) -> list[str]:
        # every profile but the default one, in the order made
        return list(self._profiles)

    def _own_setups(self) -> list:
        # the profile in use's "Setups", as written
        return self._data()["Setups"] if not self._profile else \
            next(p["Setups"] for p in self._data()["Profiles"] if p["Name"] == self._profile)

    def use_profile(self, name: str) -> int:
        # A profile clicked: `name` ("": the default one) becomes the profile in use (its save is what Load, Edit and
        # Save use), written to layout.json at once; memory changes only once written. 0, -1 not written, NO_PROFILE,
        # read_problem's codes
        problem = self.read_problem()
        if problem:
            return problem
        if name == self._profile:
            return 0
        if name not in self._stash:
            return NO_PROFILE
        try:
            pairs, showing, works = parse_setups(self._stash[name])
        except ValueError:
            return NOT_READABLE  # (checked when read: never expected)
        stash = {k: v for k, v in self._stash.items() if k != name}
        stash[self._profile] = self._own_setups()
        entries = [e for e, _ in pairs]
        if not write_json(self._file, self._data(entries, showing, works, profile=name, stash=stash)):
            return -1
        self._entries, self._showing, self._works = entries, showing, works
        self._profile, self._stash = name, stash
        self._bound.clear()  # (entries of another save: windows are matched afresh on Load)
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return 0

    def create_profile(self, name: str, windows: list[Place], showing: dict[str, int], works: dict | None = None,
                       shift: tuple = (0, 0)) -> int:
        # Add Profile: a new profile named `name` holding where the given windows are now (as Save, for the
        # displays attached now), the profile in use from now on; written at once, memory changed only once
        # written. Returns the number of windows saved, -1 not written, BAD_NAME, TOO_MANY or read_problem's codes
        problem = self.read_problem()
        if problem:
            return problem
        from . import profiles
        if profiles.name_problem(name, self._profiles):
            return BAD_NAME
        if len(self._profiles) >= MAX_PROFILES:
            return TOO_MANY
        name = profiles.clean(name)
        setup = self._setup
        entries, bound = self._entries_for(windows)
        new_showing = {setup: dict(showing)} if showing else {}
        new_works = {setup: ({k: tuple(v) for k, v in works.items()}, tuple(shift))} if works else {}
        stash = dict(self._stash)
        stash[self._profile] = self._own_setups()
        names = self._profiles + [name]
        if not write_json(self._file, self._data(entries, new_showing, new_works, profile=name, profiles=names,
                                                 stash=stash)):
            return -1
        self._entries, self._bound, self._showing, self._works = entries, bound, new_showing, new_works
        self._saved_by = {id(e): (e, h, self._win.get_pid(h)) for h, e in bound.items()}  # (as Save: Load keeps them)
        self._profile, self._profiles, self._stash = name, names, stash
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return len(entries)

    def delete_profile(self, name: str) -> int:
        # A profile's delete glyph: the profile and its save go, written at once. The one in use: the default profile is
        # used from then on (its save, nothing loaded). 0, -1 not written, NO_PROFILE, read_problem's codes
        problem = self.read_problem()
        if problem:
            return problem
        if not name or name not in self._profiles:
            return NO_PROFILE
        names = [n for n in self._profiles if n != name]
        if name != self._profile:
            stash = {k: v for k, v in self._stash.items() if k != name}
            if not write_json(self._file, self._data(profiles=names, stash=stash)):
                return -1
            self._profiles, self._stash = names, stash
        else:
            try:
                pairs, showing, works = parse_setups(self._stash.get("", []))
            except ValueError:
                return NOT_READABLE  # (checked when read: never expected)
            stash = {k: v for k, v in self._stash.items() if k}
            entries = [e for e, _ in pairs]
            if not write_json(self._file, self._data(entries, showing, works, profile="", profiles=names,
                                                     stash=stash)):
                return -1
            self._entries, self._showing, self._works = entries, showing, works
            self._profile, self._profiles, self._stash = "", names, stash
            self._bound.clear()
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return 0

    def saved(self, setup: tuple | None = None, profile: str | None = None) -> tuple[list[Entry], dict[str, int]]:
        # A display setup's saved windows and shown desktops (tray "Edit"; None: the one in use), of `profile`
        # (None: the one in use)
        setup = self._setup if setup is None else setup
        entries, showing, _ = self._save_of(profile)
        return [e for e in entries if e.Setup == setup], dict(showing.get(setup, {}))

    def _save_of(self, profile: str | None) -> tuple[list[Entry], dict, dict]:
        # (entries, showing, works) of a profile's save (None or the one in use: memory's). Another's is parsed
        # from what is kept for it once and kept with it (`_parsed`: dropped when that changes), so Edit's entries
        # stay the same objects from one write to the next
        if profile is None or profile == self._profile:
            return self._entries, self._showing, self._works
        raw = self._stash.get(profile)
        if raw is None:
            return [], {}, {}
        got = getattr(self, "_parsed", {}).get(profile)
        if got is None or got[0] is not raw:
            try:
                pairs, showing, works = parse_setups(raw)
            except ValueError:
                pairs, showing, works = [], {}, {}  # (checked when read: never expected)
            got = (raw, [e for e, _ in pairs], showing, works)
            self._parsed = {**getattr(self, "_parsed", {}), profile: got}
        return got[1], got[2], got[3]

    def profile_setups(self, profile: str | None = None) -> list[tuple]:
        # every display setup a profile's save holds (None: the one in use; setups())
        entries, showing, _ = self._save_of(profile)
        out = list(dict.fromkeys(e.Setup for e in entries))
        return out + [k for k in showing if k not in out]

    def _write_other(self, profile: str, entries: list[Entry], showing: dict, works: dict) -> bool:
        # another profile's save, changed in Edit, written; kept (and its parse) only once written
        raw = self._setups_json(entries, showing, works)
        stash = dict(self._stash)
        stash[profile] = raw
        if not write_json(self._file, self._data(stash=stash)):
            return False
        self._stash = stash
        self._parsed = {**getattr(self, "_parsed", {}), profile: (raw, entries, showing, works)}
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return True

    def delete_layout(self, setup: tuple, profile: str | None = None) -> int:
        # Edit's pulldown, a layout's bin: that display setup's save (windows, shown desktops, work areas) deleted
        # from a profile's save (None: the one in use), written at once; memory changes only once written. 0, -1
        # not written, NO_PROFILE, read_problem's codes
        problem = self.read_problem()
        if problem:
            return problem
        if profile is not None and profile != self._profile and profile not in self._stash:
            return NO_PROFILE
        entries, showing, works = self._save_of(profile)
        kept = [e for e in entries if e.Setup != setup]
        new_showing = {k: v for k, v in showing.items() if k != setup}
        new_works = {k: v for k, v in works.items() if k != setup}
        if profile is None or profile == self._profile:
            if not write_json(self._file, self._data(kept, new_showing, new_works)):
                return -1
            self._entries, self._showing, self._works = kept, new_showing, new_works
            self._bound = {h: e for h, e in self._bound.items() if e.Setup != setup}
            self._cleared.clear()
            self._dirty = False
            return 0
        return 0 if self._write_other(profile, kept, new_showing, new_works) else -1

    @property
    def current_setup(self) -> tuple:
        # the display setup in use (use_setup)
        return self._setup

    def setups(self) -> list[tuple]:
        # Every display setup with a save (windows or shown desktops), in the file's order (Edit's Layout list)
        out = list(dict.fromkeys(e.Setup for e in self._entries))
        out += [k for k in self._showing if k not in out]
        return out

    def work_of(self, setup: tuple, profile: str | None = None):
        # ({display name: work area when saved}, main work-area top-left then), or None (saved before 1.2.1); of
        # `profile` (None: the one in use)
        return self._save_of(profile)[2].get(setup)

    def resizes(self, e: Entry) -> bool:
        # Allow Resize: the entry's app gets its saved size back when its window is put there (apply)
        return bool(self._resize) and resize_key(e.Exe, e.TitleHash) in self._resize

    def resize_apps(self) -> frozenset:
        return self._resize

    def set_resize(self, key: tuple, on: bool) -> int:
        # Tray Edit's Allow Resize of an app (resize_key), written to layout.json at once; memory changes
        # only once written. 0 = written (or nothing to change); -1 not written; read_problem's codes
        problem = self.read_problem()
        if problem:
            return problem
        new = self._resize | {key} if on else self._resize - {key}
        if new == self._resize:
            return 0
        if not write_json(self._file, self._data(resize=new)):
            return -1
        self._resize = new
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return 0

    def write_edit(self, fields: dict, showing: dict[str, int], removed=(), setup: tuple | None = None,
                   profile: str | None = None) -> int:
        # Tray "Edit": `fields` = {entry of the setup in use: {field: new value}}, the setup's shown
        # desktops and `removed` (entries deleted from the save); written to layout.json, other setups
        # kept. Only once written are the entries changed, in place (windows bound to them stay bound),
        # and the removed ones dropped (their windows unbound). 0 = written; -1 not written;
        # read_problem's codes; CHANGED when an entry is no longer in the save (read again meanwhile).
        # `setup`: the display setup edited (None: the one in use); `profile`: whose save (None: the one in use;
        # another's: Edit's pulldown lists every profile's layouts)
        problem = self.read_problem()
        if problem:
            return problem
        setup = self._setup if setup is None else setup
        if profile is not None and profile != self._profile:
            return self._edit_other(profile, fields, showing, removed, setup)
        mine = {e for e in self._entries if e.Setup == setup}
        removed = set(removed)
        if any(e not in mine for e in fields) or any(e not in mine for e in removed):
            return CHANGED
        entries = []
        for e in self._entries:
            if e in removed:
                continue
            f = fields.get(e)
            if f:
                c = Entry(Setup=e.Setup, **{k: getattr(e, k) for k in _FIELDS})
                for k, v in f.items():
                    if k in _FIELDS:
                        setattr(c, k, v)
                e = c
            entries.append(e)
        new_showing = {k: v for k, v in self._showing.items() if k != setup}
        if showing:
            new_showing[setup] = dict(showing)
        if not write_json(self._file, self._data(entries, new_showing)):
            return -1
        for e, f in fields.items():
            for k, v in f.items():
                if k in _FIELDS:
                    setattr(e, k, v)
        if removed:
            self._entries = [e for e in self._entries if e not in removed]
            self._bound = {h: e for h, e in self._bound.items() if e not in removed}
        self._showing = new_showing
        self._cleared.clear()  # (an owed Clear is in this write too)
        self._dirty = False
        return 0

    def _edit_other(self, profile: str, fields: dict, showing: dict[str, int], removed, setup: tuple) -> int:
        # write_edit for a profile not in use: its parsed save edited the same way (entries changed in place once
        # written)
        if profile not in self._stash:
            return NO_PROFILE
        entries, old_showing, works = self._save_of(profile)
        mine = {e for e in entries if e.Setup == setup}
        removed = set(removed)
        if any(e not in mine for e in fields) or any(e not in mine for e in removed):
            return CHANGED
        changed = []
        for e in entries:
            if e in removed:
                continue
            f = fields.get(e)
            if f:
                c = Entry(Setup=e.Setup, **{k: getattr(e, k) for k in _FIELDS})
                for k, v in f.items():
                    if k in _FIELDS:
                        setattr(c, k, v)
                e = c
            changed.append(e)
        new_showing = {k: v for k, v in old_showing.items() if k != setup}
        if showing:
            new_showing[setup] = dict(showing)
        raw = self._setups_json(changed, new_showing, works)
        stash = dict(self._stash)
        stash[profile] = raw
        if not write_json(self._file, self._data(stash=stash)):
            return -1
        for e, f in fields.items():
            for k, v in f.items():
                if k in _FIELDS:
                    setattr(e, k, v)
        kept = [e for e in entries if e not in removed]
        self._stash = stash
        self._parsed = {**getattr(self, "_parsed", {}), profile: (raw, kept, new_showing, works)}
        self._cleared.clear()
        self._dirty = False
        return 0

    def clear(self, every_setup: bool = False) -> None:
        # Tray "Clear Desktops": forgets the saved windows and shown desktops of the display setup in use
        # only (the displays attached now), in the profile in use; every other save is kept. `every_setup`
        # (Clear All): every setup's of every profile, the profiles too (the file is replaced, read or not). A
        # file not read yet (held,
        # offline) is never written over (it holds the other setups' saves): it is read first, and what
        # this Clear emptied is dropped from what it holds. Not written now: a later sync writes it
        # (flush): the cleared save must not come back.
        if every_setup:
            # (Allow Resize and the profiles too: nothing of the saves is left)
            self._forget_all()
            self._cleared.clear()
            self._unread = False  # (everything goes: whatever the file holds is replaced)
        else:
            self._cleared.add(self._setup)
            self._drop_cleared()
        self._bound.clear()
        self._dirty = not self._write()

    def _drop_cleared(self) -> None:
        cleared = self._cleared
        self._entries = [e for e in self._entries if e.Setup not in cleared]
        self._showing = {k: v for k, v in self._showing.items() if k not in cleared}
        self._works = {k: v for k, v in self._works.items() if k not in cleared}

    def flush(self) -> None:
        # A Clear whose write failed is written again (every sync) until it is; a file that could
        # not be read is read again.
        if getattr(self, "_dirty", False):
            if not paths.write_due(self._file):
                return  # (held by another program a moment ago: tried again in READ_RETRY_S)
            self._dirty = not self._write()  # (_write reads a file not read yet first)
        elif self._unread:
            self.retry_read(throttled=True)

    def retry_read(self, throttled: bool = False) -> bool:
        # The file was there but could not be read (held, a cloud file not available yet, its
        # folder offline): read again, never while the folder is paused, and `throttled` (from the
        # sync timer) at most every paths.READ_RETRY_S. Until it is read nothing overwrites it.
        # Returns whether it is read now.
        if self._unread:
            due = paths.retry_due(self._file) if throttled else not paths.paused(os.path.dirname(self._file))
            if due:
                self._load_file()
        return not self._unread

    def read_problem(self) -> int:
        # Before Save / Load: 0 when the save there is read (read again now if it wasn't), else -1
        # (its folder offline), NOT_READ_YET (in use: try again shortly) or NOT_READABLE (it can't be
        # read: a retry won't help by itself).
        folder = os.path.dirname(self._file)
        if self._unread and not paths.offline(folder):
            self._load_file()  # (asked for by the user: read now, also while paused for a refused write)
        if not self._unread:
            return 0
        if paths.offline(folder):
            return -1
        if getattr(self, "_locked", False):
            return LOCKED
        return NOT_READ_YET if getattr(self, "_held", True) else NOT_READABLE

    def _write(self) -> bool:
        if self._unread and not self.retry_read(throttled=True):
            return False  # never written over a file not read yet: it would erase what it holds
        if not write_json(self._file, self._data()):
            return False
        self._cleared.clear()  # (written: a later read is the truth again)
        return True

    @staticmethod
    def _setups_json(entries: list[Entry], showing: dict, works: dict) -> list:
        # one save's "Setups" (the profile in use's, or another's edited in Edit)
        setups = group_setups(entries, Entry.to_json)
        for key, shown in showing.items():
            setups.setdefault(key, {"Displays": list(key), "Windows": []})["Showing"] = shown
        for key, (rects, shift) in works.items():
            if key in setups:  # (a setup whose save is gone takes its work areas with it)
                setups[key]["Work"] = {k: list(v) for k, v in rects.items()}
                setups[key]["Shift"] = list(shift)
        return list(setups.values())

    def _data(self, entries: list[Entry] | None = None, showing: dict | None = None, works: dict | None = None,
              resize: frozenset | None = None, profile: str | None = None, profiles: list | None = None,
              stash: dict | None = None) -> dict:
        # layout.json: {"Setups": [{"Displays": [...], "Windows": [...], "Showing": {...}, "Work": {...},
        # "Shift": [x, y]}], "Profiles": [{"Name", "Setups"}], "Profile", "Resize": [{"Exe"[, "TitleHash"]}]}.
        # The save in memory goes to `profile` (the one in use); the others' as kept in `stash`
        mine = self._setups_json(self._entries if entries is None else entries,
                                 self._showing if showing is None else showing,
                                 self._works if works is None else works)
        profile = self._profile if profile is None else profile
        names = self._profiles if profiles is None else profiles
        stash = self._stash if stash is None else stash
        data = {"Setups": stash.get("", []) if profile else mine}
        if names:  # (no profile made: the file as before)
            data["Profiles"] = [{"Name": n, "Setups": mine if n == profile else stash.get(n, [])} for n in names]
        if profile:
            data["Profile"] = profile
        resize = self._resize if resize is None else resize
        if resize:  # (none ticked: the file as before)
            data["Resize"] = [{"Exe": exe, "TitleHash": th} if th else {"Exe": exe} for exe, th in sorted(resize)]
        return data

    # ---- applying

    @staticmethod
    def apply(h: int, e: Entry, device: str, win, resize: bool = False) -> bool:
        # Moves the window to its saved position (its size kept) and state (normal, maximized or minimized)
        # on the given display, shifted if that display moved in the layout. A window already there
        # is not touched. A hidden window stays hidden (placement with SW_HIDE: only its position
        # moves; the caller applies the saved state when it shows it). The caller skips windows that
        # are not responding. `resize` (its app ticked Allow Resize in tray Edit): the saved size too, no
        # bigger than the display's work area. Never off screen (on_screen: moved into the display's work area)
        with win.in_window_dpi_context(h):
            work = win.get_work_area(device)
            wp = win.get_placement(h)
            if not work or work == (0, 0, 0, 0) or wp is None:
                return False
            dx, dy = work[0] - e.WorkLeft, work[1] - e.WorkTop
            cl, ct, cr, cb = wp.rcNormalPosition.tup()
            width, height = cr - cl, cb - ct
            if resize and e.Right > e.Left and e.Bottom > e.Top:
                width = min(e.Right - e.Left, work[2] - work[0])
                height = min(e.Bottom - e.Top, work[3] - work[1])
            # Otherwise only the saved position: the window keeps its own size (DisplayDesktop never
            # resizes windows unasked)
            screens = win.screens()
            ox, oy = workspace_shift(h, win, screens)  # (placement -> screen coordinates, and back)
            left, top = e.Left + dx + ox, e.Top + dy + oy
            x, y, _, _ = on_screen((left, top, left + width, top + height), work, screens, edge_slack(h, win))
            rc = (x - ox, y - oy, x - ox + width, y - oy + height)
            if wp.showCmd == e.ShowCmd and wp.rcNormalPosition.tup() == rc:
                return False
            wp.flags = 0
            if not win.is_window_visible(h):
                wp.showCmd = N.SW_HIDE  # a show command would show (and maybe activate) it
            elif e.ShowCmd == N.SW_SHOWMAXIMIZED:
                wp.showCmd = N.SW_SHOWMAXIMIZED
            elif e.ShowCmd == N.SW_SHOWMINIMIZED:
                wp.showCmd = N.SW_SHOWMINNOACTIVE  # without taking focus
            else:
                wp.showCmd = N.SW_SHOWNOACTIVATE
            wp.rcNormalPosition = N.RECT(*rc)
            return win.set_placement(h, wp)
