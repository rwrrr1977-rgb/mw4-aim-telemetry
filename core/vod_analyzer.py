"""Module C Orchestrator: Offline VOD Aim Analyzer (`core/vod_analyzer.py`).

Combines:
- `core/cv/optical_flow.py` (Sparse LK + RANSAC camera motion with HUD/weapon masks & VFR dt)
- `core/cv/ads_detector.py` (Hipfire <-> ADS/Zoom detection mapped to profile zoom tiers)
- `core/cv/target_detector.py` (ONNX Runtime CUDA/CPU detector + IoU/linear tracker)
- `core/cv/metrics.py` (Engagement windows, Hipfire/ADS overshoot/undershoot/jitter/recoil)
- `core/math_engine.py` (Exact rectilinear pixel-to-degrees conversion)
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2

from core.cv.ads_detector import AdsZoomDetector
from core.cv.metrics import (
    AnalysisResult,
    FrameTelemetry,
    aggregate_buckets,
    analyze_episode,
    segment_engagements,
    tag_vertical_recoil,
)
from core.cv.optical_flow import SparseOpticalFlowEstimator
from core.cv.target_detector import (
    Detection,
    OnnxPersonDetector,
    SimpleTargetTracker,
    TargetDetectorProtocol,
)
from core.math_engine import GamePreset, UserGameProfile, game_fov_to_vfov, pixels_to_degrees


@dataclass
class AnalysisProgress:
    current_frame: int
    total_frames: int
    processing_fps: float
    backend: str
    status: str


ProgressCallback = Callable[[AnalysisProgress], None]


class VodAnalyzer:
    """100% offline frame-by-frame VOD aim analyzer."""

    def __init__(
        self,
        game: GamePreset,
        profile: UserGameProfile,
        effective_dpi: float,
        detector: TargetDetectorProtocol | None = None,
        conf_threshold: float = 0.40,
    ) -> None:
        self.game = game
        self.profile = profile
        self.effective_dpi = effective_dpi
        self.conf_threshold = conf_threshold
        if detector is not None and not callable(getattr(detector, "detect", None)):
            raise TypeError(f"detector must implement .detect(frame) or be None, got {type(detector).__name__}")
        self._custom_detector = detector

    def _select_active_target(
        self, detections: list[Detection], cx: float, cy: float, orig_w: int, orig_h: int
    ) -> Detection | None:
        """Select closest target within the central ~38% capture zone around the crosshair."""
        if not detections:
            return None
        max_dx = orig_w * 0.38
        max_dy = orig_h * 0.38
        central = [d for d in detections if abs(d.cx - cx) <= max_dx and abs(d.cy - cy) <= max_dy]
        if not central:
            return None
        return min(central, key=lambda d: math.hypot(d.cx - cx, d.cy - cy))

    def analyze(
        self,
        video_path: str | Path,
        progress_cb: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
        save_report_path: str | Path | None = None,
        max_frames: int | None = None,
    ) -> AnalysisResult:
        path = Path(video_path)
        if not path.is_file():
            raise FileNotFoundError(f"Видеофайл не найден: {path}")

        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise ValueError(f"Не удалось открыть видеофайл: {path.name}")

        try:
            orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            nominal_fps = float(cap.get(cv2.CAP_PROP_FPS) or 60.0)
            if nominal_fps <= 0:
                nominal_fps = 60.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if max_frames is not None and total_frames > 0:
                total_frames = min(total_frames, max_frames)
            fallback_dt = 1.0 / nominal_fps

            hip_vfov = game_fov_to_vfov(self.profile.fov, self.game.fov_type)
            flow = SparseOpticalFlowEstimator(proc_width=640)
            ads_det = AdsZoomDetector(hipfire_vfov_deg=hip_vfov, zoom_tiers=self.profile.zoom_tiers)
            # ~0.20s missed-frame tolerance so muzzle flash/smoke doesn't split gunfights
            max_missed = max(10, int(round(nominal_fps * 0.20)))
            tracker = SimpleTargetTracker(iou_threshold=0.22, max_missed=max_missed)

            notes: list[str] = []
            if self._custom_detector is not None:
                detector: TargetDetectorProtocol = self._custom_detector
            else:
                onnx_det = OnnxPersonDetector(
                    model_path=self.profile.custom_onnx_path,
                    conf_threshold=self.conf_threshold,
                )
                detector = onnx_det
                if not onnx_det.is_ready:
                    notes.append(
                        "ONNX-модель (models/yolo11n.onnx) не найдена — анализ выполнен без детекции целей. "
                        "Запустите scripts/export_yolo11n_onnx.py или укажите .onnx файл в профиле игры."
                    )

            backend = getattr(detector, "active_backend", "CPU")
            # For >=100 FPS clips, run ONNX every 2nd frame and predict intermediate frames via tracker
            detect_stride = 2 if nominal_fps >= 100.0 else 1

            cx = orig_w * 0.5
            cy = orig_h * 0.5

            telemetry: list[FrameTelemetry] = []
            last_boxes: list[tuple[float, float, float, float]] = []
            frame_idx = 0
            t_start = time.perf_counter()

            while True:
                if cancel_event is not None and cancel_event.is_set():
                    notes.append("Анализ остановлен пользователем.")
                    break
                if max_frames is not None and frame_idx >= max_frames:
                    break

                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    break

                pos_msec = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
                if pos_msec > 0.0:
                    ts_sec = pos_msec / 1000.0
                else:
                    ts_sec = frame_idx * fallback_dt

                # 1. Optical Flow camera motion (masking HUD, weapon, and last detected target boxes)
                motion = flow.process_frame(
                    frame_bgr=frame_bgr,
                    frame_idx=frame_idx,
                    timestamp_sec=ts_sec,
                    fallback_dt_sec=fallback_dt,
                    exclude_boxes_orig=last_boxes,
                )

                # 2. ADS / Zoom state detection
                ads_state = ads_det.update(frame_bgr, motion.scale, motion.inlier_ratio)

                # 3. Target detection + IoU/linear tracking
                if frame_idx % detect_stride == 0:
                    raw_dets = detector.detect(frame_bgr)
                    tracked = tracker.update(raw_dets)
                else:
                    tracked = tracker.predict(camera_dx_px=motion.dx_px, camera_dy_px=motion.dy_px)

                last_boxes = [d.bbox for d in tracked]
                active = self._select_active_target(tracked, cx, cy, orig_w, orig_h)

                # 4. Exact rectilinear pixel -> degrees conversion via math_engine
                eff_vfov = ads_state.effective_vfov_deg
                dyaw_deg = pixels_to_degrees(motion.dx_px, orig_h, eff_vfov)
                dpitch_deg = pixels_to_degrees(motion.dy_px, orig_h, eff_vfov)
                vel_yaw = dyaw_deg / motion.dt_sec if motion.dt_sec > 0 else 0.0
                vel_pitch = dpitch_deg / motion.dt_sec if motion.dt_sec > 0 else 0.0

                if active is not None:
                    err_x = pixels_to_degrees(active.cx - cx, orig_h, eff_vfov)
                    err_y = pixels_to_degrees(active.cy - cy, orig_h, eff_vfov)
                    err_r = math.hypot(err_x, err_y)
                    rad_deg = abs(pixels_to_degrees(active.width * 0.5, orig_h, eff_vfov))
                    tid = active.track_id
                else:
                    err_x = None
                    err_y = None
                    err_r = None
                    rad_deg = 0.8
                    tid = -1

                telemetry.append(
                    FrameTelemetry(
                        frame_idx=frame_idx,
                        timestamp_sec=ts_sec,
                        dt_sec=motion.dt_sec,
                        is_ads=ads_state.is_ads,
                        zoom_tier=ads_state.matched_tier_label,
                        zoom_factor=ads_state.zoom_factor,
                        effective_vfov_deg=eff_vfov,
                        cam_dyaw_deg=dyaw_deg,
                        cam_dpitch_deg=dpitch_deg,
                        cam_vel_yaw_dps=vel_yaw,
                        cam_vel_pitch_dps=vel_pitch,
                        target_track_id=tid,
                        error_x_deg=err_x,
                        error_y_deg=err_y,
                        error_radial_deg=err_r,
                        target_radius_deg=rad_deg,
                    )
                )

                frame_idx += 1
                if progress_cb is not None and (frame_idx % 8 == 0 or frame_idx == total_frames):
                    elapsed = max(1e-4, time.perf_counter() - t_start)
                    progress_cb(
                        AnalysisProgress(
                            current_frame=frame_idx,
                            total_frames=max(total_frames, frame_idx),
                            processing_fps=round(frame_idx / elapsed, 1),
                            backend=backend,
                            status=f"Анализ кадра {frame_idx}/{max(total_frames, frame_idx)}...",
                        )
                    )
        finally:
            cap.release()

        elapsed_total = max(1e-4, time.perf_counter() - t_start)
        proc_fps = round(frame_idx / elapsed_total, 1)
        duration_sec = round(telemetry[-1].timestamp_sec, 3) if telemetry else 0.0

        # 5. Recoil separation, engagement windows & Hipfire/ADS metrics
        tag_vertical_recoil(telemetry)
        segments = segment_engagements(telemetry)
        episodes = [analyze_episode(i + 1, seg) for i, seg in enumerate(segments)]
        buckets = aggregate_buckets(episodes)

        result = AnalysisResult(
            video_path=str(path),
            game_id=self.game.id,
            dpi_used=self.effective_dpi,
            sensitivity=self.profile.sensitivity,
            fov=self.profile.fov,
            backend_used=backend,
            total_frames=total_frames,
            processed_frames=frame_idx,
            duration_sec=duration_sec,
            processing_fps=proc_fps,
            buckets=buckets,
            episodes=episodes,
            notes=notes,
        )

        if save_report_path is not None:
            result.save_json(save_report_path)

        return result
