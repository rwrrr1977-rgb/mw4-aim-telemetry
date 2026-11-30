"""Pure-Python Win32 Raw Input + ClipCursor True DPI Capture Engine (`core/dpi_capture.py`).

Zero Qt dependency — works identically from `pywebview`, CLI, or tests.
- Dedicated temporary Win32 `HWND_MESSAGE` thread (`GetMessageW` -> `GetRawInputData`)
  captures 4000–8000 Hz hardware sensor deltas (`lLastX`, `lLastY`) with zero drops.
- Locks OS cursor to a 1×1 px rect at the foreground window center via `ClipCursor`
  strictly while measuring, with `try/finally` and `atexit` safety unlock.
- Immediately unregisters Raw Input (`RIDEV_REMOVE`) and destroys `HWND_MESSAGE` on stop.
"""

from __future__ import annotations

import atexit
import ctypes
import math
import struct
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

from core.hardware_profile import HardwareProfile

WM_INPUT = 0x00FF
WM_QUIT = 0x0012
RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
HID_USAGE_PAGE_GENERIC = 0x01
HID_USAGE_GENERIC_MOUSE = 0x02
MOUSE_MOVE_ABSOLUTE = 0x01
HWND_MESSAGE = wintypes.HWND(-3)

X64_RAWINPUTHEADER_SIZE = 24
X64_OFFSET_USFLAGS = 24
X64_OFFSET_LLASTX = 36
X64_OFFSET_LLASTY = 40
X64_RAWINPUT_MOUSE_SIZE = 48

_UNPACK_HEADER_TYPE = struct.Struct("<I").unpack_from
_UNPACK_MOUSE_FIELDS = struct.Struct("<H10xii").unpack_from


if sys.platform == "win32":
    class RAWINPUTDEVICE(ctypes.Structure):
        _fields_ = [
            ("usUsagePage", wintypes.USHORT),
            ("usUsage", wintypes.USHORT),
            ("dwFlags", wintypes.DWORD),
            ("hwndTarget", wintypes.HWND),
        ]

    class RAWINPUTHEADER(ctypes.Structure):
        _fields_ = [
            ("dwType", wintypes.DWORD),
            ("dwSize", wintypes.DWORD),
            ("hDevice", wintypes.HANDLE),
            ("wParam", wintypes.WPARAM),
        ]

    _HDR_SIZE = ctypes.sizeof(RAWINPUTHEADER)
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32

    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
    _user32.RegisterRawInputDevices.restype = wintypes.BOOL
    _user32.GetRawInputData.argtypes = [
        wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT
    ]
    _user32.GetRawInputData.restype = wintypes.UINT
    _user32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
    _user32.ClipCursor.restype = wintypes.BOOL
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.SetCursorPos.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.ShowCursor.argtypes = [wintypes.BOOL]
    _user32.ShowCursor.restype = ctypes.c_int

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    atexit.register(lambda: _user32.ClipCursor(None))


class RawMouseCaptureThread(threading.Thread):
    """Temporary Win32 HWND_MESSAGE thread capturing WM_INPUT at 4000–8000 Hz without drops."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="RawMouseCaptureThread")
        self.dx: int = 0
        self.dy: int = 0
        self.packets: int = 0
        self.first_pkt_ts: float = 0.0
        self.last_pkt_ts: float = 0.0
        self.started_ts: float = 0.0
        self.stopped_ts: float = 0.0
        self.error: str | None = None
        self._win32_tid: int = 0
        self._ready = threading.Event()
        self._stop_requested = False

    def wait_ready(self, timeout: float = 1.0) -> bool:
        return self._ready.wait(timeout)

    def stop(self) -> None:
        self._stop_requested = True
        if sys.platform == "win32" and self._win32_tid:
            _user32.PostThreadMessageW(self._win32_tid, WM_QUIT, 0, 0)

    def snapshot(self) -> tuple[int, int, int, float, float]:
        dx, dy, pkts = self.dx, self.dy, self.packets
        if pkts >= 2 and self.last_pkt_ts > self.first_pkt_ts:
            active_sec = self.last_pkt_ts - self.first_pkt_ts
            hz = (pkts - 1) / active_sec if active_sec > 0.001 else 0.0
        elif self.started_ts > 0:
            end = self.stopped_ts if self.stopped_ts > 0 else time.perf_counter()
            active_sec = max(0.0, end - self.started_ts)
            hz = 0.0
        else:
            active_sec = 0.0
            hz = 0.0
        return dx, dy, pkts, active_sec, hz

    def run(self) -> None:
        if sys.platform != "win32":
            self.error = "Raw Input поддерживается только на Windows"
            self._ready.set()
            return

        self._win32_tid = int(_kernel32.GetCurrentThreadId())
        hinst = _kernel32.GetModuleHandleW(None)
        hwnd = _user32.CreateWindowExW(
            0, "STATIC", "AthenaRawInputSink", 0, 0, 0, 0, 0, HWND_MESSAGE, None, hinst, None
        )
        if not hwnd:
            self.error = "Не удалось создать HWND_MESSAGE"
            self._ready.set()
            return

        rid = RAWINPUTDEVICE(
            usUsagePage=HID_USAGE_PAGE_GENERIC,
            usUsage=HID_USAGE_GENERIC_MOUSE,
            dwFlags=RIDEV_INPUTSINK,
            hwndTarget=hwnd,
        )
        if not _user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)):
            _user32.DestroyWindow(hwnd)
            self.error = "RegisterRawInputDevices не удался"
            self._ready.set()
            return

        self.started_ts = time.perf_counter()
        self._ready.set()

        buf = ctypes.create_string_buffer(64)
        size = wintypes.UINT(64)
        msg = wintypes.MSG()
        msg_ptr = ctypes.byref(msg)
        size_ptr = ctypes.byref(size)
        get_message = _user32.GetMessageW
        get_raw_data = _user32.GetRawInputData
        hdr_size = _HDR_SIZE
        perf_counter = time.perf_counter

        try:
            while not self._stop_requested:
                ret = get_message(msg_ptr, None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_INPUT:
                    size.value = 64
                    got = get_raw_data(msg.lParam, RID_INPUT, buf, size_ptr, hdr_size)
                    if got != 0xFFFFFFFF and got >= X64_RAWINPUT_MOUSE_SIZE:
                        if _UNPACK_HEADER_TYPE(buf, 0)[0] == RIM_TYPEMOUSE:
                            us_flags, lx, ly = _UNPACK_MOUSE_FIELDS(buf, X64_OFFSET_USFLAGS)
                            if (us_flags & MOUSE_MOVE_ABSOLUTE) == 0 and (lx != 0 or ly != 0):
                                now = perf_counter()
                                if self.first_pkt_ts == 0.0:
                                    self.first_pkt_ts = now
                                self.last_pkt_ts = now
                                self.dx += lx
                                self.dy += ly
                                self.packets += 1
        finally:
            self.stopped_ts = perf_counter()
            rid_remove = RAWINPUTDEVICE(
                usUsagePage=HID_USAGE_PAGE_GENERIC,
                usUsage=HID_USAGE_GENERIC_MOUSE,
                dwFlags=RIDEV_REMOVE,
                hwndTarget=None,
            )
            _user32.RegisterRawInputDevices(ctypes.byref(rid_remove), 1, ctypes.sizeof(RAWINPUTDEVICE))
            _user32.DestroyWindow(hwnd)


@dataclass
class DpiCalibrationSnapshot:
    measuring: bool
    dx: int
    dy: int
    counts: int
    packets: int
    active_sec: float
    captured_hz: float
    cnt_per_pkt: float
    true_dpi: float | None
    deviation_pct: float | None
    error: str | None = None


class DpiCalibrationController:
    """High-level controller managing RawMouseCaptureThread + Win32 ClipCursor safely."""

    def __init__(self) -> None:
        self._thread: RawMouseCaptureThread | None = None
        self._measuring = False
        self._dx = 0
        self._dy = 0
        self._packets = 0
        self._active_sec = 0.0
        self._hz = 0.0

    def _lock_cursor(self) -> None:
        if sys.platform != "win32":
            return
        hwnd = _user32.GetForegroundWindow()
        rect = wintypes.RECT()
        if hwnd and _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            cx = (rect.left + rect.right) // 2
            cy = (rect.top + rect.bottom) // 2
            clip = wintypes.RECT(cx, cy, cx + 1, cy + 1)
            _user32.SetCursorPos(cx, cy)
            _user32.ClipCursor(ctypes.byref(clip))

    def _unlock_cursor(self) -> None:
        if sys.platform == "win32":
            _user32.ClipCursor(None)

    def start(self) -> DpiCalibrationSnapshot:
        self.stop(distance_cm=10.0, axis="X", nominal_dpi=1600)
        self._dx = self._dy = self._packets = 0
        self._active_sec = self._hz = 0.0
        try:
            self._lock_cursor()
            t = RawMouseCaptureThread()
            t.start()
            t.wait_ready(1.0)
            if t.error:
                self._unlock_cursor()
                return DpiCalibrationSnapshot(False, 0, 0, 0, 0, 0.0, 0.0, 0.0, None, None, t.error)
            self._thread = t
            self._measuring = True
            return self.poll(10.0, "X", 1600)
        except Exception as exc:
            self._unlock_cursor()
            self._measuring = False
            return DpiCalibrationSnapshot(False, 0, 0, 0, 0, 0.0, 0.0, 0.0, None, None, str(exc))

    def stop(self, distance_cm: float, axis: str, nominal_dpi: int) -> DpiCalibrationSnapshot:
        try:
            if self._thread is not None:
                self._thread.stop()
                self._thread.join(timeout=1.0)
                self._dx, self._dy, self._packets, self._active_sec, self._hz = self._thread.snapshot()
                self._thread = None
            self._measuring = False
        finally:
            self._unlock_cursor()
        return self._build_snapshot(distance_cm, axis, nominal_dpi)

    def reset(self) -> DpiCalibrationSnapshot:
        self.stop(10.0, "X", 1600)
        self._dx = self._dy = self._packets = 0
        self._active_sec = self._hz = 0.0
        return DpiCalibrationSnapshot(False, 0, 0, 0, 0, 0.0, 0.0, 0.0, None, None)

    def poll(self, distance_cm: float, axis: str, nominal_dpi: int) -> DpiCalibrationSnapshot:
        if self._thread is not None:
            self._dx, self._dy, self._packets, self._active_sec, self._hz = self._thread.snapshot()
        return self._build_snapshot(distance_cm, axis, nominal_dpi)

    def _build_snapshot(self, distance_cm: float, axis: str, nominal_dpi: int) -> DpiCalibrationSnapshot:
        if axis == "Y":
            counts = abs(self._dy)
        elif axis == "XY":
            counts = int(round(math.hypot(self._dx, self._dy)))
        else:
            counts = abs(self._dx)

        cnt_per_pkt = round(counts / self._packets, 2) if self._packets > 0 else 0.0
        true_dpi = None
        dev_pct = None
        if counts > 0 and distance_cm > 0:
            true_dpi = HardwareProfile.calculate_true_dpi(counts, distance_cm)
            if nominal_dpi > 0:
                dev_pct = round(((true_dpi - nominal_dpi) / nominal_dpi) * 100.0, 2)

        return DpiCalibrationSnapshot(
            measuring=self._measuring,
            dx=self._dx,
            dy=self._dy,
            counts=counts,
            packets=self._packets,
            active_sec=round(self._active_sec, 2),
            captured_hz=round(self._hz, 0),
            cnt_per_pkt=cnt_per_pkt,
            true_dpi=true_dpi,
            deviation_pct=dev_pct,
        )
