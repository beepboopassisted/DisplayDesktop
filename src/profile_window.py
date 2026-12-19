# Add Profile's question (the last item of the tray menu's profile submenu): the new profile's name. Why a name
# can't be used is shown as it is typed (profiles.name_problem); OK gives the name (the tray then saves where every
# window is as that profile: DesktopManager.create_profile). Modal, one at a time.
from __future__ import annotations

from ctypes import byref, c_size_t

from . import profiles
from . import gui as G
from . import native as N
from . import strings as L
from .restore_window import ID_TEXT, SS_NOPREFIX, _Dialog
from .settings_window import (BS_DEFPUSHBUTTON, EN_CHANGE, ES_AUTOHSCROLL, IDCANCEL, IDOK, WS_DISABLED,
                              WS_EX_CLIENTEDGE, WS_TABSTOP, _ActivateActCtx, _DeactivateActCtx, _EnableWindow,
                              _MessageBeep, _SetWindowTextW, _visual_styles, text_of)

EM_LIMITTEXT = 0x00C5
ID_NAME, ID_NAME_STATUS = 241, 242  # the name box and why the name can't be used
WIDTH = 340  # layout units


class NameWindow(_Dialog):
    # OK stays greyed while the name can't be used, the reason shown under the box as it is typed (an empty box
    # says nothing); Cancel (Esc, closing it) makes none. `name`: the name (cleaned: profiles.clean) or None
    WINDOW_CLASS = "DisplayDesktop.ProfileName"
    current: "NameWindow | None" = None

    @classmethod
    def close_open(cls) -> None:
        # (the app is ending: no name given)
        if cls.current is not None and cls.current.hwnd:
            cls.current._finish(None)

    def __init__(self, taken, owner: int = 0):
        super().__init__()
        self.name = None
        self._taken = list(taken)
        self._owner = owner
        try:
            self._open(L.t("prof.nameTitle"), 0, WIDTH, 120, owner=owner)
            self._build()
        except BaseException:
            if self.hwnd:
                self.destroy()
            raise
        NameWindow.current = self

    def _build(self) -> None:
        s, cw = self.s, self.cw
        cookie = c_size_t()
        ctx = _visual_styles()
        active = bool(ctx) and _ActivateActCtx(ctx, byref(cookie))
        try:
            text = L.t("prof.nameAsk")
            tw = cw - s(32)
            th = self._text_height(text, tw)
            self._fit_height(s(16) + th + s(10) + s(24) + s(6) + s(18) + s(12) + s(28) + s(14))
            self._add("STATIC", text, SS_NOPREFIX, ID_TEXT, s(16), s(16), tw, th)
            y = s(16) + th + s(10)
            box = self._add("EDIT", "", WS_TABSTOP | ES_AUTOHSCROLL, ID_NAME, s(16), y, tw, s(24), ex=WS_EX_CLIENTEDGE)
            G.SendMessageW(box, EM_LIMITTEXT, profiles.NAME_MAX * 2, None)  # (UTF-16 units: the check counts characters)
            self._add("STATIC", "", SS_NOPREFIX, ID_NAME_STATUS, s(16), y + s(24 + 6), tw, s(18))
            by = self.ch - s(14 + 28)
            self._add("BUTTON", L.t("restore.ok"), WS_TABSTOP | BS_DEFPUSHBUTTON | WS_DISABLED, IDOK,
                      cw - s(16 + 88 + 8 + 88), by, s(88), s(28))
            self._add("BUTTON", L.t("restore.cancel"), WS_TABSTOP, IDCANCEL, cw - s(16 + 88), by, s(88), s(28))
        finally:
            if active:
                _DeactivateActCtx(0, cookie.value)
        self._show(ID_NAME)

    def typed(self) -> str:
        return text_of(self._controls[ID_NAME])

    def check(self) -> bool:
        # Whether the name typed can be used: OK greyed or not, the reason shown or not
        problem = profiles.name_problem(self.typed(), self._taken)
        status = self._controls.get(ID_NAME_STATUS)
        if status:
            _SetWindowTextW(status, "" if problem in ("", "prof.nameEmpty") else L.f(problem, profiles.NAME_MAX))
        if IDOK in self._controls:
            _EnableWindow(self._controls[IDOK], not problem)
        return not problem

    def _finish(self, name) -> None:
        # (its owner enabled again BEFORE this goes: else another app's window comes up over it)
        self.name = name
        if self._owner:
            _EnableWindow(self._owner, True)
        self.destroy()

    def on_message(self, msg, wp, lp):
        if msg == G.WM_COMMAND:
            cid = G.loword(wp)
            if cid == ID_NAME:
                if G.hiword(wp) == EN_CHANGE:
                    self.check()
            elif cid == IDOK:  # (OK, or Enter: only a name that can be used)
                if self.check():
                    self._finish(profiles.clean(self.typed()))
                else:
                    _MessageBeep(0x30)
            elif cid == IDCANCEL:
                self._finish(None)
            return 0
        if msg == G.WM_CLOSE:
            self._finish(None)
            return 0
        return self._paint_message(msg, wp)

    def on_destroyed(self) -> None:
        G.dialogs.discard(self._own)
        if NameWindow.current is self:
            NameWindow.current = None


def ask_name(owner: int = 0, taken=()):
    # Add Profile's name question, modal (over `owner`, if any): the name, or None (cancelled, closed, it can't open,
    # or one is open already: that one comes to the front and gives its own answer)
    if NameWindow.current is not None and NameWindow.current.hwnd:
        G.SetForegroundWindow(NameWindow.current.hwnd)
        return None
    if N.pick_screen(N.screens(), N.cursor_pos()) is None:
        return None
    try:
        win = NameWindow(taken, owner)
    except Exception:  # noqa: BLE001 - the question can't open: no profile is made, never an error
        return None
    if owner:
        _EnableWindow(owner, False)
    try:
        G.run_until(lambda: not win.hwnd)
    finally:
        if owner:
            _EnableWindow(owner, True)
        if win.hwnd:
            win.destroy()  # (the loop ended without an answer: the app is quitting. None made)
    return win.name
