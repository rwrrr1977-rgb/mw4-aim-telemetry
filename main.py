"""Native Windows 11 Dark Titlebar pywebview Entry Point (`main.py`).

Optimized for instant startup: zero heavy CV/ONNX/SciPy/OpenCV imports at boot.
All video/CV/ML modules are loaded lazily when the user opens VOD/Advisor tools.
"""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

import webview

from api import AthenaApi
from core import paths

# Win32 DWM attributes for Windows 11 dark graphite titlebar (#17191D)
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
CAPTION_COLORREF_GRAPHITE = 0x001D1917  # #17191D in 0x00BBGGRR
TEXT_COLORREF_LIGHT = 0x00EAECEE        # #ECEEEA warm light text

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010


def _apply_win32_icon(hwnd: int, ico_path: Path) -> None:
    if sys.platform != "win32" or not ico_path.is_file():
        return
    try:
        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        path_str = str(ico_path)
        h_small = user32.LoadImageW(None, path_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = user32.LoadImageW(None, path_str, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        if h_small:
            user32.SendMessageW(ctypes.c_void_p(hwnd), WM_SETICON, ICON_SMALL, ctypes.c_void_p(h_small))
        if h_big:
            user32.SendMessageW(ctypes.c_void_p(hwnd), WM_SETICON, ICON_BIG, ctypes.c_void_p(h_big))
    except Exception:
        pass


def _apply_win11_chrome(window: webview.Window) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = 0
        for _ in range(25):
            if getattr(window, "native", None) is not None:
                hwnd = int(window.native.Handle.ToInt64())
                if hwnd:
                    break
            time.sleep(0.04)
        if not hwnd:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        if not hwnd:
            return

        dwmapi = ctypes.windll.dwmapi
        dark_mode = ctypes.c_int(1)
        caption_color = ctypes.c_uint32(CAPTION_COLORREF_GRAPHITE)
        text_color = ctypes.c_uint32(TEXT_COLORREF_LIGHT)

        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint32(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(dark_mode),
            ctypes.sizeof(dark_mode),
        )
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint32(DWMWA_CAPTION_COLOR),
            ctypes.byref(caption_color),
            ctypes.sizeof(caption_color),
        )
        dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint32(DWMWA_TEXT_COLOR),
            ctypes.byref(text_color),
            ctypes.sizeof(text_color),
        )

        ico_path = paths.CODE_DIR / "web" / "assets" / "app_icon.ico"
        _apply_win32_icon(hwnd, ico_path)
    except Exception:
        pass


def main() -> int:
    api = AthenaApi()
    index_html = paths.CODE_DIR / "web" / "index.html"
    if not index_html.is_file():
        raise FileNotFoundError(f"Frontend not found: {index_html}")

    window = webview.create_window(
        title="01 // Profile & Desk",
        url=index_html.as_uri(),
        js_api=api,
        width=1360,
        height=860,
        min_size=(1180, 760),
        resizable=True,
        frameless=False,
        background_color="#17191D",
    )
    api.attach_window(window)

    def _on_start() -> None:
        _apply_win11_chrome(window)

    webview.start(func=_on_start, gui="edgechromium", debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
