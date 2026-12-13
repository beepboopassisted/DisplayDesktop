# The Check For Updates dialog (Settings' Check For Updates button): asks GitHub for the latest
# release (update.fetch, on a thread of its own so the dialog never freezes) and says what it found:
#
# - a newer release: the button is enabled;
# - the same version: "You are on the latest: <version>", the button greyed;
# - this version newer than the latest release: it can't be a real one (corrupt), the button enabled to
#   replace it;
# - no answer (offline, GitHub unreachable): why, the button greyed.
#
# The button is "Update Now" (selfupdate: download, check, unpack, swap the files after the app quits,
# start it again) where this copy can update itself, else "Download Latest" (the release zip opened in
# the browser: a git clone, a folder it can't write); Update Now failing makes it "Download Now" (the same zip:
# the user reinstalls from it), in that dialog only. Close (the default; Esc, Enter) closes it. One
# instance: opening it again brings it to the front.
from __future__ import annotations

import ctypes
import threading
from ctypes import byref, c_size_t

from . import gui as G
from . import native as N
from . import strings as L
from . import update
from .restore_window import IDI_INFORMATION, IDI_WARNING, ID_ICON, ID_TEXT, ID_VERSION, SS_NOPREFIX, STM_SETICON, \
    _ReportDialog, _LoadIconW
from .settings_window import (BS_DEFPUSHBUTTON, IDCANCEL, IDOK, WM_NOTIFY, WS_DISABLED, WS_EX_CLIENTEDGE, WS_TABSTOP,
                              _ActivateActCtx, _DeactivateActCtx, _EnableWindow, _SetWindowTextW, _ShellExecuteW,
                              _visual_styles)

ID_DOWNLOAD = 301  # the one button: Update Now (or Download Latest)
WM_APP_CHECKED = G.WM_APP + 40  # the check's thread is done (its result is on the window)
WM_APP_PREPARED = G.WM_APP + 41  # Update Now's download and checks are done (or failed)
WM_APP_LOG = G.WM_APP + 42  # Update Now's download logged a line (Job.lines)
DOWNLOAD_W = 120
# Update Now's log box (user's: a scrollable log of exactly what the update does, so a failed one can be debugged):
# a read-only multi-line EDIT under the text, the dialog grown by its height once Update Now starts
ID_LOG, LOG_H = 302, 170
ES_MULTILINE, ES_AUTOVSCROLL, ES_READONLY = 0x0004, 0x0040, 0x0800
EM_SETSEL, EM_REPLACESEL, EM_SETLIMITTEXT = 0x00B1, 0x00C2, 0x00C5


_lock = threading.Lock()  # (UpdateWindow.job: shared by the download's thread and the dialog)


class Job:
    # Update Now's download (selfupdate.prepare on a thread): one per app (UpdateWindow.job) until a dialog takes its
    # result; `owner` = the dialog showing it. Closed during the download, a reopened dialog's Update Now follows it
    # (AlloCalc's code review: the thread went on unwatched and a second prepare worked on the same update folder at
    # once); ended with no dialog showing it: its update folder removed (nobody to restart)
    # `lines`: its log so far (selfupdate.prepare's `log`, on its thread; each posted as WM_APP_LOG)
    __slots__ = ("latest", "result", "done", "owner", "lines")

    def __init__(self, latest, owner):
        self.latest, self.result, self.done, self.owner, self.lines = latest, None, False, owner, []


def _drop(result) -> None:
    if not isinstance(result, BaseException):
        import shutil
        shutil.rmtree(result, ignore_errors=True)


def stamp(text: str) -> str:
    # a log line the dialog adds itself (as selfupdate._Log writes them)
    import time
    return f"{time.strftime('%H:%M:%S')}  {text}"


def _job_line(job: Job, line: str) -> None:
    # (the download's thread) a log line kept, the dialog showing it told
    with _lock:
        job.lines.append(line)
        hwnd = job.owner.hwnd if job.owner is not None else 0
    if hwnd:
        G.PostMessageW(hwnd, WM_APP_LOG, 0, 0)


def _download(job: Job, prepare, how) -> None:
    # (its own thread) selfupdate.prepare; the result posted to the dialog showing it, or (none) dropped
    try:
        from . import selfupdate
        result = (prepare or selfupdate.prepare)(job.latest, how=how, log=lambda line: _job_line(job, line))
    except Exception as exc:  # noqa: BLE001 - shown; nothing was changed
        result = exc
        _job_line(job, stamp(f"FAILED: {getattr(exc, 'strerror', None) or exc}"))
    with _lock:
        job.result, job.done = result, True
        hwnd = job.owner.hwnd if job.owner is not None else 0
        if not hwnd and UpdateWindow.job is job:
            UpdateWindow.job = None
    if hwnd:
        G.PostMessageW(hwnd, WM_APP_PREPARED, 0, 0)  # (closed before it came: _leave drops it)
    else:
        _drop(result)


def _leave(win) -> None:
    # (a dialog gone) the download it showed is nobody's now; ended already (its message never handled): dropped
    job = None
    with _lock:
        if UpdateWindow.job is not None and UpdateWindow.job.owner is win:
            UpdateWindow.job.owner = None
            if UpdateWindow.job.done:
                job, UpdateWindow.job = UpdateWindow.job, None
    if job is not None:
        _drop(job.result)


def outcome(current: str, result) -> tuple[str, bool, bool]:
    # What the dialog says for a check's result (an update.Latest, or the exception it raised):
    # (text, the button enabled, a warning).
    if isinstance(result, BaseException):
        why = getattr(result, "strerror", None) or getattr(result, "reason", None) or result  # (no "[Errno n]")
        return L.f("update.failed", why), False, True
    try:
        how = update.compare(current, result.version)
    except ValueError as exc:
        return L.f("update.failed", exc), False, True
    if how == update.NEWER:
        return L.f("update.newer", result.version, current), True, False
    if how == update.SAME:
        return L.f("update.same", current), False, False
    return L.f("update.older", current, result.version), True, True


class UpdateWindow(_ReportDialog):
    WINDOW_CLASS = "DisplayDesktop.Update"
    current: "UpdateWindow | None" = None
    job: "Job | None" = None  # (Update Now's download while no dialog has taken its result)

    @classmethod
    def show(cls, icon: int = 0, owner: int = 0, fetch=None, can_update: bool | None = None) -> "UpdateWindow | None":
        # Opens the dialog and starts the check (`fetch`: update.fetch; tests give their own), or
        # brings the open one to the front. `can_update`: Update Now (True: as a normal copy) or Download Latest
        # (False); None: selfupdate.mode decides, on the check's thread. None while Windows reports no display.
        if cls.current is not None and cls.current.hwnd:
            G.ShowWindow(cls.current.hwnd, N.SW_SHOW)
            G.SetForegroundWindow(cls.current.hwnd)
            return cls.current
        if N.pick_screen(N.screens(), N.cursor_pos()) is None:
            return None
        cls.current = cls(icon, owner, fetch or update.fetch, can_update)
        return cls.current

    @classmethod
    def close_open(cls) -> None:
        if cls.current is not None:
            cls.current.destroy()

    def __init__(self, icon: int, owner: int, fetch, can_update: bool | None):
        super().__init__()
        from . import __version__
        self._version = __version__
        self._fetch = fetch
        # how this copy updates itself (selfupdate.FILES / GIT / ELEVATE; None: Download Latest); "?" until
        # the check's thread has found out
        self._how = "?" if can_update is None else ("files" if can_update else None)
        self.can_update = bool(can_update)
        self._result = None  # the check's result (an update.Latest, or the exception), once done
        self._latest = None  # the release the button gets (an update.Latest), once found
        self._prepared = None  # Update Now: the update folder, or the exception
        self._logged, self._log_len = 0, 0  # (its download's log lines shown; the log box's length)
        self.checked = threading.Event()  # (tests and live checks wait on it)
        self.prepared = threading.Event()
        try:
            self._open(L.t("update.title"), icon, 400, 160, owner=owner)
            self._build()
        except BaseException:
            if self.hwnd:
                self.destroy()
            raise
        threading.Thread(target=self._check, args=(self.hwnd,), daemon=True, name="update-check").start()

    def _build(self) -> None:
        s, cw = self.s, self.cw
        cookie = c_size_t()
        ctx = _visual_styles()
        active = bool(ctx) and _ActivateActCtx(ctx, byref(cookie))
        try:
            y = self._add_version(s(14)) + s(12)
            self._links = (ID_VERSION,)  # (the version link opens the project page)
            ico = self._add_icon(IDI_INFORMATION)
            G.SetWindowPos(ico, 0, s(16), y, s(32), s(32), N.SWP_NOZORDER | N.SWP_NOACTIVATE)
            tx = s(16) + s(32) + s(14)
            tw = cw - tx - s(16)
            # (room for the longest thing it can say: the size never changes as the answers come)
            long_why = "the network can't be reached right now (no answer)"
            texts = [L.t("update.checking"), L.f("update.newer", "99.99.99", self._version),
                     L.f("update.same", self._version), L.f("update.older", self._version, "99.99.99"),
                     L.f("update.failed", long_why), L.f("update.downloading", "99.99.99"),
                     L.f("update.restarting", "99.99.99"), L.t("update.updateFailed")]
            th = max(max(self._text_height(t, tw) for t in texts), s(32))
            self._add("STATIC", L.t("update.checking"), SS_NOPREFIX, ID_TEXT, tx, y, tw, th)
            self._fit_height(y + th + s(16) + s(28) + s(14))
            by = self.ch - s(14 + 28)
            self._add("BUTTON", L.t("update.now"), WS_TABSTOP | WS_DISABLED,
                      ID_DOWNLOAD, cw - s(16 + 88 + 8 + DOWNLOAD_W), by, s(DOWNLOAD_W), s(28))
            self._add("BUTTON", L.t("settings.close"), WS_TABSTOP | BS_DEFPUSHBUTTON, IDOK,
                      cw - s(16 + 88), by, s(88), s(28))
        finally:
            if active:
                _DeactivateActCtx(0, cookie.value)
        self._show(IDOK)

    def _check(self, hwnd: int) -> None:
        # On its own thread: the request (and how this copy can update itself), then the result handed to
        # the UI thread.
        try:
            self._result = self._fetch()
        except Exception as exc:  # noqa: BLE001 - every failure is shown, never raised
            self._result = exc
        if self._how == "?":
            try:
                from . import selfupdate
                self._how = selfupdate.mode()[0]
            except Exception:  # noqa: BLE001 - can't tell: the manual download
                self._how = None
        G.PostMessageW(hwnd, WM_APP_CHECKED, 0, 0)  # (closed meanwhile: posted to nothing)

    def _say(self, text: str, warn: bool) -> None:
        _SetWindowTextW(self._controls[ID_TEXT], text)
        G.SendMessageW(self._controls[ID_ICON], STM_SETICON,
                       _LoadIconW(0, ctypes.c_void_p(IDI_WARNING if warn else IDI_INFORMATION)), None)

    def _show_result(self) -> None:
        result = self._result
        text, can, warn = outcome(self._version, result)
        self._latest = result if can else None
        self.can_update = self._how not in (None, "?")
        _SetWindowTextW(self._controls[ID_DOWNLOAD], L.t("update.now" if self.can_update else "update.download"))
        self._say(text, warn)
        _EnableWindow(self._controls[ID_DOWNLOAD], can)
        self.checked.set()

    def text(self) -> str:
        from .settings_window import text_of
        return text_of(self._controls[ID_TEXT])

    def press(self) -> None:
        # The button: Update Now, or Download Latest.
        if self._latest is None:
            return
        if self.can_update:
            self.update_now()
        else:
            self.download()

    def download(self) -> None:
        # Download Latest: the newest release's zip, opened in the browser (it downloads it).
        url = self._latest.url if self._latest is not None else ""
        if url.startswith("https://github.com/"):
            _ShellExecuteW(0, "open", url, None, None, 1)  # SW_SHOWNORMAL

    def update_now(self, prepare=None) -> None:
        # Update Now: download, check and unpack on a thread (selfupdate.prepare), then restart; the download still
        # running from a dialog closed since: this one follows it (Job)
        with _lock:
            job = UpdateWindow.job
            new = job is None
            if new:
                job = UpdateWindow.job = Job(self._latest, self)
            job.owner = self
        self._latest = job.latest
        _EnableWindow(self._controls[ID_DOWNLOAD], False)
        self._say(L.f("update.downloading", job.latest.version), False)
        self.prepared.clear()
        self._open_log()
        self._logged, self._log_len = 0, 0  # (its whole log, also when following one a closed dialog started)
        _SetWindowTextW(self._controls[ID_LOG], "")
        if new:
            threading.Thread(target=_download, args=(job, prepare, self._how), daemon=True,
                             name="update-download").start()
        else:
            self._show_lines()

    def _open_log(self) -> None:
        # the log box, once: under the text where the buttons were, the dialog grown by its height, the buttons
        # moved down
        if ID_LOG in self._controls:
            return
        s = self.s
        top, grow = self.ch - s(14 + 28), s(LOG_H + 12)
        self._fit_height(self.ch + grow)
        for cid in (ID_DOWNLOAD, IDOK):
            left, up, _, _ = N.get_window_rect(self._controls[cid])
            pt = N.POINT(left, up)
            G.ScreenToClient(self.hwnd, byref(pt))
            G.SetWindowPos(self._controls[cid], 0, pt.x, pt.y + grow, 0, 0,
                           N.SWP_NOSIZE | N.SWP_NOZORDER | N.SWP_NOACTIVATE)
        box = self._add("EDIT", "", ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | N.WS_VSCROLL | WS_TABSTOP, ID_LOG,
                        s(16), top, self.cw - s(32), s(LOG_H), ex=WS_EX_CLIENTEDGE)
        G.SendMessageW(box, EM_SETLIMITTEXT, 1 << 22, None)

    def _log_lines(self, lines) -> None:
        # lines at the end of the log box, the newest in view
        if not lines:
            return
        self._open_log()
        text = "".join(line + "\r\n" for line in lines)
        box = self._controls[ID_LOG]
        G.SendMessageW(box, EM_SETSEL, self._log_len, self._log_len)
        buf = ctypes.create_unicode_buffer(text)
        G.SendMessageW(box, EM_REPLACESEL, 0, ctypes.addressof(buf))
        self._log_len += len(text)

    def _log_line(self, line: str) -> None:
        self._log_lines([line])

    def log_text(self) -> str:
        from .settings_window import text_of
        return text_of(self._controls[ID_LOG]) if ID_LOG in self._controls else ""

    def _show_lines(self) -> None:
        # (WM_APP_LOG) the download's log lines not shown yet, when it is this dialog's
        with _lock:
            job = UpdateWindow.job
            new = job.lines[self._logged:] if job is not None and job.owner is self else []
            self._logged += len(new)
        self._log_lines(new)

    def _take_prepared(self) -> bool:
        # (WM_APP_PREPARED) the download's result, when it is this dialog's
        with _lock:
            job = UpdateWindow.job
            if job is None or job.owner is not self or not job.done:
                return False
            UpdateWindow.job = None
            new = job.lines[self._logged:]
            self._logged += len(new)
        self._log_lines(new)
        self._prepared = job.result
        return True

    def _failed(self) -> None:
        # (user's) Update Now failed: the button becomes Download Now (the release zip in the browser: the user
        # reinstalls from it), in this dialog only: the next Check For Updates offers Update Now again
        self.can_update = False
        _SetWindowTextW(self._controls[ID_DOWNLOAD], L.t("update.downloadNow"))
        self._say(L.t("update.updateFailed"), True)
        _EnableWindow(self._controls[ID_DOWNLOAD], True)

    def _on_prepared(self, start=None) -> None:
        done = self._prepared
        if isinstance(done, BaseException):
            self._failed()
            self.prepared.set()
            return
        self._say(L.f("update.restarting", self._latest.version), False)
        self.prepared.set()
        from . import selfupdate
        try:
            # (the app quits; the helper swaps the files and starts it)
            (start or selfupdate.start)(done, hwnd=self.hwnd, log=self._log_line)
        except Exception as exc:  # noqa: BLE001 - shown, never stuck on "Restarting"
            import shutil
            shutil.rmtree(done, ignore_errors=True)
            self._log_line(stamp(f"FAILED: {getattr(exc, 'strerror', None) or exc}; the update folder removed"))
            self._failed()

    def on_message(self, msg, wp, lp):
        if msg == WM_APP_CHECKED:
            self._show_result()
            return 0
        if msg == WM_APP_PREPARED:
            if self._take_prepared():
                self._on_prepared()
            return 0
        if msg == WM_APP_LOG:
            self._show_lines()
            return 0
        if msg == WM_NOTIFY:
            return 0 if self._link_clicked(lp) else None
        if msg == G.WM_COMMAND:
            cid = G.loword(wp)
            if cid == ID_DOWNLOAD:
                self.press()
            elif cid in (IDOK, IDCANCEL):
                self.destroy()
            return 0
        if msg == G.WM_CLOSE:
            self.destroy()
            return 0
        return self._paint_message(msg, wp)

    def on_destroyed(self) -> None:
        _leave(self)
        self._free_fonts()
        G.dialogs.discard(self._own)
        if UpdateWindow.current is self:
            UpdateWindow.current = None
