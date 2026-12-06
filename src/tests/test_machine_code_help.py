"""The ? after Machine-code Scan (placed right after the checkbox's text, in the Advanced box, explains without
changing anything) and the sync timer's pace (every second; faster only while windows are settling)."""
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import ctypes
import os
import tempfile
import unittest
from ctypes import wintypes as w
from types import SimpleNamespace
from unittest import mock

from src import strings as L


def rect(h: int) -> tuple[int, int, int, int]:
    r = w.RECT()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(h), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


class HelpButton(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"DISPLAYDESKTOP_DATA": self.tmp.name})
        self.env.start()
        from src import settings
        settings.forget()
        self.settings = settings

    def tearDown(self):
        self.settings.forget()
        self.env.stop()
        self.tmp.cleanup()

    def window(self):
        from src import settings_window as SW
        self.settings.set("ShowAdvanced", True)
        win = SW.SettingsWindow(0)
        self.addCleanup(win.close)
        return SW, win

    def test_right_after_the_checkbox_and_explains(self):
        SW, win = self.window()
        box, help_ = rect(win._controls[SW.ID_MACHINE_CODE]), rect(win._controls[SW.ID_MACHINE_CODE_HELP])
        self.assertEqual(help_[0] - box[2], win._s(4))                  # just after the (narrowed) checkbox
        self.assertEqual((help_[1], help_[3] - help_[1]), (box[1], win._s(SW.HELP_W)))
        self.assertLess(help_[2], rect(win.hwnd)[2])
        self.assertIn(SW.ID_MACHINE_CODE_HELP, SW.IN_BOX)                # (hidden with the Advanced box)
        shown = []
        before = self.settings.get("MachineCode")
        with mock.patch.object(SW.G, "MessageBoxW", lambda *a: shown.append(a) or 1):
            SW.G.SendMessageW(win.hwnd, SW.G.WM_COMMAND, SW.ID_MACHINE_CODE_HELP, None)
        self.assertEqual(len(shown), 1)
        owner, text, title, flags = shown[0]
        self.assertEqual((owner, title, flags), (win.hwnd, "Machine-code Scan", SW.MB_OK | SW.G.MB_ICONINFORMATION))
        self.assertEqual(text, L.t("msg.machineCodeHelp"))
        self.assertEqual(self.settings.get("MachineCode"), before)        # (explaining changes nothing)

    def test_the_text(self):
        text = L.t("msg.machineCodeHelp")
        self.assertTrue(text.startswith("With this on, DisplayDesktop puts a few dozen bytes of x64 machine code"))
        for part in ("Every second it lists every open window", "about 50% less CPU for listing windows",
                     "about 20% less for each check", "greyed out", "removes the code"):
            self.assertIn(part, text)
        self.assertNotIn("2% less", text)
        self.assertEqual(text.count("\n\n"), 1)                          # two paragraphs


class SyncPace(unittest.TestCase):
    def test_every_second_and_faster_only_while_settling(self):
        from src import tray as T
        self.assertEqual((T.SYNC_INTERVAL_MS, T.SETTLE_SYNC_MS), (1000, 250))
        timers = []
        app = SimpleNamespace(_sync_ms=0, mgr=SimpleNamespace(settling=False),
                              set_timer=lambda tid, ms, cb: timers.append((tid, ms)))
        app._on_sync_timer = None
        T.TrayApp._sync_pace(app)
        T.TrayApp._sync_pace(app)                                       # (unchanged: not set again)
        app.mgr.settling = True
        T.TrayApp._sync_pace(app)
        T.TrayApp._sync_pace(app)
        app.mgr.settling = False
        T.TrayApp._sync_pace(app)
        self.assertEqual(timers, [(T.SYNC_TIMER, 1000), (T.SYNC_TIMER, 250), (T.SYNC_TIMER, 1000)])

    def test_the_timer_paces_itself_after_each_sync(self):
        import inspect
        from src import tray as T
        self.assertIn("self._sync_pace()", inspect.getsource(T.TrayApp._on_sync_timer))
        self.assertIn("self._sync_pace()", inspect.getsource(T.TrayApp))   # (also right after the first sync)

    def test_settling_follows_the_windows_being_settled(self):
        from src import desktop_manager as DM
        mgr = DM.DesktopManager.__new__(DM.DesktopManager)
        mgr._settling = {}
        self.assertFalse(mgr.settling)
        mgr._settling[5] = [None, 0, None, 0]
        self.assertTrue(mgr.settling)


if __name__ == "__main__":
    unittest.main()
