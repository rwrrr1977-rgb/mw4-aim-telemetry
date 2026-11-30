"""Sparse Optical Flow camera motion estimator (100% offline).

Estimates frame-to-frame camera translation (dx_px, dy_px) and scale change
using `goodFeaturesToTrack` + `calcOpticalFlowPyrLK` + `estimateAffinePartial2D` (RANSAC)
on a downscaled grayscale frame (width=640px), then rescales displacement back to the
original video resolution.

Excludes static HUD regions (top/bottom strips, minimap/killfeed corners) and the
first-person weapon viewmodel (bottom-right quarter) so UI/weapon motion never
corrupts the estimated camera vector.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import cv2
import numpy as np


@dataclass
class CameraMotionSample:
    frame_idx: int
    timestamp_sec: float
    dt_sec: float
    dx_px: float       # Camera turn right (+) / left (-) in original frame pixels
    dy_px: float       # Camera turn down (+) / up (-) in original frame pixels
    scale: float       # Background scale ratio (>1.0 = zooming in, <1.0 = zooming out)
    rotation_rad: float
    inlier_ratio: float
    tracked_points: int


def build_hud_weapon_mask(width: int, height: int) -> np.ndarray:
    """Create uint8 mask (255=valid background, 0=excluded HUD/weapon zones)."""
    mask = np.full((height, width), 255, dtype=np.uint8)

    # Top HUD strip (compass, score, killfeed)
    mask[: int(height * 0.12), :] = 0
    # Bottom HUD strip (health, ammo, hotbar)
    mask[int(height * 0.86) :, :] = 0

    # Top-left minimap corner & top-right killfeed corner
    mask[: int(height * 0.28), : int(width * 0.22)] = 0
    mask[: int(height * 0.24), int(width * 0.76) :] = 0

    # Bottom-left status corner
    mask[int(height * 0.74) :, : int(width * 0.24)] = 0

    # Bottom-right quarter: first-person weapon viewmodel & hands
    mask[int(height * 0.52) :, int(width * 0.56) :] = 0

    return mask


class SparseOpticalFlowEstimator:
    """Fast Sparse LK Optical Flow + RANSAC affine partial 2D camera motion tracker."""

    def __init__(
        self,
        proc_width: int = 640,
        max_corners: int = 240,
        quality_level: float = 0.015,
        min_distance: int = 12,
    ) -> None:
        self.proc_width = proc_width
        self.max_corners = max_corners
        self.quality_level = quality_level
        self.min_distance = min_distance

        self._prev_gray: np.ndarray | None = None
        self._base_mask: np.ndarray | None = None
        self._scale_to_orig: float = 1.0
        self._orig_w: int = 0
        self._orig_h: int = 0
        self._proc_w: int = 0
        self._proc_h: int = 0
        self._prev_ts_sec: float | None = None

    def reset(self) -> None:
        self._prev_gray = None
        self._base_mask = None
        self._prev_ts_sec = None

    def _prepare_gray(self, frame_bgr: np.ndarray) -> np.ndarray:
        h, w = frame_bgr.shape[:2]
        if w != self._orig_w or h != self._orig_h or self._base_mask is None:
            self._orig_w, self._orig_h = w, h
            if w > self.proc_width:
                self._scale_to_orig = w / float(self.proc_width)
                self._proc_w = self.proc_width
                self._proc_h = max(1, int(round(h / self._scale_to_orig)))
            else:
                self._scale_to_orig = 1.0
                self._proc_w, self._proc_h = w, h
            self._base_mask = build_hud_weapon_mask(self._proc_w, self._proc_h)

        if self._scale_to_orig != 1.0:
            small = cv2.resize(frame_bgr, (self._proc_w, self._proc_h), interpolation=cv2.INTER_AREA)
        else:
            small = frame_bgr
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    def _mask_with_exclusions(
        self, exclude_boxes_orig: Sequence[tuple[float, float, float, float]] | None
    ) -> np.ndarray:
        assert self._base_mask is not None
        if not exclude_boxes_orig:
            return self._base_mask
        mask = self._base_mask.copy()
        inv = 1.0 / self._scale_to_orig
        for x1, y1, x2, y2 in exclude_boxes_orig:
            px1 = max(0, int(x1 * inv) - 4)
            py1 = max(0, int(y1 * inv) - 4)
            px2 = min(self._proc_w, int(x2 * inv) + 4)
            py2 = min(self._proc_h, int(y2 * inv) + 4)
            if px2 > px1 and py2 > py1:
                mask[py1:py2, px1:px2] = 0
        return mask

    def process_frame(
        self,
        frame_bgr: np.ndarray,
        frame_idx: int,
        timestamp_sec: float,
        fallback_dt_sec: float,
        exclude_boxes_orig: Sequence[tuple[float, float, float, float]] | None = None,
    ) -> CameraMotionSample:
        """Estimate camera motion from previous frame to current frame.

        Note on sign convention:
        When the camera turns RIGHT (+dx_px), background pixels shift LEFT (-tx).
        Therefore `dx_px = -tx * scale_to_orig` and `dy_px = -ty * scale_to_orig`.
        """
        gray = self._prepare_gray(frame_bgr)

        if self._prev_ts_sec is not None:
            raw_dt = timestamp_sec - self._prev_ts_sec
            # Guard against zero/negative/glitched container timestamps
            if 0.001 <= raw_dt <= 0.5:
                dt_sec = raw_dt
            else:
                dt_sec = fallback_dt_sec
        else:
            dt_sec = fallback_dt_sec

        self._prev_ts_sec = timestamp_sec

        if self._prev_gray is None:
            self._prev_gray = gray
            return CameraMotionSample(
                frame_idx=frame_idx,
                timestamp_sec=timestamp_sec,
                dt_sec=dt_sec,
                dx_px=0.0,
                dy_px=0.0,
                scale=1.0,
                rotation_rad=0.0,
                inlier_ratio=0.0,
                tracked_points=0,
            )

        mask = self._mask_with_exclusions(exclude_boxes_orig)
        prev_pts = cv2.goodFeaturesToTrack(
            self._prev_gray,
            mask=mask,
            maxCorners=self.max_corners,
            qualityLevel=self.quality_level,
            minDistance=self.min_distance,
            blockSize=5,
        )

        dx_px = 0.0
        dy_px = 0.0
        scale = 1.0
        rot_rad = 0.0
        inlier_ratio = 0.0
        tracked = 0

        if prev_pts is not None and len(prev_pts) >= 8:
            next_pts, status, _ = cv2.calcOpticalFlowPyrLK(
                self._prev_gray,
                gray,
                prev_pts,
                None,
                winSize=(19, 19),
                maxLevel=3,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03),
            )
            if next_pts is not None and status is not None:
                valid = status.reshape(-1) == 1
                p0 = prev_pts[valid].reshape(-1, 2)
                p1 = next_pts[valid].reshape(-1, 2)
                tracked = len(p0)

                if tracked >= 6:
                    # Center coordinates around screen center so translation (tx, ty)
                    # is decoupled from radial zoom scaling around the crosshair!
                    cx = self._proc_w * 0.5
                    cy = self._proc_h * 0.5
                    p0_c = p0 - np.array([cx, cy], dtype=np.float32)
                    p1_c = p1 - np.array([cx, cy], dtype=np.float32)

                    matrix, inliers = cv2.estimateAffinePartial2D(
                        p0_c,
                        p1_c,
                        method=cv2.RANSAC,
                        ransacReprojThreshold=2.5,
                        maxIters=500,
                        confidence=0.99,
                    )
                    if matrix is not None:
                        a, b, tx = float(matrix[0, 0]), float(matrix[0, 1]), float(matrix[0, 2])
                        ty = float(matrix[1, 2])
                        est_scale = float(np.hypot(a, b))
                        if 0.70 <= est_scale <= 1.45:
                            scale = est_scale
                            rot_rad = float(np.arctan2(-b, a))
                            # Invert sign: background moves left -> camera turned right (+)
                            dx_px = -tx * self._scale_to_orig
                            dy_px = -ty * self._scale_to_orig
                            if inliers is not None and len(inliers) > 0:
                                inlier_ratio = float(np.mean(inliers))

        self._prev_gray = gray
        return CameraMotionSample(
            frame_idx=frame_idx,
            timestamp_sec=timestamp_sec,
            dt_sec=dt_sec,
            dx_px=dx_px,
            dy_px=dy_px,
            scale=scale,
            rotation_rad=rot_rad,
            inlier_ratio=inlier_ratio,
            tracked_points=tracked,
        )
