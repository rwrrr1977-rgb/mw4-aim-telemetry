"""Stage 3 unit & integration tests (Optical Flow, ADS/Zoom detector, Metrics, VodAnalyzer)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.cv.ads_detector import AdsZoomDetector
from core.cv.metrics import FrameTelemetry, tag_vertical_recoil
from core.cv.model_manager import get_preferred_ort_providers
from core.cv.optical_flow import SparseOpticalFlowEstimator
from core.cv.target_detector import Detection, SimpleTargetTracker
from core.math_engine import UserGameProfile, ZoomTier, load_game_presets
from core.profile_store import DEFAULT_GAMES_JSON, ProfileStore
from core.vod_analyzer import VodAnalyzer


class _SyntheticRedTargetDetector:
    """Deterministic test detector finding bright red synthetic targets without external weights."""

    active_backend = "SyntheticCPU"

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        # Bright red BGR ~(20, 20, 235)
        b, g, r = frame_bgr[:, :, 0], frame_bgr[:, :, 1], frame_bgr[:, :, 2]
        mask = (r > 200) & (g < 60) & (b < 60)
        ys, xs = np.where(mask)
        if len(xs) < 60:
            return []
        x1, x2 = float(np.min(xs)), float(np.max(xs))
        y1, y2 = float(np.min(ys)), float(np.max(ys))
        return [Detection(x1=x1, y1=y1, x2=x2, y2=y2, confidence=0.98, class_id=0)]


def _make_textured_world(w: int = 1600, h: int = 900) -> np.ndarray:
    """Create a rich textured background so Sparse LK Optical Flow has strong corners."""
    rng = np.random.default_rng(42)
    world = rng.integers(55, 110, size=(h, w, 3), dtype=np.uint8)
    # Draw high-contrast geometric landmarks across the world
    for x in range(40, w, 60):
        for y in range(40, h, 60):
            color = (int(rng.integers(120, 190)), int(rng.integers(120, 190)), int(rng.integers(120, 180)))
            cv2.rectangle(world, (x, y), (x + 18, y + 18), color, 2)
            cv2.circle(world, (x + 30, y + 30), 6, (180, 180, 160), -1)
    return world


def _render_camera_frame(
    world: np.ndarray,
    cam_x: float,
    cam_y: float,
    zoom: float,
    target_world_x: float | None,
    target_world_y: float | None,
    frame_idx: int,
    out_w: int = 640,
    out_h: int = 360,
    vignette: bool = False,
) -> np.ndarray:
    """Render a camera view at (cam_x, cam_y) with optional zoom, red target, HUD & moving weapon."""
    view_w = out_w / zoom
    view_h = out_h / zoom
    x1 = int(round(cam_x - view_w * 0.5))
    y1 = int(round(cam_y - view_h * 0.5))
    x2 = int(round(x1 + view_w))
    y2 = int(round(y1 + view_h))
    crop = world[y1:y2, x1:x2]
    frame = cv2.resize(crop, (out_w, out_h), interpolation=cv2.INTER_LINEAR)

    # Draw bright red target in world coordinates projected into camera view
    if target_world_x is not None and target_world_y is not None:
        tx = int(round((target_world_x - x1) * zoom))
        ty = int(round((target_world_y - y1) * zoom))
        tw = max(12, int(round(16 * zoom)))
        th = max(24, int(round(36 * zoom)))
        if 0 <= tx < out_w and 0 <= ty < out_h:
            cv2.rectangle(frame, (tx - tw, ty - th), (tx + tw, ty + th), (20, 20, 235), -1)

    if vignette:
        yy, xx = np.ogrid[:out_h, :out_w]
        dist = np.sqrt(((xx - out_w * 0.5) / (out_w * 0.5)) ** 2 + ((yy - out_h * 0.5) / (out_h * 0.5)) ** 2)
        vig = np.clip(1.0 - 0.75 * np.maximum(0.0, dist - 0.45), 0.15, 1.0).astype(np.float32)
        frame = np.clip(frame.astype(np.float32) * vig[:, :, None], 0, 255).astype(np.uint8)

    # Static HUD top strip + minimap + animated weapon box in bottom-right (must be masked out!)
    cv2.rectangle(frame, (0, 0), (out_w, 32), (25, 25, 25), -1)
    cv2.putText(frame, "SCORE 12 - 8", (240, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (220, 220, 220), 1)
    bob = int(round(6 * np.sin(frame_idx * 0.7)))
    cv2.rectangle(frame, (out_w - 150, out_h - 110 + bob), (out_w - 10, out_h - 5), (50, 50, 55), -1)
    return frame


def _build_synthetic_aim_clip(video_path: Path, fps: float = 60.0) -> None:
    """Create a 3-part synthetic VOD:
    1) Frames 0..24:  Hipfire deliberate OVERSHOOT (pan right past target, reverse back).
    2) Frames 25..31: Blank gap (no target).
    3) Frames 32..60: Hipfire deliberate UNDERSHOOT (fast flick stops short, pauses, finishes).
    4) Frames 61..85: Smooth ADS zoom-in (1.0x -> 1.6x with optic vignette) and hold.
    """
    world = _make_textured_world()
    out_w, out_h = 640, 360
    writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (out_w, out_h))
    assert writer.isOpened()

    base_x, base_y = 700.0, 450.0
    frame_idx = 0

    try:
        # --- Episode 1: Deliberate OVERSHOOT (target at base_x + 120) ---
        # Camera starts at base_x, flicks to base_x + 175 (overshoot +55px), then returns to base_x + 120
        ep1_cam_xs = (
            [base_x] * 2
            + np.linspace(base_x, base_x + 175.0, 10).tolist()
            + np.linspace(base_x + 175.0, base_x + 120.0, 8).tolist()
            + [base_x + 120.0] * 4
        )
        for cx in ep1_cam_xs:
            frame = _render_camera_frame(world, cx, base_y, 1.0, base_x + 120.0, base_y, frame_idx)
            writer.write(frame)
            frame_idx += 1

        # --- Gap (>0.20s so episodes don't merge) ---
        for _ in range(16):
            frame = _render_camera_frame(world, base_x, base_y, 1.0, None, None, frame_idx)
            writer.write(frame)
            frame_idx += 1

        # --- Episode 2: Deliberate UNDERSHOOT (target at base_x + 58, ~17.5° inside interest window) ---
        # Fast flick to base_x + 34 (~7.4° short), pause 5 frames, then micro-adjust to base_x + 58
        ep2_cam_xs = (
            [base_x] * 2
            + np.linspace(base_x, base_x + 34.0, 6).tolist()
            + [base_x + 34.0] * 5
            + np.linspace(base_x + 34.0, base_x + 58.0, 8).tolist()
            + [base_x + 58.0] * 4
        )
        for cx in ep2_cam_xs:
            frame = _render_camera_frame(world, cx, base_y, 1.0, base_x + 58.0, base_y, frame_idx)
            writer.write(frame)
            frame_idx += 1

        # --- Gap (>0.20s) ---
        for _ in range(16):
            frame = _render_camera_frame(world, base_x, base_y, 1.0, None, None, frame_idx)
            writer.write(frame)
            frame_idx += 1

        # --- Episode 3: Sharp ADS Zoom-In (1.0x -> 1.65x in 6 frames) + tracking ---
        zooms = np.linspace(1.0, 1.65, 6).tolist() + [1.65] * 16
        for z in zooms:
            frame = _render_camera_frame(
                world, base_x, base_y, z, base_x + 15.0, base_y, frame_idx, vignette=False
            )
            writer.write(frame)
            frame_idx += 1
    finally:
        writer.release()


def test_optical_flow_recovers_known_camera_shift_with_hud_mask() -> None:
    world = _make_textured_world()
    flow = SparseOpticalFlowEstimator(proc_width=640)

    f0 = _render_camera_frame(world, 700.0, 450.0, 1.0, None, None, 0)
    f1 = _render_camera_frame(world, 718.0, 444.0, 1.0, None, None, 1)  # camera turned +18 right, -6 up

    s0 = flow.process_frame(f0, 0, 0.0, 1.0 / 60.0)
    s1 = flow.process_frame(f1, 1, 1.0 / 60.0, 1.0 / 60.0)

    assert s0.dx_px == 0.0
    assert s1.dx_px == pytest.approx(18.0, abs=1.8)
    assert s1.dy_px == pytest.approx(-6.0, abs=1.8)
    assert s1.scale == pytest.approx(1.0, abs=0.03)
    assert s1.inlier_ratio > 0.7


def test_ads_detector_detects_zoom_and_matches_tier() -> None:
    world = _make_textured_world()
    flow = SparseOpticalFlowEstimator(proc_width=640)
    tiers = [
        ZoomTier("Hipfire", 1.0, 1.0),
        ZoomTier("Low Zoom (1.5x)", 1.5, 0.90),
        ZoomTier("High Zoom (4x)", 4.0, 1.15),
    ]
    ads = AdsZoomDetector(hipfire_vfov_deg=88.5, zoom_tiers=tiers)

    states = []
    for i, z in enumerate([1.0, 1.0, 1.08, 1.18, 1.30, 1.45, 1.55, 1.55, 1.55]):
        frame = _render_camera_frame(world, 700.0, 450.0, z, None, None, i, vignette=(z > 1.35))
        motion = flow.process_frame(frame, i, i / 60.0, 1.0 / 60.0)
        states.append(ads.update(frame, motion.scale, motion.inlier_ratio))

    assert states[0].is_ads is False
    assert states[-1].is_ads is True
    assert states[-1].matched_tier_label == "Low Zoom (1.5x)"
    assert states[-1].effective_vfov_deg < 88.5


def test_ads_no_drift_on_forward_walking_and_vignette_gate() -> None:
    tiers = [
        ZoomTier("Hipfire", 1.0, 1.0),
        ZoomTier("Low Zoom (1.5x)", 1.5, 0.90),
        ZoomTier("High Zoom (4x)", 4.0, 1.15),
    ]
    ads = AdsZoomDetector(hipfire_vfov_deg=88.5, zoom_tiers=tiers)
    flat_frame = np.full((180, 320, 3), 120, dtype=np.uint8)

    # 30 frames of slow forward walking (1.008x per frame) must NEVER trigger ADS
    for _ in range(30):
        st = ads.update(flat_frame, frame_scale=1.008, inlier_ratio=0.95)
        assert st.is_ads is False
        assert st.matched_tier_label == "Hipfire"

    # Sharp zoom burst WITHOUT dark optic vignette -> must stay capped to 1x-2x (Low Zoom), NOT 4x
    for _ in range(5):
        st = ads.update(flat_frame, frame_scale=1.08, inlier_ratio=0.95)
    assert st.is_ads is True
    assert st.matched_tier_label == "Low Zoom (1.5x)"


def test_vod_analyzer_detects_overshoot_undershoot_and_ads(tmp_path: Path) -> None:
    clip = tmp_path / "synthetic_aim.mp4"
    report_json = tmp_path / "report.json"
    _build_synthetic_aim_clip(clip, fps=60.0)

    games = load_game_presets(DEFAULT_GAMES_JSON)
    cod = games["call_of_duty"]
    profile = UserGameProfile(
        game_id="call_of_duty",
        dpi=1600,
        sensitivity=2.90,
        fov=120.0,
        zoom_tiers=[
            ZoomTier("Hipfire", 1.0, 1.0),
            ZoomTier("Low Zoom (1.5x)", 1.5, 0.90),
            ZoomTier("High Zoom (4x)", 4.0, 1.15),
        ],
    )

    analyzer = VodAnalyzer(
        game=cod,
        profile=profile,
        effective_dpi=1600.0,
        detector=_SyntheticRedTargetDetector(),
    )
    result = analyzer.analyze(clip, save_report_path=report_json)

    assert result.processed_frames >= 75
    assert report_json.is_file()
    loaded = json.loads(report_json.read_text(encoding="utf-8"))
    assert loaded["game_id"] == "call_of_duty"

    classifications = [ep.classification for ep in result.episodes]
    assert "overshoot" in classifications, f"Expected overshoot in {classifications}"
    assert "undershoot" in classifications, f"Expected undershoot in {classifications}"

    # Verify both Hipfire and ADS buckets are separated
    assert "Hipfire" in result.buckets
    assert any(b.mode == "ADS" for b in result.buckets.values())
    hip = result.buckets["Hipfire"]
    assert hip.overshoot_rate > 0.0
    assert hip.undershoot_rate > 0.0
    assert 0.0 <= hip.smoothness_score <= 100.0


def test_vertical_recoil_tagging_and_tracker() -> None:
    frames = [
        FrameTelemetry(
            frame_idx=i,
            timestamp_sec=i / 60.0,
            dt_sec=1.0 / 60.0,
            is_ads=True,
            zoom_tier="Low Zoom",
            zoom_factor=1.5,
            effective_vfov_deg=60.0,
            cam_dyaw_deg=0.05,
            cam_dpitch_deg=-0.6 if i % 2 == 0 else 0.5,
            cam_vel_yaw_dps=3.0,
            cam_vel_pitch_dps=-36.0 if i % 2 == 0 else 30.0,
            target_track_id=1,
            error_x_deg=0.4,
            error_y_deg=0.5,
            error_radial_deg=0.64,
        )
        for i in range(8)
    ]
    tag_vertical_recoil(frames)
    assert any(f.recoil_active for f in frames)

    # Verify tracker keeps stable track_id across detection + predicted frame
    tracker = SimpleTargetTracker()
    d1 = tracker.update([Detection(100, 100, 140, 180, 0.9)])
    assert len(d1) == 1 and d1[0].track_id == 1
    pred = tracker.predict(camera_dx_px=10.0, camera_dy_px=0.0)
    assert len(pred) == 1 and pred[0].track_id == 1
    assert pred[0].x1 == pytest.approx(90.0)

    providers = get_preferred_ort_providers()
    assert "CPUExecutionProvider" in providers


def test_vod_tab_background_analysis_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.tabs.vod_loader_tab import VodLoaderTab

    app = QApplication.instance() or QApplication([])
    store = ProfileStore(state_path=tmp_path / "state.json")
    tab = VodLoaderTab(store)

    clip = tmp_path / "ui_cv_smoke.mp4"
    _build_synthetic_aim_clip(clip, fps=60.0)

    tab.load_video(str(clip))
    assert tab._probe_worker is not None and tab._probe_worker.wait(10000)
    app.processEvents()
    assert tab.analyze_btn.isEnabled()

    tab.start_analysis(custom_detector=_SyntheticRedTargetDetector())
    assert tab._analysis_worker is not None and tab._analysis_worker.wait(15000)
    app.processEvents()
    assert tab.last_result is not None
    assert len(tab.last_result.episodes) >= 2

    # Regression check: clicking QPushButton emits clicked(bool); must NOT pass bool as detector
    tab.analyze_btn.click()
    assert tab._analysis_worker is not None and tab._analysis_worker.wait(15000)
    app.processEvents()
    assert tab.last_result is not None
