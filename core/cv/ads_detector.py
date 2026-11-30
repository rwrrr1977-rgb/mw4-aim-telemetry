"""Hipfire / ADS / Zoom state detector using short-window scale pulses + optic vignette.

Anti-drift design:
- Slow forward camera movement (walking/sprinting) produces 1.001–1.015 scale/frame.
  We NEVER accumulate slow drift across frames.
- Hipfire <-> ADS transitions trigger ONLY on a sharp scale impulse over a 4–10 frame
  window (cumulative jump > 13%) or a strong peripheral optic vignette.
- High-magnification tiers (>= 3x / 4x–6x+) are strictly gated on actual peripheral
  optic vignette darkening; without vignette, ADS is capped to 1x–2x (red-dot/holo).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Sequence

import cv2
import numpy as np

from core.math_engine import ZoomTier, zoom_vfov


@dataclass
class AdsState:
    is_ads: bool
    zoom_factor: float
    matched_tier_label: str
    effective_vfov_deg: float
    vignette_score: float


def compute_vignette_score(frame_bgr: np.ndarray) -> float:
    """Estimate optic peripheral darkening/vignette in [0.0, 1.0]."""
    h, w = frame_bgr.shape[:2]
    small = cv2.resize(frame_bgr, (160, 90), interpolation=cv2.INTER_AREA) if w > 160 else frame_bgr
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
    sh, sw = gray.shape

    cy1, cy2 = int(sh * 0.30), int(sh * 0.70)
    cx1, cx2 = int(sw * 0.30), int(sw * 0.70)
    center_mean = float(np.mean(gray[cy1:cy2, cx1:cx2]))
    if center_mean < 10.0:
        return 0.0

    cw, ch = max(4, int(sw * 0.14)), max(4, int(sh * 0.16))
    corners = np.concatenate([
        gray[:ch, :cw].ravel(),
        gray[:ch, sw - cw :].ravel(),
        gray[sh - ch :, :cw].ravel(),
        gray[sh - ch :, sw - cw :].ravel(),
    ])
    edge_mean = float(np.mean(corners))
    ratio = max(0.0, (center_mean - edge_mean) / (center_mean + 1e-5))
    return float(min(1.0, ratio))


class AdsZoomDetector:
    """Pulse-based Hipfire <-> ADS detector with strict vignette gating for >=3x optics."""

    def __init__(
        self,
        hipfire_vfov_deg: float,
        zoom_tiers: Sequence[ZoomTier],
        window_frames: int = 8,
        min_frame_impulse: float = 0.016,      # Ignore <=1.6%/frame walking/sprinting expansion
        enter_pulse_threshold: float = 1.13,   # >=13% sharp zoom-in over 4–10 frames
        exit_pulse_threshold: float = 0.89,    # >=11% sharp zoom-out over 4–10 frames
        vignette_ads_threshold: float = 0.60,
        vignette_delta_threshold: float = 0.20,
    ) -> None:
        self.hipfire_vfov_deg = hipfire_vfov_deg
        self.zoom_tiers = list(zoom_tiers) if zoom_tiers else [ZoomTier("Hipfire", 1.0, 1.0)]
        self.window_frames = max(4, min(10, window_frames))
        self.min_frame_impulse = min_frame_impulse
        self.enter_pulse_threshold = enter_pulse_threshold
        self.exit_pulse_threshold = exit_pulse_threshold
        self.vignette_ads_threshold = vignette_ads_threshold
        self.vignette_delta_threshold = vignette_delta_threshold

        self._scale_window: deque[float] = deque(maxlen=self.window_frames)
        self._is_ads: bool = False
        self._locked_zoom: float = 1.0
        self._base_vignette: float | None = None
        self._cooldown_frames: int = 0

    def reset(self) -> None:
        self._scale_window.clear()
        self._is_ads = False
        self._locked_zoom = 1.0
        self._base_vignette = None
        self._cooldown_frames = 0

    def _match_tier(self, is_ads: bool, zoom_factor: float, allow_high_optics: bool) -> ZoomTier:
        if not is_ads:
            return next((t for t in self.zoom_tiers if t.zoom_factor <= 1.05), self.zoom_tiers[0])

        ads_tiers = [t for t in self.zoom_tiers if t.zoom_factor > 1.05]
        if not ads_tiers:
            return self.zoom_tiers[0]

        if not allow_high_optics:
            low_tiers = [t for t in ads_tiers if t.zoom_factor <= 2.2]
            if low_tiers:
                ads_tiers = low_tiers

        return min(ads_tiers, key=lambda t: abs(t.zoom_factor - zoom_factor))

    def update(self, frame_bgr: np.ndarray, frame_scale: float, inlier_ratio: float) -> AdsState:
        """Update ADS state without accumulating forward-walking scale drift."""
        vignette = compute_vignette_score(frame_bgr)
        if self._base_vignette is None:
            self._base_vignette = vignette

        clean_scale = frame_scale if inlier_ratio >= 0.40 else 1.0
        # Filter out slow walking/sprinting expansion (1.001–1.015/frame)
        impulse_scale = clean_scale if abs(clean_scale - 1.0) >= self.min_frame_impulse else 1.0
        self._scale_window.append(impulse_scale)

        pulse_prod = 1.0
        for s in self._scale_window:
            pulse_prod *= s

        vignette_delta = vignette - self._base_vignette
        optic_vignette_active = (
            vignette >= self.vignette_ads_threshold
            and vignette_delta >= self.vignette_delta_threshold
        )

        if self._cooldown_frames > 0:
            self._cooldown_frames -= 1

        if not self._is_ads:
            if self._cooldown_frames == 0 and (
                pulse_prod >= self.enter_pulse_threshold or optic_vignette_active
            ):
                self._is_ads = True
                if optic_vignette_active:
                    self._locked_zoom = float(np.clip(max(pulse_prod, 3.0), 1.5, 8.0))
                else:
                    # Without dark optic vignette, cap detected ADS zoom to 1x–2x range
                    self._locked_zoom = float(np.clip(pulse_prod, 1.25, 2.0))
                self._scale_window.clear()
                self._cooldown_frames = 4
            else:
                # Adapt baseline vignette slowly during Hipfire
                self._base_vignette = 0.96 * self._base_vignette + 0.04 * vignette
        else:
            if self._cooldown_frames == 0 and (
                pulse_prod <= self.exit_pulse_threshold and not optic_vignette_active
            ):
                self._is_ads = False
                self._locked_zoom = 1.0
                self._scale_window.clear()
                self._cooldown_frames = 4
            elif optic_vignette_active and pulse_prod >= 1.15:
                # Magnified scope toggle while already in ADS with vignette
                self._locked_zoom = float(np.clip(self._locked_zoom * pulse_prod, 1.5, 8.0))
                self._scale_window.clear()

        tier = self._match_tier(self._is_ads, self._locked_zoom, allow_high_optics=optic_vignette_active)
        eff_zoom = tier.zoom_factor if self._is_ads else 1.0
        eff_vfov = zoom_vfov(self.hipfire_vfov_deg, eff_zoom)

        return AdsState(
            is_ads=self._is_ads,
            zoom_factor=round(self._locked_zoom if self._is_ads else 1.0, 3),
            matched_tier_label=tier.label,
            effective_vfov_deg=eff_vfov,
            vignette_score=round(vignette, 3),
        )
