"""Engagement window segmentation and Hipfire/ADS aim metrics (100% pure math + SciPy).

All pixel-to-degree conversions strictly use `core.math_engine.pixels_to_degrees`
with the active frame height and current effective Vertical FOV (Hipfire or ADS tier).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np
from scipy.signal import savgol_filter


@dataclass
class FrameTelemetry:
    frame_idx: int
    timestamp_sec: float
    dt_sec: float
    is_ads: bool
    zoom_tier: str
    zoom_factor: float
    effective_vfov_deg: float
    cam_dyaw_deg: float
    cam_dpitch_deg: float
    cam_vel_yaw_dps: float
    cam_vel_pitch_dps: float
    target_track_id: int = -1
    error_x_deg: float | None = None
    error_y_deg: float | None = None
    error_radial_deg: float | None = None
    target_radius_deg: float = 0.8
    recoil_active: bool = False


@dataclass
class EngagementEpisode:
    episode_id: int
    start_sec: float
    end_sec: float
    duration_ms: float
    mode: str                 # "Hipfire" | "ADS"
    zoom_tier: str
    target_track_id: int
    classification: str       # "overshoot" | "undershoot" | "clean" | "tracking"
    overshoot_deg: float
    undershoot_deg: float
    micro_adjustment_ms: float | None
    tracking_jitter_dps: float
    smoothness_score: float
    recoil_frames_pct: float
    timestamps_sec: list[float] = field(default_factory=list)
    error_x_deg: list[float] = field(default_factory=list)
    error_y_deg: list[float] = field(default_factory=list)
    error_radial_deg: list[float] = field(default_factory=list)
    cam_vel_yaw_dps: list[float] = field(default_factory=list)
    effective_vfov_deg: float = 88.5


@dataclass
class BucketMetrics:
    bucket_name: str          # "Hipfire" or ADS tier label
    mode: str                 # "Hipfire" | "ADS"
    episodes_count: int
    flicks_count: int
    overshoot_rate: float     # %
    avg_overshoot_deg: float
    undershoot_rate: float    # %
    avg_undershoot_deg: float
    clean_rate: float         # %
    tracking_jitter_dps: float
    smoothness_score: float
    avg_micro_adjustment_ms: float | None


@dataclass
class AnalysisResult:
    video_path: str
    game_id: str
    dpi_used: float
    sensitivity: float
    fov: float
    backend_used: str
    total_frames: int
    processed_frames: int
    duration_sec: float
    processing_fps: float
    buckets: dict[str, BucketMetrics] = field(default_factory=dict)
    episodes: list[EngagementEpisode] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def save_json(self, output_path: str | Path) -> Path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path


def tag_vertical_recoil(frames: Sequence[FrameTelemetry]) -> None:
    """Basic vertical recoil separation.

    Flags frames where sharp vertical camera kick/pull-down occurs while horizontal
    crosshair error is already small, separating vertical recoil control from
    horizontal aiming accuracy.
    """
    if len(frames) < 4:
        return
    pitch_vels = np.array([f.cam_vel_pitch_dps for f in frames], dtype=np.float64)
    yaw_vels = np.array([abs(f.cam_vel_yaw_dps) for f in frames], dtype=np.float64)

    for i, f in enumerate(frames):
        # Negative pitch velocity = camera kicking UP; positive = pulling DOWN
        if f.error_x_deg is not None and abs(f.error_x_deg) < 3.0:
            win_start = max(0, i - 2)
            win_end = min(len(frames), i + 3)
            local_pitch = pitch_vels[win_start:win_end]
            local_yaw = yaw_vels[win_start:win_end]
            # Sharp vertical excursion/oscillation dominating horizontal motion
            if float(np.max(np.abs(local_pitch))) > 22.0 and float(np.mean(local_yaw)) < float(np.mean(np.abs(local_pitch))) * 0.85:
                f.recoil_active = True


def compute_jitter_and_smoothness(vel_series: np.ndarray) -> tuple[float, float]:
    """Extract high-frequency angular velocity jitter via Savitzky-Golay filter."""
    n = len(vel_series)
    if n < 3:
        return 0.0, 100.0

    if n >= 7:
        smooth = savgol_filter(vel_series, window_length=7, polyorder=2)
        residual = vel_series - smooth
    elif n >= 5:
        smooth = savgol_filter(vel_series, window_length=5, polyorder=2)
        residual = vel_series - smooth
    else:
        residual = np.diff(vel_series, n=2) if n >= 3 else np.zeros(1)

    jitter_dps = float(np.sqrt(np.mean(residual ** 2)))
    smoothness = float(100.0 * math.exp(-jitter_dps / 40.0))
    return round(jitter_dps, 2), round(max(0.0, min(100.0, smoothness)), 1)


def segment_engagements(
    frames: Sequence[FrameTelemetry],
    interest_radius_deg: float = 18.0,
    min_frames: int = 12,
    min_duration_sec: float = 0.25,
    max_gap_sec: float = 0.20,
    max_frame_jump_deg: float = 7.0,
) -> list[list[FrameTelemetry]]:
    """Extract clean engagement windows, merging brief muzzle-flash gaps and rejecting jump glitches."""
    segments: list[list[FrameTelemetry]] = []
    current: list[FrameTelemetry] = []
    last_valid_ts: float | None = None
    active_tid: int | None = None

    def _flush() -> None:
        nonlocal current, active_tid, last_valid_ts
        if len(current) >= min_frames:
            dur = current[-1].timestamp_sec - current[0].timestamp_sec
            if dur >= min_duration_sec:
                segments.append(current)
        current = []
        active_tid = None
        last_valid_ts = None

    for f in frames:
        in_window = (
            f.target_track_id != -1
            and f.error_x_deg is not None
            and f.error_y_deg is not None
            and f.error_radial_deg is not None
            and f.error_radial_deg <= interest_radius_deg
        )
        if in_window:
            if current and last_valid_ts is not None:
                gap_sec = f.timestamp_sec - last_valid_ts
                prev = current[-1]
                # Check for sudden target-switch or false-positive jump (>7 deg in one step
                # after accounting for camera rotation)
                assert prev.error_x_deg is not None and prev.error_y_deg is not None
                assert f.error_x_deg is not None and f.error_y_deg is not None
                jump_x = abs((f.error_x_deg - prev.error_x_deg) + f.cam_dyaw_deg)
                jump_y = abs((f.error_y_deg - prev.error_y_deg) + f.cam_dpitch_deg)
                if max(jump_x, jump_y) > max_frame_jump_deg and gap_sec <= 0.08:
                    # Drop single-frame glitch / jump rather than corrupting episode error curve
                    continue
                if gap_sec > max_gap_sec:
                    _flush()
                elif active_tid is not None and f.target_track_id != active_tid and max(jump_x, jump_y) > 4.5:
                    _flush()

            active_tid = f.target_track_id
            current.append(f)
            last_valid_ts = f.timestamp_sec
        else:
            if current and last_valid_ts is not None:
                if (f.timestamp_sec - last_valid_ts) > max_gap_sec:
                    _flush()

    _flush()
    return segments


def analyze_episode(episode_id: int, seg: Sequence[FrameTelemetry]) -> EngagementEpisode:
    """Classify a single engagement window (overshoot / undershoot / clean / tracking)."""
    ts = [round(f.timestamp_sec, 4) for f in seg]
    ex = np.array([f.error_x_deg if f.error_x_deg is not None else 0.0 for f in seg], dtype=np.float64)
    ey = np.array([f.error_y_deg if f.error_y_deg is not None else 0.0 for f in seg], dtype=np.float64)
    er = np.array([f.error_radial_deg if f.error_radial_deg is not None else 0.0 for f in seg], dtype=np.float64)
    vel_yaw = np.array([f.cam_vel_yaw_dps for f in seg], dtype=np.float64)
    radii = [f.target_radius_deg for f in seg if f.target_radius_deg > 0]
    hit_tol = max(0.35, min(1.6, float(np.median(radii)) * 0.45 if radii else 0.6))

    # Dominant mode and zoom tier inside this episode
    ads_frames = [f for f in seg if f.is_ads]
    is_ads = len(ads_frames) >= (len(seg) * 0.45)
    mode = "ADS" if is_ads else "Hipfire"
    if is_ads and ads_frames:
        tier_counts: dict[str, int] = {}
        for f in ads_frames:
            tier_counts[f.zoom_tier] = tier_counts.get(f.zoom_tier, 0) + 1
        zoom_tier = max(tier_counts.items(), key=lambda kv: kv[1])[0]
    else:
        zoom_tier = "Hipfire"

    # Horizontal signed approach: e(0) > 0 means target starts ahead of crosshair
    init_err = float(ex[0])
    s0 = 1.0 if init_err >= 0.0 else -1.0
    signed_e = s0 * ex
    flick_thresh = max(1.2, hit_tol * 1.5)

    # Trim disengagement / turn-away tail: once crosshair was near target (<3.5°)
    # and then leaves beyond 6.5° WITHOUT ever returning toward 0°, cut the tail
    tail_end = len(signed_e)
    was_near = False
    for idx in range(len(signed_e)):
        if abs(signed_e[idx]) <= 3.5:
            was_near = True
        elif was_near and abs(signed_e[idx]) > 6.5:
            if float(np.min(np.abs(signed_e[idx:]))) > 6.5:
                tail_end = idx
                break
    eval_e = signed_e[: max(3, tail_end)]
    eval_vel = vel_yaw[: max(3, tail_end)]

    classification = "tracking"
    overshoot_deg = 0.0
    undershoot_deg = 0.0
    micro_adj_ms: float | None = None

    # Turn-away guard: a valid flick MUST genuinely close error toward 0°
    closed_deg = float(eval_e[0] - np.min(eval_e))
    min_abs_err = float(np.min(np.abs(eval_e)))
    approached_target = (
        abs(init_err) >= flick_thresh
        and closed_deg >= max(1.0, abs(init_err) * 0.35)
        and min_abs_err <= max(3.5, abs(init_err) * 0.65)
    )

    if approached_target:
        overshoot_thresh = max(0.45, hit_tol * 0.6)

        # 1. Overshoot: must first cross 0° (signed_e <= 0), peak past 0°,
        #    and genuinely reverse back toward 0°
        zero_crossings = np.where(eval_e <= 0.0)[0]
        if len(zero_crossings) > 0:
            z_idx = int(zero_crossings[0])
            post_cross = eval_e[z_idx:]
            if len(post_cross) >= 2:
                rel_min_idx = int(np.argmin(post_cross))
                min_idx = z_idx + rel_min_idx
                min_e = float(eval_e[min_idx])
                if min_e < -overshoot_thresh and min_idx < len(eval_e) - 1:
                    after_min = eval_e[min_idx + 1 :]
                    recovery = float(np.max(after_min)) - min_e
                    if recovery >= 0.30 and float(np.max(after_min)) >= min_e * 0.70:
                        classification = "overshoot"
                        overshoot_deg = round(abs(min_e), 3)

        # 2. Undershoot: primary ballistic flick closes toward 0°, decelerates short of target,
        #    then resumes closing the remaining gap onto the target
        if classification == "tracking":
            abs_vel = np.abs(eval_vel)
            peak_idx = int(np.argmax(abs_vel))
            peak_vel = float(abs_vel[peak_idx])
            if peak_vel > 12.0 and peak_idx < len(eval_e) - 2:
                for k in range(peak_idx + 1, len(eval_e) - 1):
                    short_err = float(eval_e[k])
                    progressed = float(eval_e[0] - short_err)
                    if (
                        abs_vel[k] < peak_vel * 0.40
                        and progressed >= max(0.6, abs(init_err) * 0.15)
                        and short_err >= max(0.55, hit_tol * 0.75)
                    ):
                        rem_min = float(np.min(eval_e[k + 1 :]))
                        if short_err - rem_min >= 0.35 and rem_min <= max(2.5, hit_tol * 2.0):
                            classification = "undershoot"
                            undershoot_deg = round(short_err, 3)
                            break

        # 3. Clean flick: reached target zone without overshoot or undershoot stall
        if classification == "tracking":
            if min_abs_err <= max(0.75, hit_tol * 1.15):
                classification = "clean"

        # Micro-adjustment time: only for valid flicks that actually settle after peak velocity
        if classification in ("overshoot", "undershoot", "clean"):
            peak_idx = int(np.argmax(np.abs(eval_vel)))
            settle_tol = max(0.65, hit_tol * 1.1)
            for k in range(peak_idx + 1, len(eval_e)):
                if abs(eval_e[k]) <= settle_tol:
                    dt_ms = (seg[k].timestamp_sec - seg[peak_idx].timestamp_sec) * 1000.0
                    if dt_ms > 0.0:
                        micro_adj_ms = round(dt_ms, 1)
                    break

    jitter_dps, smoothness = compute_jitter_and_smoothness(vel_yaw)
    recoil_pct = round(100.0 * sum(1 for f in seg if f.recoil_active) / len(seg), 1)
    dur_ms = round(max(0.0, (seg[-1].timestamp_sec - seg[0].timestamp_sec) * 1000.0), 1)

    return EngagementEpisode(
        episode_id=episode_id,
        start_sec=round(seg[0].timestamp_sec, 3),
        end_sec=round(seg[-1].timestamp_sec, 3),
        duration_ms=dur_ms,
        mode=mode,
        zoom_tier=zoom_tier,
        target_track_id=seg[0].target_track_id,
        classification=classification,
        overshoot_deg=overshoot_deg,
        undershoot_deg=undershoot_deg,
        micro_adjustment_ms=micro_adj_ms,
        tracking_jitter_dps=jitter_dps,
        smoothness_score=smoothness,
        recoil_frames_pct=recoil_pct,
        timestamps_sec=ts,
        error_x_deg=[round(float(v), 3) for v in ex],
        error_y_deg=[round(float(v), 3) for v in ey],
        error_radial_deg=[round(float(v), 3) for v in er],
        cam_vel_yaw_dps=[round(float(v), 2) for v in vel_yaw],
        effective_vfov_deg=round(float(np.median([f.effective_vfov_deg for f in seg])), 2),
    )


def aggregate_buckets(episodes: Sequence[EngagementEpisode]) -> dict[str, BucketMetrics]:
    """Aggregate episode metrics separately for Hipfire and each ADS zoom tier."""
    grouped: dict[str, list[EngagementEpisode]] = {}
    for ep in episodes:
        key = "Hipfire" if ep.mode == "Hipfire" else f"ADS · {ep.zoom_tier}"
        grouped.setdefault(key, []).append(ep)

    buckets: dict[str, BucketMetrics] = {}
    for key, eps in grouped.items():
        mode = eps[0].mode
        flicks = [e for e in eps if e.classification in ("overshoot", "undershoot", "clean")]
        n_flicks = len(flicks)
        overs = [e for e in flicks if e.classification == "overshoot"]
        unders = [e for e in flicks if e.classification == "undershoot"]
        cleans = [e for e in flicks if e.classification == "clean"]

        over_rate = round(100.0 * len(overs) / n_flicks, 1) if n_flicks else 0.0
        under_rate = round(100.0 * len(unders) / n_flicks, 1) if n_flicks else 0.0
        clean_rate = round(100.0 * len(cleans) / n_flicks, 1) if n_flicks else 0.0

        avg_over = round(float(np.mean([e.overshoot_deg for e in overs])), 3) if overs else 0.0
        avg_under = round(float(np.mean([e.undershoot_deg for e in unders])), 3) if unders else 0.0
        avg_jitter = round(float(np.mean([e.tracking_jitter_dps for e in eps])), 2)
        avg_smooth = round(float(np.mean([e.smoothness_score for e in eps])), 1)
        micro_vals = [e.micro_adjustment_ms for e in flicks if e.micro_adjustment_ms is not None and e.micro_adjustment_ms > 0]
        avg_micro: float | None = round(float(np.mean(micro_vals)), 1) if micro_vals else None

        buckets[key] = BucketMetrics(
            bucket_name=key,
            mode=mode,
            episodes_count=len(eps),
            flicks_count=n_flicks,
            overshoot_rate=over_rate,
            avg_overshoot_deg=avg_over,
            undershoot_rate=under_rate,
            avg_undershoot_deg=avg_under,
            clean_rate=clean_rate,
            tracking_jitter_dps=avg_jitter,
            smoothness_score=avg_smooth,
            avg_micro_adjustment_ms=avg_micro,
        )
    return buckets
