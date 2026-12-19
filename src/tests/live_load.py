# Live test of Load and moves across several displays with real windows (run explicitly):
#
#     python -B src/tests/live_load.py [helpers] [untitled] [fullscreen] [<a group of live_load_apps.py> ...]
#
# (no names: all of them; programs that aren't installed are skipped). Needs two displays or more; best with displays
# of different sizes and scales.
# A real DesktopManager in test mode (a temporary data folder), scoped to windows the test opens:
# - helpers (winhelper.py): one process with several windows and one window per process; untitled taskbar windows
#   with a new class per window (as WPF apps); borderless full-screen windows;
# - the real programs of this PC listed in live_load_apps.py, when that file exists (kept out of git: .gitignore):
#   `groups(Browser, PackagedBrowser)` -> {group name: function giving its apps}; a Browser runs with a throw-away
#   profile (only its processes started by the test), a PackagedBrowser's new windows are its running copy's (started if
#   it doesn't run), never a window open before the test.
# For each: windows spread over every display and two desktops (normal, then maximized), Save, dragged onto the main
# display (DisplayDesktop's own move), onto the wrong desktops, moved by their app, Load once and twice, closed and
# opened again in the same run (they go back by themselves) and in a new run (Load takes them back by count); full
# screen moved between displays of other sizes, saved and loaded. Every window is closed, leftover test browser
# processes ended and the temporary folder deleted at the end; a DisplayDesktop already running is stopped first and started
# again if it ran.
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))  # the repo
TMP = tempfile.mkdtemp(prefix="dd-live-load-")
DATA = os.path.join(TMP, "data")
PROFILES = os.path.join(TMP, "profiles")
os.makedirs(DATA)
os.environ["DISPLAYDESKTOP_DATA"] = DATA

from src import native as N  # noqa: E402
from src import gui as G  # noqa: E402
from src import layout as LY  # noqa: E402
from src import paths  # noqa: E402
from src.desktop_manager import DesktopManager  # noqa: E402
from src.testing import ScopedWin  # noqa: E402
from fakes import FakeSnapshots  # noqa: E402
from live_core import PYTHONW, check, force_foreground, real_app_stopped, results, wait_for  # noqa: E402

N.enable_per_monitor_dpi()
_SetEvent = N._f(N.kernel32, "SetEvent", N.BOOL, N.H)
_OpenEventW = N._f(N.kernel32, "OpenEventW", N.H, N.DWORD, N.BOOL, ctypes.c_wchar_p)
u32 = ctypes.windll.user32



def _package_app(prefix: str) -> str:
    # an installed packaged app's id (its package family + "!App"), found by its package name ("" if not installed)
    folder = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    try:
        family = next((n for n in os.listdir(folder) if n.startswith(prefix + "_")), "")
    except OSError:
        family = ""
    return family + "!App" if family else ""


T0 = N.process_started(os.getpid())
BEFORE = set(N.enum_windows())
SLACK = 2


def full_rect(h, bounds):
    r = N.get_window_rect(h)
    return r is not None and all(abs(a - b) <= SLACK for a, b in zip(r, bounds))


def placement_rect(h):
    with N.in_window_dpi_context(h):
        wp = N.get_placement(h)
    return wp.rcNormalPosition.tup() if wp else None


def set_rect(h, r):
    with N.in_window_dpi_context(h):
        wp = N.get_placement(h)
        wp.flags = 0
        wp.showCmd = 4 if N.is_window_visible(h) else 0  # (SW_SHOWNOACTIVATE; a hidden one stays hidden)
        wp.rcNormalPosition = N.RECT(*r)
        N.set_placement(h, wp)


def main_window(h):
    return N.is_window_visible(h) and N.get_style(h) & N.WS_CAPTION == N.WS_CAPTION \
        and not N.get_exstyle(h) & N.WS_EX_TOOLWINDOW and not N.get_root_anchor(h) != h


# ------------------------------------------------------------------ the apps

class App:
    name = ""
    fullscreen = False  # F11 (browsers) / a borderless popup over the monitor (helpers)

    def installed(self):
        return True

    def mine(self, h):
        raise NotImplementedError

    def open(self, n, between=None):
        # n new main windows, in the order they appeared (between: called after each, as the app's syncs run meanwhile)
        raise NotImplementedError

    def close(self, hs):
        for h in hs:
            G.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
        wait_for(lambda: not any(N.is_window(h) for h in hs), 20)
        time.sleep(1.0)

    def make_full_screen(self, h, scr):
        return False

    def cleanup(self):
        pass


class Helpers(App):
    def __init__(self, name="helpers", one_process=True, extra=()):
        self.name, self.one_process, self.extra = name, one_process, list(extra)
        self.procs, self.pids, self.n = [], set(), 0

    def mine(self, h):
        return N.get_pid(h) in self.pids

    def _start(self, titles):
        self.n += 1
        out = os.path.join(TMP, f"{self.name}-{self.n}.json")
        event = f"DDLiveLoad_{os.getpid()}_{self.name}_{self.n}"
        p = subprocess.Popen([PYTHONW, "-B", os.path.join(HERE, "winhelper.py"), "--out", out, "--rect",
                              "200,200,1500,1100", "--quit-event", event, "--timeout", "1800", "--titles", *titles,
                              *self.extra])
        self.procs.append((p, event))
        if not wait_for(lambda: os.path.exists(out), 15):
            raise RuntimeError("helper did not start")
        with open(out, encoding="utf-8") as fh:
            info = json.load(fh)
        self.pids.add(info["pid"])
        return [info["windows"][t] for t in titles]

    def open(self, n, between=None):
        titles = [f"{self.name} {self.n + 1}-{i + 1}" for i in range(n)]
        if self.one_process:
            return self._start(titles)
        out = []
        for t in titles:
            out += self._start([t])
            if between:
                between()
        return out

    def make_full_screen(self, h, scr):
        l, t, r, b = scr.bounds
        N.set_window_pos(h, l, t, r - l, b - t, N.SWP_NOZORDER | N.SWP_NOACTIVATE)  # (the app goes full screen)
        return full_rect(h, scr.bounds)

    def cleanup(self):
        for p, event in self.procs:
            e = _OpenEventW(0x0002, False, event)  # EVENT_MODIFY_STATE
            if e:
                _SetEvent(e)
                N.kernel32.CloseHandle(e)
        for p, _ in self.procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


class Browser(App):
    # a browser started by its file with a throw-away profile; style "chromium" or "gecko" (its command line and profile)
    fullscreen = True
    ends_processes = True  # (its processes are the test's: leftovers ended at the end)

    def __init__(self, name, exe, cls, style="chromium"):
        self.name, self.exe, self.cls, self.style = name, exe, cls, style
        self.known = []

    def installed(self):
        return os.path.isfile(self.exe)

    def mine(self, h):
        return os.path.basename(N.get_exe_path(h)).lower() == os.path.basename(self.exe).lower() \
            and N.get_class(h) == self.cls and N.process_started(N.get_pid(h)) >= T0

    def command(self):
        prof = os.path.join(PROFILES, self.name)
        if self.style == "gecko":
            os.makedirs(prof, exist_ok=True)
            prefs = {"browser.shell.checkDefaultBrowser": False, "browser.startup.page": 0,
                     "browser.startup.homepage_override.mstone": "ignore", "browser.aboutwelcome.enabled": False,
                     "trailhead.firstrun.didSeeAboutWelcome": True,
                     "datareporting.policy.dataSubmissionEnabled": False,
                     "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
                     "toolkit.telemetry.reportingpolicy.firstRun": False, "browser.tabs.warnOnClose": False,
                     "browser.sessionstore.resume_from_crash": False, "browser.warnOnQuit": False}
            with open(os.path.join(prof, "user.js"), "w", encoding="utf-8") as fh:
                for k, v in prefs.items():
                    fh.write(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n")
            return [self.exe, "-profile", prof, "-new-window", "about:blank"]
        return [self.exe, f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                "--disable-sync", "--new-window", "about:blank"]

    def launch(self):
        subprocess.Popen(self.command(), close_fds=True)

    def _new(self):
        return [h for h in reversed(N.enum_windows()) if h not in BEFORE and h not in self.known
                and N.is_window(h) and self.mine(h) and main_window(h)]

    def open(self, n, between=None):
        out = []
        for _ in range(n):
            self.launch()
            got = []
            if not wait_for(lambda: got.extend(self._new()) or got, 40, 0.1):
                raise RuntimeError(f"no new {self.name} window")
            h = got[0]
            self.known.append(h)
            wait_for(lambda: N.title_length(h) > 0, 5)
            time.sleep(0.8)  # (the app finishing its own window setup)
            out.append(h)
            if between:
                between()
        return out

    def make_full_screen(self, h, scr):
        if N.is_zoomed(h):
            N.show_window(h, N.SW_RESTORE)
            time.sleep(0.3)
        force_foreground(h)
        time.sleep(0.4)
        if N.get_foreground() != h:
            return False  # (never a key into a window that isn't the test's)
        u32.keybd_event(0x7A, 0, 0, 0)  # F11
        u32.keybd_event(0x7A, 0, 2, 0)
        wait_for(lambda: full_rect(h, scr.bounds), 4)
        time.sleep(0.5)
        return full_rect(h, scr.bounds)

    def cleanup(self):
        self.close([h for h in self.known if N.is_window(h)])
        if not self.ends_processes:
            return  # (its process may have run before the test: never ended)
        ps = (f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{os.path.basename(TMP)}*' }} | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)


class PackagedBrowser(Browser):
    # a packaged browser: started by its app id (its package name looked up), its windows new windows of its one process
    # (which may have run before the test: never ended); full screen not tried (a key would go to a process the test
    # didn't start)
    fullscreen = False
    ends_processes = False

    def __init__(self, name, package, exe_name, class_prefix):
        super().__init__(name, "", "")
        self.app_id, self.exe_name, self.class_prefix = _package_app(package), exe_name.lower(), class_prefix

    def installed(self):
        return bool(self.app_id)

    def mine(self, h):
        return os.path.basename(N.get_exe_path(h)).lower() == self.exe_name \
            and N.get_class(h).startswith(self.class_prefix)

    def launch(self):
        N.start_app(self.app_id)


def _real_apps() -> dict:
    # the real programs of this PC (live_load_apps.py, kept out of git): {group name: function giving its apps}
    try:
        import live_load_apps
    except ImportError:
        return {}
    return live_load_apps.groups(Browser, PackagedBrowser)


# ------------------------------------------------------------------ the scoped manager

APPS: list[App] = []


class LiveWin(ScopedWin):
    def __init__(self):
        self._ok = {}

    def _ours(self, h):
        if not h or h in BEFORE:
            return False
        v = self._ok.get(h)
        if v is None:
            v = any(a.mine(h) for a in APPS)
            if v or N.title_length(h):
                self._ok[h] = v  # (an untitled window not ours yet: asked again)
        return v

    def set_foreground(self, h):
        return force_foreground(h)


WIN = LiveWin()


def manager():
    LY._order.clear()
    LY._next_order[0] = 1
    m = DesktopManager(win=WIN, snapshots=FakeSnapshots(), directory=DATA)
    m.log = lambda t: print("    [dd]", t, flush=True)
    m.restore_at_start = False  # (started by hand: windows stay where they are)
    return m


def stop(m):
    m.snapshot(defer=True)
    m.end()
    m.write_snapshot()


def run_for(m, secs, step=0.1):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        m.sync()
        time.sleep(step)


def where(m, h):
    for st in m._monitors.values():
        for i, s in enumerate(st.desktops):
            if h in s:
                return st.device, i
    return None


def desktops(m, dev, n):
    st = m._monitors[dev]
    cur = st.current
    while len(st.desktops) < n:
        m.create_desktop_and_switch(dev)
    m.switch_to(dev, cur)


def screens():
    scr = N.screens()
    main = next(s for s in scr if s.primary)
    others = sorted((s for s in scr if not s.primary), key=lambda s: (s.bounds[0], s.bounds[1]))
    return main, others


def spot(scr, i):
    # a window's place on a display: inside its work area, a little further for each window
    l, t, r, b = scr.work
    w, h = int((r - l) * 0.55), int((b - t) * 0.6)
    x, y = l + 60 + 50 * (i % 4), t + 50 + 40 * (i % 4)
    return x, y, x + w, y + h


# ------------------------------------------------------------------ checks

def state(m, h):
    return {"at": where(m, h), "monitor": N.monitor_device_of_window(h), "rect": placement_rect(h),
            "zoomed": bool(N.is_zoomed(h)), "frame": N.get_window_rect(h)}


def check_places(app, m, hs, saved, what, by_scr):
    ok_all = True
    for i, h in enumerate(hs):
        dev, desk = saved[i]["at"]
        got = state(m, h)
        shown = m._monitors[dev].current == desk
        ok = got["at"] == (dev, desk) and got["monitor"] == dev and bool(N.is_window_visible(h)) == shown
        if saved[i]["zoomed"]:
            ok = ok and (got["zoomed"] or not shown)  # (hidden: maximized when its desktop is shown, show_each)
        elif saved[i].get("full"):
            ok = ok and full_rect(h, by_scr[dev].bounds)
        else:
            r0, r1 = saved[i]["rect"], got["rect"]
            moved_in = r1 is not None and r1[:2] != r0[:2] and by_scr[dev].work[0] <= r1[0] and by_scr[dev].work[1] <= r1[1]
            ok = ok and r1 is not None and (all(abs(a - b) <= SLACK for a, b in zip(r1[:2], r0[:2])) or moved_in)
        ok_all &= check(ok, f"[{app.name}] {what}: window {i + 1} on {dev} desktop {desk + 1}"
                            f"{'' if ok else f' -- got {got}, saved {saved[i]}'}")
    return ok_all


def show_each(app, m, hs, saved, by_scr):
    for i, h in enumerate(hs):
        dev, desk = saved[i]["at"]
        m.switch_to(dev, desk)
        run_for(m, 0.8)
        ok = N.is_window_visible(h) and N.monitor_device_of_window(h) == dev
        if saved[i].get("full"):
            ok = ok and full_rect(h, by_scr[dev].bounds)
        if saved[i]["zoomed"]:
            ok = ok and N.is_zoomed(h)
        check(ok, f"[{app.name}] desktop {desk + 1} of {dev} shown: window {i + 1} there"
                  f"{'' if ok else f' -- {state(m, h)}'}")
    for dev in by_scr:
        m.switch_to(dev, 0)
    run_for(m, 0.6)


# ------------------------------------------------------------------ scenarios

def spread_save_load(app, maximized):
    main, others = screens()
    by_scr = {s.device: s for s in [main, *others]}
    devs = [main.device] + [s.device for s in others]
    plan = [(d, 0) for d in devs] + [(devs[1], 1), (main.device, 1)]
    kind = "maximized" if maximized else "normal"
    m = manager()
    try:
        m.sync()
        hs = app.open(len(plan), lambda: run_for(m, 0.3))
        for i, (h, (dev, desk)) in enumerate(zip(hs, plan)):
            if N.is_zoomed(h):
                N.show_window(h, N.SW_RESTORE)
                time.sleep(0.2)
            set_rect(h, spot(by_scr[dev], i))
            if maximized:
                time.sleep(0.2)
                N.show_window(h, 3)  # SW_SHOWMAXIMIZED
        run_for(m, 1.5)
        for h, (dev, desk) in zip(hs, plan):
            if desk:
                desktops(m, dev, desk + 1)
                m.move_window_to_desktop(h, dev, desk)
        run_for(m, 1)
        saved = [state(m, h) for h in hs]
        if not check(all(s["at"] == p for s, p in zip(saved, plan)) and (not maximized or all(s["zoomed"] for s in saved)),
                     f"[{app.name}] {kind}: {len(hs)} windows spread over {len(devs)} displays and their desktops"
                     f" -- {[s['at'] for s in saved]}"):
            return
        n = m.save_desktops()
        check(n == len(hs), f"[{app.name}] {kind}: Save: {n} windows")

        # 1. every window dragged onto the main display's desktop 1 (DisplayDesktop's own move)
        for h in hs:
            m.move_window_to_desktop(h, main.device, 0)
        run_for(m, 1.5)
        check(all(where(m, h) == (main.device, 0) and N.monitor_device_of_window(h) == main.device for h in hs),
              f"[{app.name}] {kind}: all dragged onto the main display")
        m.load_desktops()
        run_for(m, 2.5)
        check_places(app, m, hs, saved, f"{kind}: Load after the drag", by_scr)
        show_each(app, m, hs, saved, by_scr)

        # 2. Load again: nothing moves
        before = [(where(m, h), N.get_window_rect(h), bool(N.is_window_visible(h))) for h in hs]
        m.load_desktops()
        run_for(m, 1.5)
        after = [(where(m, h), N.get_window_rect(h), bool(N.is_window_visible(h))) for h in hs]
        check(before == after, f"[{app.name}] {kind}: Load again moves nothing"
                               f"{'' if before == after else f' -- {before} vs {after}'}")

        # 3. the right display, the wrong desktop
        for h, (dev, desk) in zip(hs, plan):
            desktops(m, dev, 3)
            m.move_window_to_desktop(h, dev, 2 if desk != 2 else 0)
        run_for(m, 1)
        m.load_desktops()
        run_for(m, 2)
        check_places(app, m, hs, saved, f"{kind}: Load after the wrong desktops", by_scr)

        # 4. moved by their app onto the main display (the shown ones)
        moved = [h for h in hs if N.is_window_visible(h) and where(m, h)[0] != main.device]
        for i, h in enumerate(moved):
            if N.is_zoomed(h):
                N.show_window(h, N.SW_RESTORE)
                time.sleep(0.2)
            set_rect(h, spot(main, i))
            if maximized:
                time.sleep(0.2)
                N.show_window(h, 3)
        run_for(m, 1.5)
        check(all(where(m, h)[0] == main.device for h in moved), f"[{app.name}] {kind}: {len(moved)} moved by their app"
                                                                 f" onto the main display, adopted there")
        m.load_desktops()
        run_for(m, 2.5)
        check_places(app, m, hs, saved, f"{kind}: Load after the app's moves", by_scr)

        # 5. two closed and opened again in the same run: back by themselves (their closed windows' places)
        run_for(m, 2.5)  # (their places recorded)
        gone = [1, 3]
        app.close([hs[i] for i in gone])
        run_for(m, 1)
        new = app.open(len(gone), lambda: run_for(m, 0.3))
        run_for(m, 3)
        for i, h in zip(gone, new):
            hs[i] = h
        check_places(app, m, [hs[i] for i in gone], [saved[i] for i in gone], f"{kind}: closed and opened again"
                     " (same run, no Load)", by_scr)
        # Load then: the saved windows still open keep their own places, the reopened ones theirs: nothing moves
        before = [(where(m, h), placement_rect(h), bool(N.is_window_visible(h))) for h in hs]
        m.load_desktops()
        run_for(m, 1.5)
        after = [(where(m, h), placement_rect(h), bool(N.is_window_visible(h))) for h in hs]
        check(before == after, f"[{app.name}] {kind}: Load after the reopen moves nothing"
                               f"{'' if before == after else f' -- {before} vs {after}'}")

        # 6. all closed, a new DisplayDesktop run, all opened again (where the app opens them), Load: back by count
        stop(m)
        app.close([h for h in hs if N.is_window(h)])
        m = manager()
        run_for(m, 0.5)
        hs = app.open(len(plan), lambda: run_for(m, 0.3))
        run_for(m, 1)
        opened = [(where(m, h), placement_rect(h)) for h in hs]
        run_for(m, 3)  # (past the displays' settle time: a start by hand puts nothing back by itself)
        still = [(where(m, h), placement_rect(h)) for h in hs]
        check(opened == still, f"[{app.name}] {kind}: a new run leaves the windows where they opened"
                               f"{'' if opened == still else f' -- {opened} vs {still}'}")
        m.load_desktops()
        run_for(m, 3)
        check_places(app, m, hs, saved, f"{kind}: a new run, opened again, Load", by_scr)
        show_each(app, m, hs, saved, by_scr)
    finally:
        if not m.ended:
            stop(m)
        app.close([h for h in N.enum_windows() if h not in BEFORE and app.mine(h) and N.is_window_visible(h)
                   and (main_window(h) or isinstance(app, Helpers))])


def full_screen(app):
    main, others = screens()
    by_scr = {s.device: s for s in [main, *others]}
    devs = [s.device for s in others][:3]
    m = manager()
    try:
        m.sync()
        hs = app.open(len(devs), lambda: run_for(m, 0.3))
        made = []
        for i, (h, dev) in enumerate(zip(hs, devs)):
            if N.is_zoomed(h):
                N.show_window(h, N.SW_RESTORE)
                time.sleep(0.2)
            set_rect(h, spot(by_scr[dev], i))
            time.sleep(0.4)
            made.append(app.make_full_screen(h, by_scr[dev]))
            run_for(m, 0.5)
        if not check(all(made), f"[{app.name}] full screen on {devs}: {made}"):
            return
        run_for(m, 1)
        # DisplayDesktop's moves between displays of other sizes: it covers each
        h = hs[0]
        for dev in [main.device, *devs[1:], devs[0]]:
            m.move_window_to_desktop(h, dev, 0)
            run_for(m, 1.2)
            check(where(m, h) == (dev, 0) and full_rect(h, by_scr[dev].bounds),
                  f"[{app.name}] full screen moved onto {dev}: covers it -- {N.get_window_rect(h)} vs {by_scr[dev].bounds}")
        desktops(m, devs[1], 2)
        m.move_window_to_desktop(hs[1], devs[1], 1)
        run_for(m, 1)
        saved = [dict(state(m, h), full=True) for h in hs]
        check(m.save_desktops() == len(hs), f"[{app.name}] full screen: Save")
        for h in hs:
            m.move_window_to_desktop(h, main.device, 0)
            run_for(m, 1)
        check(all(full_rect(h, main.bounds) for h in hs), f"[{app.name}] full screen: all onto the main display, covering it")
        m.load_desktops()
        run_for(m, 2.5)
        check_places(app, m, hs, saved, "full screen: Load", by_scr)
        show_each(app, m, hs, saved, by_scr)
    finally:
        if not m.ended:
            stop(m)


def too_big():
    # a window grown on the main display (bigger than a smaller display) going back to that display low down
    main, others = screens()
    small = min(others, key=lambda s: (s.work[2] - s.work[0]) * (s.work[3] - s.work[1]), default=None)
    below = small and any(s.bounds[1] == small.bounds[3] and s.bounds[0] < small.bounds[2] and s.bounds[2] > small.bounds[0]
                          for s in others)
    if small is None or not below or (small.work[3] - small.work[1]) >= (main.work[3] - main.work[1]):
        print("  (no smaller display with one below it: too-big check skipped)", flush=True)
        return
    app = Helpers("too big")
    APPS.append(app)
    m = manager()
    try:
        m.sync()
        h = app.open(1)[0]
        l, t, r, b = small.work
        set_rect(h, (l + 100, t + (b - t) // 2, l + 700, t + (b - t) // 2 + 300))
        run_for(m, 1)
        saved = [state(m, h)]
        m.save_desktops()
        m.move_window_to_desktop(h, main.device, 0)
        ml, mt, mr, mb = main.work
        set_rect(h, (ml + 100, mt + 100, ml + 100 + int((r - l) * 0.9), mt + 100 + int((b - t) * 1.2)))
        run_for(m, 1)
        m.load_desktops()
        run_for(m, 2)
        got = state(m, h)
        check(got["at"] == (small.device, 0) and got["monitor"] == small.device,
              f"[too big] a window taller than its saved display goes back onto it -- {got}")
    finally:
        if not m.ended:
            stop(m)
        app.cleanup()


def main():
    names = [a.lower() for a in sys.argv[1:]]
    main_scr, others = screens()
    if not others:
        print("Needs two displays or more.")
        return
    print("displays:", [(s.device, s.bounds, s.primary) for s in [main_scr, *others]], flush=True)
    every = {
        "helpers": lambda: [Helpers("helpers"), Helpers("processes", one_process=False)],
        "untitled": lambda: [Helpers("untitled", extra=["--untitled", "--guid-class"])],
        "fullscreen": lambda: [Helpers("popups", extra=["--popup"])],
        **_real_apps(),
    }
    for key, make in every.items():
        if names and key not in names:
            continue
        for app in make():
            if not app.installed():
                print(f"  ({app.name} not installed: skipped)", flush=True)
                continue
            APPS.append(app)
            print(f"\n===== {app.name}", flush=True)
            try:
                if key != "fullscreen":
                    spread_save_load(app, False)
                    spread_save_load(app, True)
                if key == "fullscreen" or app.fullscreen:
                    full_screen(app)
            except Exception as e:  # noqa: BLE001
                check(False, f"[{app.name}] raised {e!r}")
            finally:
                app.cleanup()
    if not names or "helpers" in names:
        too_big()


if __name__ == "__main__":
    try:
        with real_app_stopped():
            main()
    finally:
        for a in APPS:
            try:
                a.cleanup()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(TMP, ignore_errors=True)
    bad = [w for ok, w in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    for w in bad:
        print("FAIL", w)
    sys.exit(1 if bad else 0)
