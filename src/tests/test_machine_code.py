# Machine-code Scan (Settings > Advanced, off by default): the window list made by a few bytes of x64 machine
# code instead of a ctypes callback per window. Same windows, same order; every fallback to the ctypes path.
from __future__ import annotations

import winlogon_guard  # noqa: F401 (never Windows' real "restart apps" option)

import ctypes
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from src import native as N
from src import settings


def same_lists(make_a, make_b, tries=5):
    # Two live window lists compared: another program may open, close or reorder a window between them.
    for _ in range(tries):
        a, b = make_a(), make_b()
        if a == b:
            return a, b
    return a, b


@unittest.skipUnless(N.is_x64(), "x64 machine code")
class EnumWindows(unittest.TestCase):
    def setUp(self):
        self.addCleanup(N.set_machine_code, False)

    def slow(self):
        N.set_machine_code(False)
        return N.enum_windows()

    def fast(self):
        self.assertTrue(N.set_machine_code(True))
        return N.enum_windows()

    def test_the_same_windows_in_the_same_order(self):
        slow, fast = same_lists(self.slow, self.fast)
        self.assertIsNotNone(N._enum_code)
        self.assertEqual(fast, slow)
        self.assertTrue(fast and all(type(h) is int and h for h in fast))

    def test_more_windows_than_room_lists_them_all(self):
        def small_then_fast():
            self.assertTrue(N.set_machine_code(True))
            small = (ctypes.c_int64 * (2 + 3))()
            small[1] = 3
            N._enum_buf = small
            return N.enum_windows()
        slow, fast = same_lists(self.slow, small_then_fast)
        self.assertEqual(fast, slow, "counted past the end, then listed again with room")
        self.assertGreaterEqual(N._enum_buf[1], len(slow), "the larger buffer is kept")

    def test_a_sign_extended_handle_is_the_same_int_as_everywhere_else(self):
        # Windows may hand a 64-bit handle sign-extended; every other API (c_ssize_t) reads it negative.
        self.assertTrue(N.set_machine_code(True))
        handle = -0x7FFFEDCC  # 0xFFFFFFFF80001234

        def enum(code, addr):
            buf = (ctypes.c_int64 * 3).from_address(addr)
            buf[0], buf[2] = 1, handle
            return 1
        with mock.patch.object(N, "_EnumWindows", side_effect=enum):
            self.assertEqual(N.enum_windows(), [handle])
        self.assertEqual(ctypes.c_ssize_t(0xFFFFFFFF80001234).value, handle, "what H (c_ssize_t) gives")

    def test_a_call_already_running_takes_the_ctypes_path(self):
        self.assertTrue(N.set_machine_code(True))
        self.assertTrue(N._enum_lock.acquire(False))  # (as if another thread were listing)
        try:
            with mock.patch.object(N, "_enum_windows_machine_code", side_effect=AssertionError("not shared")):
                self.assertTrue(N.enum_windows(), "the ctypes path")
        finally:
            N._enum_lock.release()
        self.assertTrue(N._enum_lock.acquire(False), "never left held")
        N._enum_lock.release()

    def test_two_threads_never_share_the_buffer(self):
        import threading
        self.assertTrue(N.set_machine_code(True))
        inside, go_on, used = threading.Event(), threading.Event(), []
        real = N._enum_windows_machine_code

        def slow_machine_code():
            used.append(threading.get_ident())
            inside.set()
            go_on.wait(5)
            return real()
        with mock.patch.object(N, "_enum_windows_machine_code", side_effect=slow_machine_code):
            t = threading.Thread(target=N.enum_windows)
            t.start()
            inside.wait(5)
            self.assertTrue(N.enum_windows(), "meanwhile: the ctypes path")
            go_on.set()
            t.join()
        self.assertEqual(len(used), 1, "only one thread in the machine-code path at a time")

    def test_turned_off_between_the_check_and_the_lock(self):
        # Another thread turns it off after enum_windows saw it on but before it got the lock: the ctypes path,
        # never EnumWindows with a freed (None) callback.
        self.assertTrue(N.set_machine_code(True))
        real = N._enum_lock

        class Racy:
            def acquire(self, blocking=True):
                N._enum_code, N._enum_buf = None, None  # (what set_machine_code(False) leaves)
                return real.acquire(blocking)

            def release(self):
                real.release()
        mem = N._enum_code
        try:
            with mock.patch.object(N, "_enum_lock", Racy()):
                self.assertTrue(N.enum_windows(), "the ctypes path")
        finally:
            N.code_free(mem)

    def test_off_clears_the_buffer_inside_the_lock(self):
        import inspect
        src = inspect.getsource(N.set_machine_code)
        lock_at = src.index("with _enum_lock:")
        self.assertIn("_enum_buf", src[lock_at:src.index("code_free(mem)")])

    def test_off_waits_for_a_listing_in_progress(self):
        self.assertTrue(N.set_machine_code(True))
        self.assertTrue(N._enum_lock.acquire(False))
        import threading
        done = []
        t = threading.Thread(target=lambda: done.append(N.set_machine_code(False)))
        t.start()
        t.join(0.3)
        self.assertEqual(done, [], "not freed while the code is in use")
        N._enum_lock.release()
        t.join(5)
        self.assertEqual(done, [False])

    def test_off_frees_the_code(self):
        self.assertTrue(N.set_machine_code(True))
        mem = N._enum_code
        with mock.patch.object(N, "code_free", wraps=N.code_free) as free:
            self.assertFalse(N.set_machine_code(False))
        free.assert_called_once_with(mem)
        self.assertIsNone(N._enum_code)
        self.assertFalse(N.set_machine_code(False), "off twice: nothing to free")

    def test_on_twice_makes_the_code_once(self):
        with mock.patch.object(N, "code_alloc", wraps=N.code_alloc) as alloc:
            self.assertTrue(N.set_machine_code(True))
            self.assertTrue(N.set_machine_code(True))
        alloc.assert_called_once()


class Fallbacks(unittest.TestCase):
    def setUp(self):
        self.addCleanup(N.set_machine_code, False)

    def test_not_x64_never_on(self):
        with mock.patch.object(N, "is_x64", return_value=False), mock.patch.object(N, "code_alloc") as alloc:
            self.assertFalse(N.set_machine_code(True))
        alloc.assert_not_called()
        self.assertIsNone(N._enum_code)

    def test_the_code_can_t_be_made(self):
        with mock.patch.object(N, "is_x64", return_value=True), \
                mock.patch.object(N, "code_alloc", side_effect=OSError("VirtualAlloc failed")):
            self.assertFalse(N.set_machine_code(True))
        self.assertIsNone(N._enum_code)
        self.assertIsNone(N._enum_buf)
        self.assertTrue(N.enum_windows(), "the ctypes path")

    def test_x64_means_an_amd64_python(self):
        with mock.patch.object(N.sys, "version", "3.10.11 [MSC v.1929 64 bit (ARM64)]"):
            self.assertFalse(N.is_x64(), "native ARM64 Python: x64 code can't run")

    def test_code_alloc_frees_when_it_can_t_be_made_executable(self):
        alloc, protect, free, flush = mock.Mock(return_value=0x1000), mock.Mock(return_value=0), \
            mock.Mock(), mock.Mock()
        with mock.patch.object(N, "_memory", return_value=(alloc, protect, free, flush)), \
                mock.patch.object(N.ctypes, "memmove"):
            with self.assertRaises(OSError):
                N.code_alloc(b"\xc3")
        free.assert_called_once_with(0x1000, 0, 0x8000)
        flush.assert_not_called()


class Declarations(unittest.TestCase):
    def test_get_current_process_is_declared_once(self):
        import inspect
        self.assertNotIn("GetCurrentProcess", inspect.getsource(N._memory), "the pseudo-handle -1 instead")
        self.assertIn("flush(-1,", inspect.getsource(N.code_alloc))


class Code(unittest.TestCase):
    def test_the_bytes(self):
        c = N.ENUM_CODE
        self.assertEqual(len(c), 35)
        self.assertEqual(c[7:9], bytes.fromhex("7311"), "jae to the 'full' path")
        self.assertEqual(9 + 0x11, 0x1A)
        self.assertEqual(c[0x1A:0x1D], bytes.fromhex("48FF02"), "full: count only")
        self.assertEqual((c[0x19], c[-1]), (0xC3, 0xC3), "both paths return")
        self.assertEqual(c[0x14:0x19], c[0x1D:0x22], "both return 1 (go on)")


class Setting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dd-mc-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(settings, "_path", return_value=os.path.join(self.tmp, "display.desktop.settings.json"))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(N.set_machine_code, False)

    def test_off_by_default(self):
        self.assertFalse(settings.get("MachineCode"))

    def test_the_checkbox_stores_what_took_effect(self):
        from src import settings_window as SW
        from src import strings as L
        with mock.patch.object(SW.console, "log"), mock.patch.object(SW.N, "set_machine_code", return_value=False), \
                mock.patch.object(SW.G, "message_box") as box:
            self.assertIs(SW.SettingsWindow._set_machine_code(True), False, "couldn't be used: shown off")
        self.assertEqual(box.call_args.args[0], L.t("msg.machineCodeFail"), "told why it unticked itself")
        self.assertFalse(settings.get("MachineCode"))
        with mock.patch.object(SW.console, "log") as log, mock.patch.object(SW.N, "set_machine_code", return_value=True), \
                mock.patch.object(SW.G, "message_box") as box:
            self.assertIs(SW.SettingsWindow._set_machine_code(True), True)
            SW.SettingsWindow._set_machine_code(False)
            SW.SettingsWindow._set_machine_code(True)
        box.assert_not_called()
        self.assertTrue(settings.get("MachineCode"))
        self.assertIn("Machine-code Scan: on.", log.call_args.args[0])
        self.assertEqual(L.t("settings.machineCode"), "Machine-code Scan (Faster && Experimental)", "'&&' shows '&'")

    def test_greyed_where_x64_code_can_t_run(self):
        import inspect
        from src import settings_window as SW
        src = inspect.getsource(SW.SettingsWindow.__init__)
        at = src.index('"settings.machineCode"')
        self.assertIn("(0 if N.is_x64() else WS_DISABLED)", src[at:at + 200])

    def test_the_dialog_fits_a_small_screen(self):
        # Advanced shown, 100 % scaling: the whole dialog fits a 1280x720 work area (672 px tall: a 48-px
        # taskbar), and it opens never above the work area.
        import inspect
        from src import settings_window as SW
        dlg = SimpleNamespace(_s=lambda v: int(round(v)), _dpi=96)
        ch = SW.SettingsWindow._client_height(dlg, True)
        w, h = SW.SettingsWindow._outer(dlg, 340, ch)
        self.assertLessEqual(h, 672, f"outer height {h}")
        self.assertIn("max(t, (t + b - h) // 2)", inspect.getsource(SW.SettingsWindow.__init__))

    def test_settings_files_got_a_new_revision(self):
        import inspect
        from src import paths
        self.assertGreaterEqual(paths.FORMAT, 7)
        self.assertIs(paths.MIGRATIONS[6], paths._from_6)
        self.assertIn("MachineCode", inspect.getsource(paths._from_6))

    def test_in_the_advanced_box_above_show_console(self):
        import inspect
        from src import settings_window as SW
        self.assertIn(SW.ID_MACHINE_CODE, SW.IN_BOX)
        src = inspect.getsource(SW.SettingsWindow.__init__)
        self.assertLess(src.index('"settings.rememberKey"'), src.index('"settings.machineCode"'))
        self.assertLess(src.index('"settings.machineCode"'), src.index('"settings.console"'))
        self.assertLess(src.index('"settings.console"'), src.index('"settings.update"'))

    def test_the_tray_applies_it_and_stores_off_what_can_t_be_used(self):
        from src import tray as T
        settings.set("MachineCode", True)
        with mock.patch.object(T.N, "set_machine_code", return_value=False) as use:
            T.TrayApp._machine_code()
        use.assert_called_once_with(True)
        self.assertFalse(settings.get("MachineCode"))
        settings.set("MachineCode", True)
        with mock.patch.object(T.N, "set_machine_code", return_value=True):
            T.TrayApp._machine_code()
        self.assertTrue(settings.get("MachineCode"))
        mgr = SimpleNamespace(restore_apps=False, set_previews=mock.Mock(), settle_ms=1000)
        with mock.patch.object(T.gpu, "set_enabled"), mock.patch.object(T.shortcut, "set_enabled"), \
                mock.patch.object(T.console, "is_open", return_value=False), \
                mock.patch.object(T.N, "set_machine_code", return_value=True) as use:
            T.TrayApp._apply_options(SimpleNamespace(mgr=mgr))
        use.assert_called_once_with(True)

    def test_applied_at_start_before_the_first_sync(self):
        # A statement (not text in a comment), before the start's first sync (`self._start()`).
        import ast
        import inspect
        import textwrap
        from src import tray as T
        body = ast.parse(textwrap.dedent(inspect.getsource(T.TrayApp.__init__))).body[0]
        calls = [ast.unparse(n.value) for n in ast.walk(body) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)]
        self.assertIn("self._machine_code()", calls)
        self.assertLess(calls.index("self._machine_code()"), calls.index("self._start()"))


if __name__ == "__main__":
    unittest.main()
