# A full-screen window holding a display mode of its own (a game-stream client's real fullscreen) is
# hidden and shown without WM_SHOWWINDOW, so its app never changes the display mode in a switch (the
# screen would go dark ~1 s each way and the slide be unseen). Every other window keeps ShowWindow.
from __future__ import annotations

import ctypes
import threading
import unittest
from ctypes import wintypes as W
from unittest import mock

from src import native as N

from fakes import FakeWin
from test_desktop_manager import Base, D1

FULL = (0, 0, 1920, 1080)  # FakeWin's first monitor


class QuietSwitches(Base):
    def stream_and_editor(self):
        g = self.win.add("Stream", rect=FULL, holds_mode=True)
        n = self.win.add("Editor")
        m = self.manager()
        m.sync()
        return m, g, n

    def test_a_window_holding_its_display_mode_is_hidden_and_shown_quietly(self):
        m, g, n = self.stream_and_editor()
        self.new_desktop(m)
        self.assertFalse(self.visible(g))
        self.assertFalse(self.visible(n))
        self.assertIn(("quiet hide", g), self.win.calls)
        self.assertNotIn(("show", g, N.SW_HIDE), self.win.calls)
        self.assertIn(("show", n, N.SW_HIDE), self.win.calls)  # (any other window: ShowWindow as before)
        m.switch_relative(-1)
        self.assertTrue(self.visible(g))
        self.assertTrue(self.visible(n))
        self.assertIn(("quiet show", g), self.win.calls)
        self.assertEqual(self.win.windows[g].mode_changes, 0)  # no display mode change either way

    def test_back_and_forth_never_changes_the_mode(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        for _ in range(3):
            m.switch_relative(-1)
            m.switch_relative(+1)
        self.assertFalse(self.visible(g))
        m.switch_relative(-1)
        self.assertTrue(self.visible(g))
        self.assertEqual(self.win.windows[g].mode_changes, 0)

    def test_a_refused_quiet_show_falls_back_to_a_plain_show(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        self.win.quiet_refused = True
        m.switch_relative(-1)
        self.assertTrue(self.visible(g))  # (never left hidden: ShowWindow showed it)
        self.assertIn(("show", g, N.SW_SHOWNA), self.win.calls)

    def test_a_refused_quiet_hide_leaves_it_on_screen_and_not_ours(self):
        m, g, _ = self.stream_and_editor()
        self.win.quiet_refused = True
        self.new_desktop(m)
        self.assertTrue(self.visible(g))
        self.assertNotIn(g, m._hidden)
        self.assertNotIn(g, m._quiet)

    def test_exit_shows_it_quietly(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        m.end()
        self.assertTrue(self.visible(g))
        self.assertIn(("quiet show", g), self.win.calls)
        self.assertEqual(self.win.windows[g].mode_changes, 0)
        self.assertEqual(m._quiet, set())

    def test_a_closed_window_is_forgotten(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        self.assertEqual(m._quiet, {g})
        self.win.close(g)
        m.sync()
        self.assertEqual(m._quiet, set())

    def test_a_window_its_app_shows_again_is_no_longer_quiet(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        self.win.windows[g].visible = True  # (its app showed it on the shown desktop)
        m.sync()
        self.assertNotIn(g, m._quiet)

    def test_a_refused_quiet_show_stays_quiet_for_its_retry(self):
        m, g, _ = self.stream_and_editor()
        self.new_desktop(m)
        self.win.quiet_refused = True
        with mock.patch.object(self.win, "show_window", return_value=False):  # (every show refused)
            m.switch_relative(-1)
        self.assertFalse(self.visible(g))
        self.assertIn(g, m._hidden)
        self.assertIn(g, m._quiet)


class QuietNative(unittest.TestCase):
    # holds_display_mode: full screen + a temporary mode of the same resolution only
    def check(self, rect, now, saved):
        def get_rect(h, p):
            p._obj.left, p._obj.top, p._obj.right, p._obj.bottom = rect
            return 1

        mi = N.MONITORINFOEXW()
        mi.rcMonitor = N.RECT(*FULL)
        mi.szDevice = D1

        def mode(device, which):
            w, h, hz, bpp = now if which == N.ENUM_CURRENT_SETTINGS else saved
            return N.DEVMODEW(dmPelsWidth=w, dmPelsHeight=h, dmDisplayFrequency=hz, dmBitsPerPel=bpp)

        with mock.patch.object(N, "_GetWindowRect", get_rect), \
                mock.patch.object(N, "_MonitorFromWindow", lambda h, f: 1), \
                mock.patch.object(N, "_monitor_info", lambda hmon: mi), \
                mock.patch.object(N, "_display_mode", mode):
            return N.holds_display_mode(0x1234)

    def test_full_screen_over_another_refresh_rate(self):
        self.assertTrue(self.check(FULL, (1920, 1080, 120, 32), (1920, 1080, 144, 32)))

    def test_the_saved_mode_is_no_reason(self):
        self.assertFalse(self.check(FULL, (1920, 1080, 144, 32), (1920, 1080, 144, 32)))

    def test_another_resolution_keeps_showwindow(self):
        self.assertFalse(self.check(FULL, (1280, 720, 120, 32), (1920, 1080, 144, 32)))

    def test_a_window_not_covering_the_monitor(self):
        self.assertFalse(self.check((0, 0, 1920, 1040), (1920, 1080, 120, 32), (1920, 1080, 144, 32)))

    def test_a_maximized_frame_overhanging_the_monitor_counts(self):
        self.assertTrue(self.check((-8, -8, 1928, 1088), (1920, 1080, 120, 32), (1920, 1080, 144, 32)))

    def test_unreadable_settings(self):
        with mock.patch.object(N, "_display_mode", lambda d, w: None):
            self.assertFalse(N.holds_display_mode(0))

    def test_the_real_monitor_is_read(self):
        self.assertEqual(ctypes.sizeof(N.DEVMODEW), 220)
        dev = N.screens()[0].device
        dm = N._display_mode(dev, N.ENUM_CURRENT_SETTINGS)
        self.assertIsNotNone(dm)
        self.assertGreater(dm.dmPelsWidth, 0)


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class QuietRealWindow(unittest.TestCase):
    # A real window of another thread (as another app's would be): the quiet calls hide and show it
    # without WM_SHOWWINDOW; ShowWindow sends it (what the app changes its display mode on)
    def setUp(self):
        u = ctypes.WinDLL("user32")
        k = ctypes.WinDLL("kernel32")
        u.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.CreateWindowExW.restype = W.HWND
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
        u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        u.UnregisterClassW.argtypes = [W.LPCWSTR, W.HINSTANCE]
        self.u, self.got = u, []

        def proc(h, m, wp, lp):
            if m == 0x0018:  # WM_SHOWWINDOW
                self.got.append(wp)
            if m == 0x0002:  # WM_DESTROY
                u.PostQuitMessage(0)
            return u.DefWindowProcW(h, m, wp, lp)

        self.proc = WNDPROC(proc)
        self.inst = k.GetModuleHandleW(None)
        ready, box = threading.Event(), {}

        def ui():
            wc = WNDCLASSW(lpfnWndProc=self.proc, hInstance=self.inst, lpszClassName="DDQuietTest")
            u.RegisterClassW(ctypes.byref(wc))
            # off screen, 1x1, a tool window: nothing to see
            box["h"] = u.CreateWindowExW(0x80 | 0x08000000, "DDQuietTest", "quiet test", 0x80000000 | 0x10000000,
                                         -32000, -32000, 1, 1, None, None, self.inst, None)
            ready.set()
            msg = W.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.DispatchMessageW(ctypes.byref(msg))

        self.thread = threading.Thread(target=ui, daemon=True)
        self.thread.start()
        ready.wait(5)
        self.h = box["h"]

    def tearDown(self):
        self.u.PostMessageW(self.h, 0x0010, 0, 0)  # WM_CLOSE
        self.thread.join(5)
        self.u.UnregisterClassW("DDQuietTest", self.inst)

    def test_no_wm_showwindow(self):
        h = self.h
        self.got.clear()  # (the one its creation sent: WS_VISIBLE)
        self.assertTrue(N.is_window_visible(h))
        self.assertTrue(N.hide_quietly(h))
        self.assertFalse(N.is_window_visible(h))
        self.assertFalse(N.hide_quietly(h))  # (not visible: nothing hidden, as ShowWindow answers)
        self.assertTrue(N.show_quietly(h))
        self.assertTrue(N.is_window_visible(h))
        self.assertEqual(self.got, [])
        N.show_window(h, N.SW_HIDE)
        N.show_window(h, N.SW_SHOWNA)
        self.assertEqual(self.got, [0, 1])  # (ShowWindow: the message the app changes its mode on)


if __name__ == "__main__":
    unittest.main()
