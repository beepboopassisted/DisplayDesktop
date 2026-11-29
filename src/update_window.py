"""The Check For Updates dialog (Settings' Check For Updates button): asks GitHub for the latest
release (update.fetch, on a thread of its own so the dialog never freezes) and says what it found:

- a newer release: the button is enabled;
- the same version: "You are on the latest: <version>", the button greyed;
- this version newer than the latest release: it can't be a real one (corrupt), the button enabled to
  replace it;
- no answer (offline, GitHub unreachable): why, the button greyed.

The button is "Update Now" (selfupdate: download, check, unpack, swap the files after the app quits,
start it again) where this copy can update itself, else "Download Latest" (the release zip opened in
the browser: a git clone, a folder it can't write). Close (the default; Esc, Enter) closes it. One
instance: opening it again brings it to the front."""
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
from .settings_window import (BS_DEFPUSHBUTTON, IDCANCEL, IDOK, WM_NOTIFY, WS_DISABLED, WS_TABSTOP, _ActivateActCtx,
                              _DeactivateActCtx, _EnableWindow, _SetWindowTextW, _ShellExecuteW, _visual_styles)

ID_DOWNLOAD = 301  # the one button: Update Now (or Download Latest)
WM_APP_CHECKED = G.WM_APP + 40  # the check's thread is done (its result is on the window)
WM_APP_PREPARED = G.WM_APP + 41  # Update Now's download and checks are done (or failed)
DOWNLOAD_W = 120


def outcome(current: str, result) -> tuple[str, bool, bool]:
    """What the dialog says for a check's result (an update.Latest, or the exception it raised):
    (text, the button enabled, a warning)."""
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

    @classmethod
    def show(cls, icon: int = 0, owner: int = 0, fetch=None, can_update: bool | None = None) -> "UpdateWindow | None":
        """Opens the dialog and starts the check (`fetch`: update.fetch; tests give their own), or
        brings the open one to the front. `can_update`: Update Now (True: as a normal copy) or Download Latest
        (False); None: selfupdate.mode decides, on the check's thread. None while Windows reports no display."""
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
                     L.f("update.restarting", "99.99.99"), L.f("update.updateFailed", long_why)]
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
        """On its own thread: the request (and how this copy can update itself), then the result handed to
        the UI thread."""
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
        """The button: Update Now, or Download Latest."""
        if self._latest is None:
            return
        if self.can_update:
            self.update_now()
        else:
            self.download()

    def download(self) -> None:
        """Download Latest: the newest release's zip, opened in the browser (it downloads it)."""
        url = self._latest.url if self._latest is not None else ""
        if url.startswith("https://github.com/"):
            _ShellExecuteW(0, "open", url, None, None, 1)  # SW_SHOWNORMAL

    def update_now(self, prepare=None) -> None:
        """Update Now: download, check and unpack on a thread (selfupdate.prepare), then restart."""
        latest = self._latest
        _EnableWindow(self._controls[ID_DOWNLOAD], False)
        self._say(L.f("update.downloading", latest.version), False)
        self.prepared.clear()

        def work(hwnd=self.hwnd):
            try:
                from . import selfupdate
                self._prepared = (prepare or selfupdate.prepare)(latest, how=self._how)
            except Exception as exc:  # noqa: BLE001 - shown; nothing was changed
                self._prepared = exc
            G.PostMessageW(hwnd, WM_APP_PREPARED, 0, 0)
        threading.Thread(target=work, daemon=True, name="update-download").start()

    def _on_prepared(self, start=None) -> None:
        done = self._prepared
        if isinstance(done, BaseException):
            self._say(L.f("update.updateFailed", getattr(done, "strerror", None) or done), True)
            _EnableWindow(self._controls[ID_DOWNLOAD], True)  # (try again)
            self.prepared.set()
            return
        self._say(L.f("update.restarting", self._latest.version), False)
        self.prepared.set()
        from . import selfupdate
        try:
            (start or selfupdate.start)(done, hwnd=self.hwnd)  # (the app quits; the helper swaps the files and starts it)
        except Exception as exc:  # noqa: BLE001 - shown, never stuck on "Restarting"
            import shutil
            shutil.rmtree(done, ignore_errors=True)
            self._say(L.f("update.updateFailed", getattr(exc, "strerror", None) or exc), True)
            _EnableWindow(self._controls[ID_DOWNLOAD], True)

    def on_message(self, msg, wp, lp):
        if msg == WM_APP_CHECKED:
            self._show_result()
            return 0
        if msg == WM_APP_PREPARED:
            self._on_prepared()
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
        self._free_fonts()
        G.dialogs.discard(self._own)
        if UpdateWindow.current is self:
            UpdateWindow.current = None
