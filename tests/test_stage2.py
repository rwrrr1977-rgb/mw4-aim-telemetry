"""Unit & UI smoke tests for Stage 2 (video_loader, profile_store, PySide6 UI)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.profile_store import ProfileStore
from core.video_loader import extract_preview_frame, parse_text_config, probe_video


def _create_synthetic_mp4(path: Path, width: int = 640, height: int = 360, fps: float = 60.0, frames: int = 30) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    assert writer.isOpened(), "OpenCV VideoWriter failed to open"
    try:
        for i in range(frames):
            img = np.zeros((height, width, 3), dtype=np.uint8)
            cv2.rectangle(img, (i * 10, 60), (i * 10 + 80, 140), (80, 140, 220), -1)
            writer.write(img)
    finally:
        writer.release()


def test_probe_video_and_preview_extraction(tmp_path: Path) -> None:
    clip = tmp_path / "sample_60fps.mp4"
    _create_synthetic_mp4(clip, width=640, height=360, fps=60.0, frames=30)

    meta = probe_video(clip)
    assert meta.width == 640
    assert meta.height == 360
    assert meta.fps == pytest.approx(60.0, abs=0.5)
    assert meta.frame_count == 30
    assert meta.aspect_label == "16:9"
    assert meta.duration_sec == pytest.approx(0.5, abs=0.1)

    preview = extract_preview_frame(clip, target_width=320)
    assert preview is not None
    assert preview.width == 320
    assert preview.height == 180
    assert len(preview.rgb_bytes) == 320 * 180 * 3


def test_parse_text_config_cod_and_cs2(tmp_path: Path) -> None:
    cod_cfg = tmp_path / "options.cod24.cst"
    cod_cfg.write_text(
        'MouseHorizontalSens = "2.90"\nFOV = "120"\nAdsMouseSensitivityMonitorDistanceCoeff = "1.33"\n',
        encoding="utf-8",
    )
    parsed_cod = parse_text_config(cod_cfg, "call_of_duty")
    assert parsed_cod["sensitivity"] == pytest.approx(2.90)
    assert parsed_cod["fov"] == pytest.approx(120.0)
    assert parsed_cod["mdv_coeff"] == pytest.approx(1.33)

    cs2_cfg = tmp_path / "autoexec.cfg"
    cs2_cfg.write_text('sensitivity "1.15"\nzoom_sensitivity_ratio "0.8189"\n', encoding="utf-8")
    parsed_cs2 = parse_text_config(cs2_cfg, "cs2")
    assert parsed_cs2["sensitivity"] == pytest.approx(1.15)
    assert parsed_cs2["zoom_mult"] == pytest.approx(0.8189)


def test_profile_store_autosave_roundtrip(tmp_path: Path) -> None:
    state_file = tmp_path / "user_state.json"
    store = ProfileStore(state_path=state_file)
    store.state.active_game_id = "valorant"
    store.get_game_profile("valorant").sensitivity = 0.285
    store.state.hardware_profile.mouse.true_dpi_x = 1632.0
    store.save()

    reloaded = ProfileStore(state_path=state_file)
    assert reloaded.state.active_game_id == "valorant"
    assert reloaded.get_game_profile("valorant").sensitivity == pytest.approx(0.285)
    assert reloaded.state.hardware_profile.mouse.true_dpi_x == pytest.approx(1632.0)


def test_pyside6_mainwindow_offscreen_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    store = ProfileStore(state_path=tmp_path / "ui_state.json")
    win = MainWindow(store=store)

    assert win.tabs.count() == 5
    for i in range(win.tabs.count()):
        win.tabs.setCurrentIndex(i)
        app.processEvents()

    # Exercise Game Profile sensitivity edit
    win.game_tab.sens_spin.setValue(3.10)
    app.processEvents()
    assert store.get_game_profile(store.state.active_game_id).sensitivity == pytest.approx(3.10)

    # Exercise Hardware True DPI calibration signal -> propagates to Game tab
    win.hardware_tab.calibrator.dpiCalibrated.emit("X", 1640.0)
    app.processEvents()
    assert store.state.hardware_profile.mouse.true_dpi_x == pytest.approx(1640.0)

    # Exercise VOD loader background QThread on a real synthetic clip
    clip = tmp_path / "smoke.mp4"
    _create_synthetic_mp4(clip, width=640, height=360, fps=60.0, frames=20)
    win.vod_tab.load_video(str(clip))
    assert win.vod_tab._worker is not None
    assert win.vod_tab._worker.wait(10000)
    app.processEvents()
    assert win.vod_tab.current_metadata is not None
    assert win.vod_tab.current_metadata.resolution_str == "640×360"

    win.close()
    app.processEvents()


def test_raw_input_x64_layout_and_thread_lifecycle() -> None:
    import ctypes
    import struct
    import sys

    from ui.dpi_calibrator import (
        RAWINPUTHEADER,
        X64_OFFSET_LLASTX,
        X64_OFFSET_LLASTY,
        X64_OFFSET_USFLAGS,
        X64_RAWINPUTHEADER_SIZE,
        RawMouseCaptureThread,
        _UNPACK_MOUSE_FIELDS,
    )

    if sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(RAWINPUTHEADER) == X64_RAWINPUTHEADER_SIZE == 24
        # Build synthetic 48-byte RAWINPUT_MOUSE buffer with known lLastX=-15, lLastY=27 at offsets 36 & 40
        buf = bytearray(48)
        struct.pack_into("<H", buf, X64_OFFSET_USFLAGS, 0)
        struct.pack_into("<i", buf, X64_OFFSET_LLASTX, -15)
        struct.pack_into("<i", buf, X64_OFFSET_LLASTY, 27)
        us_flags, lx, ly = _UNPACK_MOUSE_FIELDS(buf, X64_OFFSET_USFLAGS)
        assert us_flags == 0
        assert lx == -15
        assert ly == 27

        # Verify dedicated Win32 HWND_MESSAGE thread starts and stops cleanly
        t = RawMouseCaptureThread()
        t.start()
        assert t.wait_ready(1.0)
        assert t.error is None
        t.stop()
        t.join(timeout=1.0)
        assert not t.is_alive()

        # Verify snapshot Hz calculation
        t.dx = 6300
        t.dy = -12
        t.packets = 4001
        t.first_pkt_ts = 10.0
        t.last_pkt_ts = 11.0
        dx, dy, pkts, dur, hz = t.snapshot()
        assert (dx, dy, pkts) == (6300, -12, 4001)
        assert dur == pytest.approx(1.0)
        assert hz == pytest.approx(4000.0)

