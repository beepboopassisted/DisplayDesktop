"""Last-seen images of windows, used as previews in the overview for windows on inactive desktops.
Windows cannot draw live previews of hidden windows, so each window is captured (PrintWindow) just
before it is hidden. Images are scaled down (longest side 480 px) and kept in memory only: never
written to disk or sent anywhere.

Captures are taken in the background (`refresh`: one worker thread, one window at a time), so a
switch rarely waits on one: the manager decides which windows and when, and installs the results on
its own thread (`collect`); the store itself is only changed on that thread.
"""
from __future__ import annotations

import ctypes
import threading
import time

from . import gui as G
from . import native as N

MAX_SIDE = 480
REFRESH_GAP_S = 0.05  # pause between two background captures

# The downscale of a capture to its preview: WIC's scaler (Windows Imaging Component, Fant: area averaging,
# the same look as GDI's HALFTONE; the linear filter broke small text) reading the captured pixels IN PLACE
# through a small IWICBitmapSource of ours (_Source: WIC asks it for rows and they are copied straight from
# the capture; CreateBitmapFromMemory would copy the whole capture first: +33 MB for a 4K window). ~26 Mcyc
# for a 4K window where HALFTONE takes ~35+ (the preview of the window in use is retaken every
# PREVIEW_FRESH_S). Off the main thread only (take: the worker's background captures; a capture during a
# switch on the main thread keeps HALFTONE: no WIC setup, ~5 ms, on the key path). One WIC factory per thread
# (COM initialized there as an STA, like the rest of DisplayDesktop's COM; kept for the thread's life,
# `wic_release` ends it); any WIC failure, also one that raises → the HALFTONE StretchBlt, as before.
WIC_FANT = 3  # WICBitmapInterpolationModeFant
CLSID_WICImagingFactory = "{cacaf262-9370-4615-a13b-9f5539da4c0a}"
IID_IWICImagingFactory = "{ec5ec8a9-c395-4314-9c77-54d7a935ff70}"
IID_IUnknown = "{00000000-0000-0000-c000-000000000046}"
IID_IWICBitmapSource = "{00000120-a8f2-4877-ba0a-fd2b6645fb94}"
PF_32BGR = "{6fddc324-4e03-4bfe-b185-3d77768dc90e}"  # GUID_WICPixelFormat32bppBGR (a capture: BGRA, alpha unused)
PF_24BGR = "{6fddc324-4e03-4bfe-b185-3d77768dc90c}"  # GUID_WICPixelFormat24bppBGR (a preview)
S_OK, E_NOINTERFACE, E_INVALIDARG, E_FAIL = 0, -2147467262, -2147024809, -2147467259
WINCODEC_ERR_PALETTEUNAVAILABLE = -2003292347
_MAIN = threading.main_thread().ident  # (captures on it keep GDI's HALFTONE)
_wic = threading.local()  # .factory: the thread's IWICImagingFactory pointer (0: WIC can't be used here)
_wic_api = None


class _Source(ctypes.Structure):
    """Our IWICBitmapSource: its vtable, then the capture's crop it serves (pixels, row stride, size)."""
    _fields_ = [("vtbl", ctypes.c_void_p), ("bits", ctypes.c_void_p), ("stride", ctypes.c_ssize_t),
                ("w", ctypes.c_int), ("h", ctypes.c_int)]


def _source_copy_pixels(this, prc, stride, size, buf) -> int:
    """IWICBitmapSource::CopyPixels: the rows WIC asks for, copied from the capture (never outside it, never
    past the caller's buffer)."""
    try:
        src = _Source.from_address(this)
        if prc:
            x, y, w, h = prc[0], prc[1], prc[2], prc[3]
        else:
            x, y, w, h = 0, 0, src.w, src.h
        n = w * 4
        if x < 0 or y < 0 or w < 0 or h < 0 or x + w > src.w or y + h > src.h or not buf or \
                (h and (stride < n or size < stride * (h - 1) + n)):
            return E_INVALIDARG
        at, step, move = src.bits + y * src.stride + x * 4, src.stride, ctypes.memmove
        for i in range(h):
            move(buf + i * stride, at + i * step, n)
        return S_OK
    except Exception:  # noqa: BLE001 - never S_OK with rows not copied
        return E_FAIL


def _wic_calls():
    """The COM calls used, by vtable slot (made once): factory CreateFormatConverter 10, CreateBitmapScaler 11;
    scaler/converter Initialize 8, CopyPixels 7; Release 2; the GUIDs; and _Source's vtable (callbacks shared
    by every capture and thread: they keep no state of their own)."""
    global _wic_api
    if _wic_api is None:
        from ctypes import POINTER, WINFUNCTYPE, c_double, c_int, c_long, c_uint, c_ulong, c_void_p
        from .shortcut import GUID
        pp = POINTER(c_void_p)
        known = (bytes(GUID.of(IID_IUnknown)), bytes(GUID.of(IID_IWICBitmapSource)))
        pf32 = GUID.of(PF_32BGR)

        def guarded(fn):
            """A COM callback that never reports success after a Python error (ctypes would return 0: S_OK)."""
            def call(*args):
                try:
                    return fn(*args)
                except Exception:  # noqa: BLE001
                    return E_FAIL
            return call

        @guarded
        def query(this, riid, out):
            if not out:
                return E_INVALIDARG
            if riid and ctypes.string_at(riid, 16) in known:
                out[0] = this
                return S_OK
            out[0] = None
            return E_NOINTERFACE

        @guarded
        def size(this, pw, ph):
            if not pw or not ph:
                return E_INVALIDARG
            src = _Source.from_address(this)
            pw[0], ph[0] = src.w, src.h
            return S_OK

        @guarded
        def pixel_format(this, out):
            if not out:
                return E_INVALIDARG
            ctypes.memmove(out, ctypes.byref(pf32), 16)
            return S_OK

        @guarded
        def resolution(this, x, y):
            if not x or not y:
                return E_INVALIDARG
            x[0] = y[0] = 96.0
            return S_OK

        ref = WINFUNCTYPE(c_ulong, c_void_p)
        fns = (WINFUNCTYPE(c_long, c_void_p, c_void_p, pp)(query), ref(lambda this: 1), ref(lambda this: 1),
               WINFUNCTYPE(c_long, c_void_p, POINTER(c_uint), POINTER(c_uint))(size),
               WINFUNCTYPE(c_long, c_void_p, c_void_p)(pixel_format),
               WINFUNCTYPE(c_long, c_void_p, POINTER(c_double), POINTER(c_double))(resolution),
               WINFUNCTYPE(c_long, c_void_p, c_void_p)(lambda this, p: WINCODEC_ERR_PALETTEUNAVAILABLE),
               WINFUNCTYPE(c_long, c_void_p, POINTER(c_int), c_uint, c_uint, c_void_p)(_source_copy_pixels))
        _wic_api = {
            "scaler": (11, WINFUNCTYPE(c_long, c_void_p, pp)),
            "converter": (10, WINFUNCTYPE(c_long, c_void_p, pp)),
            "scale_init": (8, WINFUNCTYPE(c_long, c_void_p, c_void_p, c_uint, c_uint, c_int)),
            "convert_init": (8, WINFUNCTYPE(c_long, c_void_p, c_void_p, c_void_p, c_int, c_void_p, c_double, c_int)),
            "copy": (7, WINFUNCTYPE(c_long, c_void_p, c_void_p, c_uint, c_uint, c_void_p)),
            "release": (2, WINFUNCTYPE(c_ulong, c_void_p)),
            "guids": (pf32, GUID.of(PF_24BGR), GUID.of(CLSID_WICImagingFactory), GUID.of(IID_IWICImagingFactory)),
            "source_fns": fns,  # (kept alive: WIC calls them)
            "query": query, "size": size, "pixel_format": pixel_format, "resolution": resolution,  # (tests)
            "source_vtbl": (c_void_p * len(fns))(*[ctypes.cast(fn, c_void_p).value for fn in fns]),
        }
    return _wic_api


def _call(obj: int, name: str, *args):
    slot, proto = _wic_api[name]
    vtbl = ctypes.c_void_p.from_address(obj).value
    return proto(ctypes.c_void_p.from_address(vtbl + slot * ctypes.sizeof(ctypes.c_void_p)).value)(obj, *args)


def _wic_factory() -> int:
    """This thread's WIC factory (0: WIC can't be used: the HALFTONE StretchBlt then)."""
    f = getattr(_wic, "factory", None)
    if f is None:
        f = 0
        try:
            from .shortcut import COINIT_APARTMENTTHREADED, RPC_E_CHANGED_MODE, _CoCreateInstance, _CoInitializeEx
            api = _wic_calls()
            hr = _CoInitializeEx(None, COINIT_APARTMENTTHREADED)  # (kept: the factory lives with the thread)
            _wic.com = hr >= 0  # (ours to end: wic_release)
            if hr >= 0 or hr == RPC_E_CHANGED_MODE:
                p = ctypes.c_void_p()
                _, _, clsid, iid = api["guids"]
                if _CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(p)) >= 0 and p.value:
                    f = p.value
        except Exception:  # noqa: BLE001 - no WIC: GDI's StretchBlt
            f = 0
        _wic.factory = f
    return f


def wic_release() -> None:
    """Ends this thread's WIC (its factory, and COM if it was started for it). For a thread that ends; the
    preview worker keeps its own for the app's life."""
    f = getattr(_wic, "factory", None)
    if f:
        _call(f, "release")
    if getattr(_wic, "com", False):
        from .shortcut import _CoUninitialize
        _CoUninitialize()
    _wic.factory, _wic.com = None, False


def wic_scale(bits: int, stride: int, crop, dst_bits: int, dw: int, dh: int) -> bool:
    """Downscales the crop (x, y, w, h) of a 32-bit capture (`bits`, `stride` bytes a row) into a 24-bit
    top-down DIB's pixels (`dst_bits`, dw x dh), reading the capture in place. False (nothing written that
    is used) when WIC can't."""
    f = _wic_factory()
    if not f:
        return False
    x, y, w, h = crop
    api = _wic_api
    src = _Source(ctypes.addressof(api["source_vtbl"]), bits + y * stride + x * 4, stride, w, h)
    made = []
    try:
        scaler, conv = ctypes.c_void_p(), ctypes.c_void_p()
        if _call(f, "scaler", ctypes.byref(scaler)) < 0 or not scaler.value:
            return False
        made.append(scaler.value)
        if _call(scaler.value, "scale_init", ctypes.addressof(src), dw, dh, WIC_FANT) < 0:
            return False
        if _call(f, "converter", ctypes.byref(conv)) < 0 or not conv.value:
            return False
        made.append(conv.value)
        if _call(conv.value, "convert_init", scaler.value, ctypes.byref(api["guids"][1]), 0, None, 0.0, 0) < 0:
            return False
        dst_stride = (dw * 3 + 3) & ~3  # (24-bit DIB rows are padded to 4 bytes)
        return _call(conv.value, "copy", None, dst_stride, dst_stride * dh, dst_bits) >= 0
    finally:
        for obj in reversed(made):  # (before `src` goes: they may hold it)
            _call(obj, "release")


class Shot:
    __slots__ = ("hbm", "w", "h", "at")

    def __init__(self, hbm: int, w: int, h: int, at: float = 0.0):
        self.hbm, self.w, self.h, self.at = hbm, w, h, at  # at: time.monotonic() of the capture


def _looks_blank(bits: int, stride_px: int, crop) -> bool:
    """Some apps answer PrintWindow with an all-black (or empty) image; treat it as no preview.
    Samples an 8x8 grid. Alpha is ignored: GDI rendering leaves it 0 even for real content."""
    left, top, w, h = crop
    steps = 8
    buf = ctypes.cast(bits, ctypes.POINTER(ctypes.c_uint32))
    for i in range(steps):
        for j in range(steps):
            x = left + w * (2 * i + 1) // (2 * steps)
            y = top + h * (2 * j + 1) // (2 * steps)
            if buf[y * stride_px + x] & 0x00FFFFFF:
                return False
    return True


class WindowSnapshots:
    def __init__(self):
        self._shots: dict[int, Shot] = {}
        self._failed: dict[int, float] = {}  # window -> time.monotonic() its last capture gave nothing
        self._lock = threading.Lock()
        self._wanted: list[int] = []  # background captures still to take
        self._done: list[tuple[int, float, "Shot | None"]] = []  # (window, perf_counter at its start, shot)
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._hold_until = 0.0  # perf_counter: no background capture starts before (a slide runs)

    def get(self, h: int) -> Shot | None:
        return self._shots.get(h)

    def failed_recently(self, h: int, within_s: float) -> bool:
        """The window's last capture, less than `within_s` ago, gave no preview."""
        t = self._failed.get(h)
        return t is not None and time.monotonic() - t < within_s

    def capture(self, h: int) -> None:
        """Captures the window's current content now. Minimized and hung windows are skipped."""
        self._store(h, self.take(h))

    def _store(self, h: int, shot: Shot | None) -> None:
        if shot is None:
            self._failed[h] = time.monotonic()
            return
        self._failed.pop(h, None)
        prev = self._shots.pop(h, None)
        if prev:
            G.DeleteObject(prev.hbm)
        self._shots[h] = shot

    def refresh(self, hs: list[int]) -> None:
        """Background: captures these windows one by one on the worker thread (replaces the list not
        taken yet). The results wait for `collect`."""
        with self._lock:
            self._wanted = list(hs)
        if hs:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="DisplayDesktop previews", daemon=True)
                self._thread.start()
            self._wake.set()

    def hold(self, seconds: float) -> None:
        """No background capture starts for that long (a slide: its frames must not wait on DWM)."""
        self._hold_until = max(self._hold_until, time.perf_counter() + seconds)

    def collect(self, keep) -> None:
        """Installs the background captures finished so far for which keep(h, started) is true (the
        window was not hidden meanwhile: a capture of a window being hidden can be half drawn)."""
        with self._lock:
            done, self._done = self._done, []
        for h, started, shot in done:
            if keep(h, started):
                self._store(h, shot)
            elif shot is not None:
                G.DeleteObject(shot.hbm)

    def _work(self) -> None:
        while True:
            self._wake.wait()
            wait = self._hold_until - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
                continue
            with self._lock:
                if not self._wanted:
                    self._wake.clear()
                    continue
                h = self._wanted.pop(0)
            started = time.perf_counter()
            shot = self.take(h)
            with self._lock:
                self._done.append((h, started, shot))
            time.sleep(REFRESH_GAP_S)

    def take(self, h: int) -> Shot | None:
        """The window's current content as a new preview (None: minimized, hung, blank or failed).
        Any thread. Off the main thread it scales with WIC, which keeps a WIC factory and COM (STA) on that
        thread for its life: a thread that ends calls `wic_release()` first (the preview worker never ends)."""
        if not N.is_window_visible(h) or N.is_iconic(h) or N.is_hung(h):
            return None
        wr, fr = N.get_window_rect(h), N.get_visible_frame(h)
        if wr is None or fr is None:
            return None
        ww, wh = wr[2] - wr[0], wr[3] - wr[1]
        if ww <= 0 or wh <= 0 or ww > 16384 or wh > 16384:
            return None

        screen = G.GetDC(0)
        mem = G.CreateCompatibleDC(screen)
        G.ReleaseDC(0, screen)
        full, bits = G.create_dib(ww, wh)
        small = 0
        try:
            if not full or not bits:
                return None
            old = G.SelectObject(mem, full)
            try:
                if not N.print_window(h, mem):
                    return None
                # Crop the invisible resize borders, keep only the visible frame
                cl, ct = max(0, fr[0] - wr[0]), max(0, fr[1] - wr[1])
                cr, cb = min(ww, fr[2] - wr[0]), min(wh, fr[3] - wr[1])
                cw, chh = cr - cl, cb - ct
                if cw <= 0 or chh <= 0 or _looks_blank(bits, ww, (cl, ct, cw, chh)):
                    return None
                scale = min(1.0, MAX_SIDE / max(cw, chh))
                sw, sh = max(1, int(cw * scale)), max(1, int(chh * scale))
                # (kept while the window is hidden: 24-bit, a quarter less memory than 32-bit; only its
                # colours are ever drawn, so the preview looks the same)
                small, small_bits = G.create_dib(sw, sh, 24)
                if not small or not small_bits:
                    return None
                done = False
                if threading.get_ident() != _MAIN:  # (WIC off the main thread only: see wic_scale)
                    try:
                        done = wic_scale(bits, ww * 4, (cl, ct, cw, chh), small_bits, sw, sh)
                    except Exception:  # noqa: BLE001 - any WIC failure: HALFTONE below
                        done = False
                if not done:
                    small_dc = G.CreateCompatibleDC(mem)
                    try:
                        old_small = G.SelectObject(small_dc, small)
                        G.SetStretchBltMode(small_dc, G.HALFTONE)
                        G.SetBrushOrgEx(small_dc, 0, 0, None)
                        G.StretchBlt(small_dc, 0, 0, sw, sh, mem, cl, ct, cw, chh, G.SRCCOPY)
                        G.SelectObject(small_dc, old_small)
                    finally:
                        G.DeleteDC(small_dc)
            finally:
                G.SelectObject(mem, old)
            shot = Shot(small, sw, sh, time.monotonic())
            small = 0  # the caller's now
            return shot
        except Exception:  # noqa: BLE001 - a missing preview is fine (icon fallback)
            return None
        finally:
            if small:
                G.DeleteObject(small)
            if full:
                G.DeleteObject(full)
            G.DeleteDC(mem)

    def purge(self, is_window=N.is_window) -> None:
        """Forgets snapshots of windows that no longer exist."""
        for h in [h for h in self._shots if not is_window(h)]:
            G.DeleteObject(self._shots.pop(h).hbm)
        for h in [h for h in self._failed if not is_window(h)]:
            del self._failed[h]

    def clear(self) -> None:
        self.refresh([])
        self.collect(lambda h, started: False)
        for s in self._shots.values():
            G.DeleteObject(s.hbm)
        self._shots.clear()
        self._failed.clear()
