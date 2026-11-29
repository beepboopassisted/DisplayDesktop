"""Preview downscale: WIC's Fant scaler (area averaging) over the captured pixels, into the 24-bit preview; the
same look as GDI's HALFTONE StretchBlt, which stays the fallback. Real WIC and GDI on synthetic images."""
from __future__ import annotations

import ctypes
import threading
import unittest
from unittest import mock

from src import gui as G
from src import snapshots as S


def dib32(w, h, pixel):
    """A 32-bit top-down DIB filled by pixel(x, y) -> (b, g, r)."""
    hbm, bits = G.create_dib(w, h, 32)
    raw = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            i = (y * w + x) * 4
            raw[i:i + 3] = bytes(pixel(x, y))
    ctypes.memmove(bits, bytes(raw), len(raw))
    return hbm, bits


def pixels24(bits, w, h):
    stride = (w * 3 + 3) & ~3
    raw = ctypes.string_at(bits, stride * h)
    return [raw[y * stride + x * 3:y * stride + x * 3 + 3] for y in range(h) for x in range(w)]


def halftone(src_hbm, crop, dw, dh):
    small, sbits = G.create_dib(dw, dh, 24)
    screen = G.GetDC(0)
    a, b = G.CreateCompatibleDC(screen), G.CreateCompatibleDC(screen)
    G.ReleaseDC(0, screen)
    oa, ob = G.SelectObject(a, src_hbm), G.SelectObject(b, small)
    G.SetStretchBltMode(b, G.HALFTONE)
    G.SetBrushOrgEx(b, 0, 0, None)
    x, y, w, h = crop
    G.StretchBlt(b, 0, 0, dw, dh, a, x, y, w, h, G.SRCCOPY)
    G.SelectObject(a, oa)
    G.SelectObject(b, ob)
    G.DeleteDC(a)
    G.DeleteDC(b)
    return small, sbits


class Scale(unittest.TestCase):
    def setUp(self):
        self.addCleanup(S.wic_release)  # (this thread's WIC: never left to later tests)

    def test_the_same_look_as_halftone(self):
        # text-like content: thin dark strokes on a light background, and colour bands
        def px(x, y):
            if (x % 7 == 0 or y % 9 == 0) and x < 300:
                return (30, 30, 30)
            return ((x * 3) % 256, (y * 5) % 256, 200)
        src, bits = dib32(600, 300, px)
        self.addCleanup(G.DeleteObject, src)
        small, sbits = G.create_dib(120, 60, 24)
        self.addCleanup(G.DeleteObject, small)
        self.assertTrue(S.wic_scale(bits, 600 * 4, (0, 0, 600, 300), sbits, 120, 60))
        ref, rbits = halftone(src, (0, 0, 600, 300), 120, 60)
        self.addCleanup(G.DeleteObject, ref)
        a, b = pixels24(sbits, 120, 60), pixels24(rbits, 120, 60)
        diff = sum(abs(p - q) for pa, pb in zip(a, b) for p, q in zip(pa, pb)) / (120 * 60 * 3)
        self.assertLess(diff, 6, f"mean difference {diff:.2f} of 255: area averaging like HALFTONE")
        self.assertGreater(len(set(a)), 50, "a real picture, not one colour")

    def test_only_the_crop_is_read(self):
        # left half red, right half blue: the crop of the right half gives blue only
        src, bits = dib32(200, 100, lambda x, y: (0, 0, 255) if x < 100 else (255, 0, 0))
        self.addCleanup(G.DeleteObject, src)
        small, sbits = G.create_dib(25, 25, 24)
        self.addCleanup(G.DeleteObject, small)
        self.assertTrue(S.wic_scale(bits, 200 * 4, (100, 0, 100, 100), sbits, 25, 25))
        self.assertEqual(set(pixels24(sbits, 25, 25)), {bytes((255, 0, 0))})

    def test_odd_preview_widths_keep_their_row_padding(self):
        src, bits = dib32(90, 30, lambda x, y: (10, 200, 30))
        self.addCleanup(G.DeleteObject, src)
        small, sbits = G.create_dib(31, 10, 24)  # 93 bytes a row, padded to 96
        self.addCleanup(G.DeleteObject, small)
        self.assertTrue(S.wic_scale(bits, 90 * 4, (0, 0, 90, 30), sbits, 31, 10))
        self.assertEqual(set(pixels24(sbits, 31, 10)), {bytes((10, 200, 30))})


class Fallback(unittest.TestCase):
    def setUp(self):
        self.addCleanup(S.wic_release)

    def test_no_wic_means_halftone(self):
        with mock.patch.object(S, "_wic_factory", return_value=0):
            self.assertFalse(S.wic_scale(1, 4, (0, 0, 1, 1), 1, 1, 1))

    def test_a_failed_step_releases_what_was_made(self):
        S._wic_factory()
        released = []
        real = S._call

        def call(obj, name, *args):
            if name == "release":
                released.append(obj)
            if name == "scale_init":
                return -2147024809  # E_INVALIDARG: as if the scaler refused
            return real(obj, name, *args)
        src, bits = dib32(20, 20, lambda x, y: (1, 2, 3))
        self.addCleanup(G.DeleteObject, src)
        small, sbits = G.create_dib(5, 5, 24)
        self.addCleanup(G.DeleteObject, small)
        with mock.patch.object(S, "_call", call):
            self.assertFalse(S.wic_scale(bits, 80, (0, 0, 20, 20), sbits, 5, 5))
        self.assertEqual(len(released), 1, "the scaler made before the refusal is released")

    def test_one_factory_per_thread_made_once(self):
        first = S._wic_factory()
        self.assertTrue(first, "WIC is on every Windows 11")
        self.assertEqual(S._wic_factory(), first)
        other = []

        def run():
            other.append(S._wic_factory())
            S.wic_release()
            other.append(getattr(S._wic, "factory", None))
        t = threading.Thread(target=run)
        t.start()
        t.join()
        self.assertTrue(other[0])
        self.assertNotEqual(other[0], first, "another thread: its own factory")
        self.assertIsNone(other[1], "released when that thread is done with it")

    def test_a_factory_that_can_t_be_made_is_not_tried_again(self):
        out = []

        def run():
            from src import shortcut as SH
            with mock.patch.object(SH, "_CoCreateInstance", return_value=-2147221164) as make:  # REGDB_E_CLASSNOTREG
                out.append((S._wic_factory(), S._wic_factory(), make.call_count))
            S.wic_release()
        t = threading.Thread(target=run)
        t.start()
        t.join()
        self.assertEqual(out, [(0, 0, 1)])


class NoCopy(unittest.TestCase):
    """WIC reads the capture through our own IWICBitmapSource (rows copied on request): never a copy of the
    whole capture (CreateBitmapFromMemory: +33 MB for a 4K window)."""

    def test_no_whole_capture_copy(self):
        import inspect
        api = S._wic_calls()
        self.assertNotIn("from_memory", api)
        self.assertNotIn("from_memory", inspect.getsource(S.wic_scale))

    def copy(self, rect, stride, size, src_w=4, src_h=3):
        data = bytes(range(src_w * src_h * 4))
        cap = ctypes.create_string_buffer(data, len(data))
        api = S._wic_calls()
        src = S._Source(ctypes.addressof(api["source_vtbl"]), ctypes.addressof(cap), src_w * 4, src_w, src_h)
        out = ctypes.create_string_buffer(max(size, 1))
        prc = (ctypes.c_int * 4)(*rect) if rect is not None else None
        hr = S._source_copy_pixels(ctypes.addressof(src), prc, stride, size, ctypes.addressof(out))
        return hr, out.raw[:size], data

    def test_rows_on_request(self):
        hr, out, data = self.copy((1, 1, 2, 2), 8, 16)
        self.assertEqual(hr, S.S_OK)
        self.assertEqual(out, data[20:28] + data[36:44], "rows 1-2, pixels 1-2")
        hr, out, data = self.copy(None, 16, 48)
        self.assertEqual((hr, out), (S.S_OK, data), "no rectangle: all of it")

    def test_never_outside_the_capture_nor_past_the_buffer(self):
        for rect, stride, size in (((3, 0, 2, 1), 8, 8), ((0, 2, 1, 2), 4, 8), ((-1, 0, 1, 1), 4, 4),
                                   ((0, 0, 2, 2), 4, 16), ((0, 0, 2, 2), 8, 15)):
            self.assertEqual(self.copy(rect, stride, size)[0], S.E_INVALIDARG, (rect, stride, size))

    def test_a_python_error_is_never_success(self):
        api = S._wic_calls()
        with mock.patch.object(S._Source, "from_address", side_effect=RuntimeError("boom")):
            self.assertEqual(S._source_copy_pixels(1, None, 4, 4, 1), S.E_FAIL)
            w, h = ctypes.c_uint(), ctypes.c_uint()
            self.assertEqual(api["size"](1, ctypes.pointer(w), ctypes.pointer(h)), S.E_FAIL, "GetSize")
        with mock.patch.object(S.ctypes, "string_at", side_effect=RuntimeError("boom")):
            self.assertEqual(api["query"](1, 2, ctypes.pointer(ctypes.c_void_p())), S.E_FAIL, "QueryInterface")
        with mock.patch.object(S.ctypes, "memmove", side_effect=RuntimeError("boom")):
            self.assertEqual(api["pixel_format"](1, 2), S.E_FAIL, "GetPixelFormat")


class Take(unittest.TestCase):
    """take(): WIC on the worker thread (the crop of the visible frame, the capture's stride), HALFTONE on the
    main thread (no WIC setup on a switch's key path) and whenever WIC fails, also by raising."""
    W, H, FRAME = 600, 400, (7, 0, 593, 393)

    def setUp(self):
        def px(x, y):
            return (200, 30, 30) if x < 7 or x >= 593 or y >= 393 else ((x * 3) % 256, (y * 5) % 256, 120)
        self.src, _ = dib32(self.W, self.H, px)
        self.addCleanup(G.DeleteObject, self.src)
        self.snaps = S.WindowSnapshots()

    def _print(self, _h, dc):
        src = G.CreateCompatibleDC(dc)
        old = G.SelectObject(src, self.src)
        G.BitBlt(dc, 0, 0, self.W, self.H, src, 0, 0, G.SRCCOPY)
        G.SelectObject(src, old)
        G.DeleteDC(src)
        return True

    def take(self, on_worker, **patches):
        out = []
        with mock.patch.object(S.N, "is_window_visible", return_value=1), \
                mock.patch.object(S.N, "is_iconic", return_value=0), mock.patch.object(S.N, "is_hung", return_value=0), \
                mock.patch.object(S.N, "get_window_rect", return_value=(0, 0, self.W, self.H)), \
                mock.patch.object(S.N, "get_visible_frame", return_value=self.FRAME), \
                mock.patch.object(S.N, "print_window", side_effect=self._print), \
                mock.patch.object(S, "wic_scale", **patches) as scale:
            if on_worker:
                def run():
                    out.append(self.snaps.take(42))
                    S.wic_release()
                t = threading.Thread(target=run)
                t.start()
                t.join()
            else:
                out.append(self.snaps.take(42))
        shot = out[0]
        if shot is not None:
            self.addCleanup(G.DeleteObject, shot.hbm)
        return shot, scale

    def preview_bytes(self, shot):
        stride = (shot.w * 3 + 3) & ~3
        got = ctypes.create_string_buffer(stride * shot.h)
        bi = G.BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(G.BITMAPINFOHEADER)
        bi.bmiHeader.biWidth, bi.bmiHeader.biHeight = shot.w, -shot.h
        bi.bmiHeader.biPlanes, bi.bmiHeader.biBitCount = 1, 24
        dc = G.GetDC(0)
        ctypes.windll.gdi32.GetDIBits(ctypes.c_void_p(dc), ctypes.c_void_p(shot.hbm), 0, shot.h, got,
                                      ctypes.byref(bi), 0)
        G.ReleaseDC(0, dc)
        return got.raw

    def test_the_worker_scales_the_frame_with_wic(self):
        shot, scale = self.take(True, wraps=S.wic_scale)
        self.assertIsNotNone(shot)
        args = scale.call_args.args
        self.assertEqual((args[1], args[2]), (self.W * 4, (7, 0, 586, 393)), "the capture's stride, the visible frame")
        self.assertEqual((args[4], args[5]), (shot.w, shot.h))
        self.assertEqual((shot.w, shot.h), (480, int(393 * 480 / 586)))
        # the same pixels as WIC scaling that frame directly, and nothing of the borders
        full, fbits = G.create_dib(self.W, self.H)
        self.addCleanup(G.DeleteObject, full)
        dc = G.CreateCompatibleDC(0)
        old = G.SelectObject(dc, full)
        self._print(42, dc)
        G.SelectObject(dc, old)
        G.DeleteDC(dc)
        ref, rbits = G.create_dib(shot.w, shot.h, 24)
        self.addCleanup(G.DeleteObject, ref)
        self.assertTrue(S.wic_scale(fbits, self.W * 4, (7, 0, 586, 393), rbits, shot.w, shot.h))
        stride = (shot.w * 3 + 3) & ~3
        self.assertEqual(self.preview_bytes(shot), ctypes.string_at(rbits, stride * shot.h))
        self.assertNotIn(bytes((200, 30, 30)), set(pixels24(rbits, shot.w, shot.h)))

    def test_the_main_thread_keeps_halftone(self):
        shot, scale = self.take(False, wraps=S.wic_scale)
        self.assertIsNotNone(shot)
        scale.assert_not_called()

    def halftone_of_frame(self, shot):
        ref, rbits = halftone(self.src, (7, 0, 586, 393), shot.w, shot.h)
        self.addCleanup(G.DeleteObject, ref)
        return ctypes.string_at(rbits, ((shot.w * 3 + 3) & ~3) * shot.h)

    def test_wic_raising_still_gives_a_preview(self):
        shot, scale = self.take(True, side_effect=OSError("access violation"))
        scale.assert_called_once()
        self.assertIsNotNone(shot, "HALFTONE instead")
        self.assertEqual(self.preview_bytes(shot), self.halftone_of_frame(shot), "HALFTONE of the visible frame")

    def test_wic_refusing_still_gives_a_preview(self):
        shot, scale = self.take(True, return_value=False)
        self.assertIsNotNone(shot)
        self.assertEqual(self.preview_bytes(shot), self.halftone_of_frame(shot))


if __name__ == "__main__":
    unittest.main()
