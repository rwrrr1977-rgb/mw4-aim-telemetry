"""Module D: Hardware-Aware Aim Advisor & Multi-Report Session Aggregator (`core/advisor.py`).

100% offline, deterministic, mathematically grounded sensitivity & ADS recommendations:
- Loads & merges one or multiple `*_report.json` files into a unified session report.
- Enforces sample-size confidence gating (<5 valid flicks -> "Мало данных", no drastic shift).
- Respects `HardwareProfile` (`jitter_tolerance_multiplier`, `surface_control_index`,
  gentle surface-aware adjustment step 3–6% for glass / 5–10% for cloth, 180° pad width limit,
  and mouse firmware warnings).
- Separately evaluates Hipfire and every detected ADS zoom tier.
- Automatically converts recommended Hipfire (360° Distance) & ADS (MDV 0%/100%) values
  for all games in `games.json` using `core/math_engine.py`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Sequence

from core.cv.metrics import (
    AnalysisResult,
    BucketMetrics,
    EngagementEpisode,
    aggregate_buckets,
)
from core.hardware_profile import HardwareProfile
from core.math_engine import (
    GamePreset,
    UserGameProfile,
    calculate_cm_per_360,
    calculate_sensitivity_from_cm360,
    convert_sensitivity,
    evaluate_ergonomics_corridor,
)

MIN_FLICKS_FOR_RECOMMENDATION = 5
BASE_JITTER_THRESHOLD_DPS = 32.0  # Baseline acceptable tracking jitter on cloth + 60g mouse


def _fmt_val(value: float, decimals: int, suffix: str = "") -> str:
    if decimals <= 0:
        return f"{round(value):.0f}{suffix}"
    return f"{value:.{decimals}f}{suffix}"


@dataclass
class SlotRecommendation:
    bucket_name: str               # "Hipfire" or "ADS · <tier>"
    mode: str                      # "Hipfire" | "ADS"
    tier_label: str                # "Hipfire" or ZoomTier.label
    setting_name: str              # Exact in-game settings menu label
    status: str                    # "low_data" | "optimal" | "lower_sens" | "raise_sens"
    confidence_label: str          # "Мало данных" | "Средняя" | "Высокая"
    episodes_count: int
    flicks_count: int
    overshoot_rate: float
    avg_overshoot_deg: float
    undershoot_rate: float
    avg_undershoot_deg: float
    smoothness_score: float
    tracking_jitter_dps: float
    avg_micro_adjustment_ms: float | None
    delta_pct: float               # Recommended % change to sens / ADS multiplier (e.g. -6.0 or +4.0)
    current_value: float           # Rounded to game precision
    recommended_value: float       # Rounded to game precision
    current_display: str           # Formatted string ready for UI (e.g. "0.90")
    recommended_display: str       # Formatted string ready for game settings (e.g. "0.85")
    action_summary: str            # e.g. "Поставить 0.85 (было 0.90 · -6.0%)"
    current_cm360: float
    recommended_cm360: float
    reason: str
    jitter_note: str | None = None


@dataclass
class CrossGameSuggestion:
    game_id: str
    game_name: str
    sens_unit: str
    sens_decimals: int
    fov: float
    hipfire_360_sens: float
    mdv_0_sens: float
    mdv_100_sens: float
    cm_per_360: float


@dataclass
class AdsPhaseSummary:
    ads_episodes: int = 0
    ads_in_overshoots: int = 0
    ads_in_undershoots: int = 0
    ads_in_avg_err_deg: float = 0.0
    ads_hold_avg_err_deg: float = 0.0
    ads_hold_avg_jitter_dps: float = 0.0
    ads_out_errors: int = 0
    ads_out_avg_err_deg: float = 0.0


@dataclass
class AdvisorReport:
    game_id: str
    game_name: str
    dpi_used: float
    reports_merged: int
    total_episodes: int
    current_hipfire_sens: float
    recommended_hipfire_sens: float
    current_hipfire_cm360: float
    recommended_hipfire_cm360: float
    primary_label: str             # Exact setting name for top verdict card (Hipfire or changed ADS slot)
    primary_current_display: str   # e.g. "0.90" or "2.90 (29.8 см/360°)"
    primary_recommended_display: str  # e.g. "0.85" or "2.73"
    primary_recommended_sub: str   # e.g. "было 0.90 · -6.0%" or "было 2.90 · -6.0% | 31.8 см/360°"
    primary_copy_value: str        # Plain number to copy into clipboard (e.g. "0.85")
    overall_confidence: str
    headline: str
    slot_recommendations: list[SlotRecommendation] = field(default_factory=list)
    cross_game_table: list[CrossGameSuggestion] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ads_phase_summary: AdsPhaseSummary = field(default_factory=AdsPhaseSummary)
    timing_notes: list[str] = field(default_factory=list)
    adaptation_note: str | None = None
    ergonomics_note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [
            f"# Aim VOD Advisor — {self.game_name}",
            "",
            f"- **DPI (effective):** `{self.dpi_used:.1f}`",
            f"- **Объединено отчётов:** `{self.reports_merged}` (эпизодов: `{self.total_episodes}`)",
            f"- **Hipfire сенса:** `{self.current_hipfire_sens:.4f}` (`{self.current_hipfire_cm360:.2f} см/360°`) → "
            f"**`{self.recommended_hipfire_sens:.4f}`** (`{self.recommended_hipfire_cm360:.2f} см/360°`)",
            f"- **Достоверность:** {self.overall_confidence}",
            f"- **Вердикт:** {self.headline}",
            "",
            "## Рекомендации по прицелам",
            "",
            "| Слот | Статус | Флики | Перелёты | Недолёты | Плавность | Доводка | Коррекция | Причина |",
            "|---|---|---:|---:|---:|---:|---:|---:|---|",
        ]
        for s in self.slot_recommendations:
            micro = f"{s.avg_micro_adjustment_ms:.0f} мс" if s.avg_micro_adjustment_ms is not None else "—"
            delta = f"{s.delta_pct:+.1f}%" if abs(s.delta_pct) > 0.01 else "0%"
            lines.append(
                f"| {s.bucket_name} | {s.confidence_label} | {s.flicks_count} | "
                f"{s.overshoot_rate:.0f}% ({s.avg_overshoot_deg:.2f}°) | "
                f"{s.undershoot_rate:.0f}% ({s.avg_undershoot_deg:.2f}°) | "
                f"{s.smoothness_score:.0f}/100 | {micro} | {delta} | {s.reason} |"
            )

        if self.warnings:
            lines.extend(["", "## Предупреждения (коврик и прошивка)", ""])
            for w in self.warnings:
                lines.append(f"- {w}")

        if self.cross_game_table:
            lines.extend([
                "",
                "## Автопересчёт в другие игры",
                "",
                "| Игра | FOV | 360° Distance (Hipfire) | MDV 0% | MDV 100% | cm/360° |",
                "|---|---:|---:|---:|---:|---:|",
            ])
            for row in self.cross_game_table:
                u = "%" if row.sens_unit == "percent" else ""
                lines.append(
                    f"| {row.game_name} | {row.fov:.1f} | {row.hipfire_360_sens:.4f}{u} | "
                    f"{row.mdv_0_sens:.4f}{u} | {row.mdv_100_sens:.4f}{u} | {row.cm_per_360:.2f} см |"
                )
        return "\n".join(lines) + "\n"


def load_analysis_result_json(json_path: str | Path) -> AnalysisResult:
    """Deserialize an `AnalysisResult` saved by Stage 3."""
    raw = json.loads(Path(json_path).read_text(encoding="utf-8"))
    episodes = [
        EngagementEpisode(
            episode_id=int(e["episode_id"]),
            start_sec=float(e["start_sec"]),
            end_sec=float(e["end_sec"]),
            duration_ms=float(e["duration_ms"]),
            mode=str(e["mode"]),
            zoom_tier=str(e["zoom_tier"]),
            target_track_id=int(e.get("target_track_id", -1)),
            classification=str(e["classification"]),
            overshoot_deg=float(e.get("overshoot_deg", 0.0)),
            undershoot_deg=float(e.get("undershoot_deg", 0.0)),
            micro_adjustment_ms=e.get("micro_adjustment_ms"),
            tracking_jitter_dps=float(e.get("tracking_jitter_dps", 0.0)),
            smoothness_score=float(e.get("smoothness_score", 100.0)),
            recoil_frames_pct=float(e.get("recoil_frames_pct", 0.0)),
            timestamps_sec=[float(v) for v in e.get("timestamps_sec", [])],
            error_x_deg=[float(v) for v in e.get("error_x_deg", [])],
            error_y_deg=[float(v) for v in e.get("error_y_deg", [])],
            error_radial_deg=[float(v) for v in e.get("error_radial_deg", [])],
            cam_vel_yaw_dps=[float(v) for v in e.get("cam_vel_yaw_dps", [])],
            effective_vfov_deg=float(e.get("effective_vfov_deg", 88.5)),
        )
        for e in raw.get("episodes", [])
    ]
    buckets = aggregate_buckets(episodes)
    return AnalysisResult(
        video_path=str(raw.get("video_path", "")),
        game_id=str(raw.get("game_id", "call_of_duty")),
        dpi_used=float(raw.get("dpi_used", 1600.0)),
        sensitivity=float(raw.get("sensitivity", 1.0)),
        fov=float(raw.get("fov", 100.0)),
        backend_used=str(raw.get("backend_used", "CPU")),
        total_frames=int(raw.get("total_frames", 0)),
        processed_frames=int(raw.get("processed_frames", 0)),
        duration_sec=float(raw.get("duration_sec", 0.0)),
        processing_fps=float(raw.get("processing_fps", 0.0)),
        buckets=buckets,
        episodes=episodes,
        notes=[str(n) for n in raw.get("notes", [])],
    )


def merge_analysis_results(results: Sequence[AnalysisResult]) -> AnalysisResult:
    """Combine multiple VOD reports into one aggregated session `AnalysisResult`."""
    if not results:
        raise ValueError("Need at least one AnalysisResult to merge")
    if len(results) == 1:
        return results[0]

    merged_episodes: list[EngagementEpisode] = []
    next_id = 1
    for res in results:
        for ep in res.episodes:
            copied = EngagementEpisode(
                episode_id=next_id,
                start_sec=ep.start_sec,
                end_sec=ep.end_sec,
                duration_ms=ep.duration_ms,
                mode=ep.mode,
                zoom_tier=ep.zoom_tier,
                target_track_id=ep.target_track_id,
                classification=ep.classification,
                overshoot_deg=ep.overshoot_deg,
                undershoot_deg=ep.undershoot_deg,
                micro_adjustment_ms=ep.micro_adjustment_ms,
                tracking_jitter_dps=ep.tracking_jitter_dps,
                smoothness_score=ep.smoothness_score,
                recoil_frames_pct=ep.recoil_frames_pct,
                timestamps_sec=list(ep.timestamps_sec),
                error_x_deg=list(ep.error_x_deg),
                error_y_deg=list(ep.error_y_deg),
                error_radial_deg=list(ep.error_radial_deg),
                cam_vel_yaw_dps=list(ep.cam_vel_yaw_dps),
                effective_vfov_deg=ep.effective_vfov_deg,
            )
            merged_episodes.append(copied)
            next_id += 1

    base = results[-1]
    return AnalysisResult(
        video_path=base.video_path,
        game_id=base.game_id,
        dpi_used=base.dpi_used,
        sensitivity=base.sensitivity,
        fov=base.fov,
        backend_used=base.backend_used,
        total_frames=sum(r.total_frames for r in results),
        processed_frames=sum(r.processed_frames for r in results),
        duration_sec=round(sum(r.duration_sec for r in results), 2),
        processing_fps=base.processing_fps,
        buckets=aggregate_buckets(merged_episodes),
        episodes=merged_episodes,
        notes=[f"Объединено отчётов сессии: {len(results)}"],
    )


def _confidence_label(flicks: int, lang: str = "ru") -> str:
    if lang == "en":
        if flicks < MIN_FLICKS_FOR_RECOMMENDATION:
            return "Low Data (more clips needed)"
        if flicks < 15:
            return "Medium"
        return "High"
    if flicks < MIN_FLICKS_FOR_RECOMMENDATION:
        return "Мало данных (нужно больше клипов)"
    if flicks < 15:
        return "Средняя"
    return "Высокая"


def _extract_tier_label(bucket_name: str) -> str:
    if bucket_name == "Hipfire":
        return "Hipfire"
    if bucket_name.startswith("ADS · "):
        return bucket_name[len("ADS · ") :]
    return bucket_name


def _analyze_ads_phases(episodes: Sequence[EngagementEpisode]) -> AdsPhaseSummary:
    """Split ADS episodes into MW4 phases: ADS-in (entry), ADS-hold (tracking), and ADS-out (exit)."""
    summary = AdsPhaseSummary()
    ads_eps = [e for e in episodes if e.mode == "ADS"]
    if not ads_eps:
        return summary

    in_errs: list[float] = []
    hold_errs: list[float] = []
    hold_jitters: list[float] = []
    out_errs: list[float] = []

    ordered = sorted(episodes, key=lambda e: e.start_sec)
    ads_end_times = [e.end_sec for e in ads_eps]

    for ep in ads_eps:
        summary.ads_episodes += 1
        errs = [abs(v) for v in ep.error_x_deg]
        n = len(errs)
        if n >= 4:
            i_end = max(2, int(n * 0.28))
            o_start = min(n - 1, max(i_end + 1, int(n * 0.75)))
            in_seg = errs[:i_end]
            hold_seg = errs[i_end:o_start] or errs[i_end:]
            out_seg = errs[o_start:]

            in_peak = max(in_seg)
            hold_mean = sum(hold_seg) / len(hold_seg)
            out_peak = max(out_seg)

            in_errs.append(in_peak)
            hold_errs.append(hold_mean)
            hold_jitters.append(ep.tracking_jitter_dps)
            out_errs.append(out_peak)

            if ep.classification == "overshoot" and in_peak >= 1.2:
                summary.ads_in_overshoots += 1
            elif ep.classification == "undershoot" and in_peak >= 1.2:
                summary.ads_in_undershoots += 1

            # Spike during exit phase compared to steady ADS-hold indicates ADS-out transition error
            if out_peak > hold_mean + 1.6 and out_peak >= 2.2:
                summary.ads_out_errors += 1
        else:
            if ep.classification == "overshoot":
                summary.ads_in_overshoots += 1
            elif ep.classification == "undershoot":
                summary.ads_in_undershoots += 1

    # Also detect Hipfire episodes starting right after ADS-out (<0.5s) with immediate overshoot/error
    for ep in ordered:
        if ep.mode == "Hipfire" and ep.classification in ("overshoot", "undershoot"):
            if any(0.0 <= (ep.start_sec - t_end) <= 0.50 for t_end in ads_end_times):
                summary.ads_out_errors += 1
                if ep.error_x_deg:
                    out_errs.append(max(abs(v) for v in ep.error_x_deg[:3]))

    summary.ads_in_avg_err_deg = round(sum(in_errs) / len(in_errs), 2) if in_errs else 0.0
    summary.ads_hold_avg_err_deg = round(sum(hold_errs) / len(hold_errs), 2) if hold_errs else 0.0
    summary.ads_hold_avg_jitter_dps = round(sum(hold_jitters) / len(hold_jitters), 1) if hold_jitters else 0.0
    summary.ads_out_avg_err_deg = round(sum(out_errs) / len(out_errs), 2) if out_errs else 0.0
    return summary


def _evaluate_slot(
    bucket: BucketMetrics,
    game: GamePreset,
    profile: UserGameProfile,
    hardware: HardwareProfile,
    eff_dpi: float,
    phase_summary: AdsPhaseSummary | None = None,
    lang: str = "ru",
) -> SlotRecommendation:
    is_en = lang == "en"
    cm_unit = "cm/360°" if is_en else "см/360°"
    dps_unit = "°/s" if is_en else "°/с"
    tier_label = _extract_tier_label(bucket.bucket_name)
    is_hipfire = bucket.mode == "Hipfire"

    if is_hipfire:
        current_val = profile.sensitivity
        current_cm360 = calculate_cm_per_360(eff_dpi, profile.sensitivity, game.yaw)
        decimals = game.sens_decimals
        unit_suffix = "%" if game.sens_unit == "percent" else ""
        setting_name = "Mouse Sensitivity (Hipfire)" if is_en else game.hipfire_setting_name
    else:
        tier = next((t for t in profile.zoom_tiers if t.label == tier_label), None)
        current_val = tier.multiplier if tier is not None else 1.0
        current_cm360 = calculate_cm_per_360(eff_dpi, profile.sensitivity, game.yaw, current_val)
        decimals = game.ads_decimals
        unit_suffix = ""
        setting_name = f"ADS ({tier_label})" if is_en else f"{game.ads_setting_prefix} ({tier_label})"

    cur_rounded = round(current_val, decimals)
    cur_disp = _fmt_val(cur_rounded, decimals, unit_suffix)
    conf_lbl = _confidence_label(bucket.flicks_count, lang=lang)

    # Hardware-aware jitter & glide/inertia evaluation
    jitter_limit = BASE_JITTER_THRESHOLD_DPS * hardware.jitter_tolerance_multiplier()
    jitter_note: str | None = None
    if bucket.tracking_jitter_dps > jitter_limit:
        jitter_note = (
            f"Elevated micro-jitter ({bucket.tracking_jitter_dps:.1f}{dps_unit} vs {jitter_limit:.1f}{dps_unit} limit for {hardware.pad_surface_type} / {hardware.mouse_weight_class})."
            if is_en
            else f"Повышенный микроджиттер ({bucket.tracking_jitter_dps:.1f}{dps_unit} при пороге {jitter_limit:.1f}{dps_unit} для {hardware.pad_surface_type} / {hardware.mouse_weight_class})."
        )
    elif hardware.pad_surface_type == "speed_glass" and bucket.tracking_jitter_dps > BASE_JITTER_THRESHOLD_DPS:
        jitter_note = (
            f"Micro-jitter {bucket.tracking_jitter_dps:.1f}{dps_unit} is within tolerance for Speed/Glass + {hardware.mouse_weight_class} — not penalized."
            if is_en
            else f"Микроджиттер {bucket.tracking_jitter_dps:.1f}{dps_unit} в пределах допуска для Speed/Glass + {hardware.mouse_weight_class} — не штрафуется."
        )

    # Sample-size guard: <5 valid flicks -> no drastic shift
    if bucket.flicks_count < MIN_FLICKS_FOR_RECOMMENDATION:
        return SlotRecommendation(
            bucket_name=bucket.bucket_name,
            mode=bucket.mode,
            tier_label=tier_label,
            setting_name=setting_name,
            status="low_data",
            confidence_label=conf_lbl,
            episodes_count=bucket.episodes_count,
            flicks_count=bucket.flicks_count,
            overshoot_rate=bucket.overshoot_rate,
            avg_overshoot_deg=bucket.avg_overshoot_deg,
            undershoot_rate=bucket.undershoot_rate,
            avg_undershoot_deg=bucket.avg_undershoot_deg,
            smoothness_score=bucket.smoothness_score,
            tracking_jitter_dps=bucket.tracking_jitter_dps,
            avg_micro_adjustment_ms=bucket.avg_micro_adjustment_ms,
            delta_pct=0.0,
            current_value=cur_rounded,
            recommended_value=cur_rounded,
            current_display=cur_disp,
            recommended_display=cur_disp,
            action_summary=f"Keep {cur_disp} (low data)" if is_en else f"Оставить {cur_disp} (мало данных)",
            current_cm360=round(current_cm360, 2),
            recommended_cm360=round(current_cm360, 2),
            reason=(
                f"Keep {cur_disp} — insufficient sample ({bucket.flicks_count}/{MIN_FLICKS_FOR_RECOMMENDATION} min flicks)."
                if is_en
                else f"Оставить {cur_disp} — мало данных ({bucket.flicks_count} из {MIN_FLICKS_FOR_RECOMMENDATION} мин. фликов)."
            ),
            jitter_note=jitter_note,
        )

    step_min, step_max = hardware.recommended_overshoot_step_pct()
    imbalance = bucket.overshoot_rate - bucket.undershoot_rate  # positive -> overshooting

    # Within +-10% balance -> Optimal (do NOT penalize acceptable glass micro-jitter)
    if abs(imbalance) <= 10.0:
        return SlotRecommendation(
            bucket_name=bucket.bucket_name,
            mode=bucket.mode,
            tier_label=tier_label,
            setting_name=setting_name,
            status="optimal",
            confidence_label=conf_lbl,
            episodes_count=bucket.episodes_count,
            flicks_count=bucket.flicks_count,
            overshoot_rate=bucket.overshoot_rate,
            avg_overshoot_deg=bucket.avg_overshoot_deg,
            undershoot_rate=bucket.undershoot_rate,
            avg_undershoot_deg=bucket.avg_undershoot_deg,
            smoothness_score=bucket.smoothness_score,
            tracking_jitter_dps=bucket.tracking_jitter_dps,
            avg_micro_adjustment_ms=bucket.avg_micro_adjustment_ms,
            delta_pct=0.0,
            current_value=cur_rounded,
            recommended_value=cur_rounded,
            current_display=cur_disp,
            recommended_display=cur_disp,
            action_summary=f"Keep {cur_disp} (optimal)" if is_en else f"Оставить {cur_disp} (оптимально)",
            current_cm360=round(current_cm360, 2),
            recommended_cm360=round(current_cm360, 2),
            reason=(
                f"Keep {cur_disp} — balanced flick distribution (overshoot {bucket.overshoot_rate:.0f}% vs undershoot {bucket.undershoot_rate:.0f}%)."
                if is_en
                else f"Оставить {cur_disp} — баланс в норме (перелёты {bucket.overshoot_rate:.0f}% vs недолёты {bucket.undershoot_rate:.0f}%)."
            ),
            jitter_note=jitter_note,
        )

    # Scale gentle adjustment step linearly between step_min and step_max based on imbalance & error magnitude
    severity = min(1.0, (abs(imbalance) - 10.0) / 50.0)
    err_deg = bucket.avg_overshoot_deg if imbalance > 0 else bucket.avg_undershoot_deg
    err_boost = min(0.35, max(0.0, (err_deg - 1.0) * 0.15))
    jitter_boost = 0.15 if (imbalance > 0 and bucket.tracking_jitter_dps > jitter_limit) else 0.0
    t = min(1.0, severity + err_boost + jitter_boost)
    step_pct = round(step_min + (step_max - step_min) * t, 1)

    if imbalance > 0:
        # 1-3-1 adaptation guard: avoid aggressive Hipfire drop on mild overshoots
        if is_hipfire and hardware.finger_layout == "1-3-1" and bucket.avg_overshoot_deg <= 2.6:
            step_pct = round(max(2.0, step_pct * 0.5), 1)
        # Optic position "close" guard: visual recoil/shake in ADS-hold can mimic high sens
        optic_pos = getattr(profile, "optic_position", "far")
        ads_hold_unstable = (
            not is_hipfire
            and optic_pos == "close"
            and (
                (phase_summary is not None and (phase_summary.ads_hold_avg_err_deg >= 0.7 or phase_summary.ads_hold_avg_jitter_dps > jitter_limit * 0.8))
                or bucket.tracking_jitter_dps > jitter_limit * 0.8
                or bucket.avg_overshoot_deg <= 2.4
            )
        )
        if ads_hold_unstable:
            step_pct = round(max(2.0, step_pct * 0.6), 1)
        delta_pct = -step_pct
        rec_raw = current_val * (1.0 + delta_pct / 100.0)
        rec_val = round(rec_raw, decimals)
        if rec_val == cur_rounded:
            rec_val = round(cur_rounded - (10 ** (-decimals)), decimals)
        rec_cm360 = (
            calculate_cm_per_360(eff_dpi, rec_val, game.yaw)
            if is_hipfire
            else calculate_cm_per_360(eff_dpi, profile.sensitivity, game.yaw, rec_val)
        )
        status = "lower_sens"
        rec_disp = _fmt_val(rec_val, decimals, unit_suffix)
        action_summary = (
            f"{rec_disp} instead of {cur_disp} ({delta_pct:+.1f}% · {rec_cm360:.1f} {cm_unit})"
            if is_en
            else f"{rec_disp} вместо {cur_disp} ({delta_pct:+.1f}% · {rec_cm360:.1f} {cm_unit})"
        )
        timing = getattr(profile, "ads_transition_timing", "gradual")
        timing_hint = ""
        if not is_hipfire and timing == "instant" and phase_summary and phase_summary.ads_in_overshoots > 0:
            timing_hint = (
                " Instant applies ADS multiplier immediately on ADS-in — also test Gradual if overshoots persist."
                if is_en
                else " При Instant множитель включается сразу на ADS-in — при повторении проверь Gradual."
            )
        optic_hint = ""
        if ads_hold_unstable:
            optic_hint = (
                " Optic Position = Close increases visual shake in ADS-hold — test Far before lowering further."
                if is_en
                else " Положение прицела Close усиливает визуальную тряску в ADS-hold — проверь Far перед сильным снижением."
            )
        glide_hint = ""
        if hardware.pad_surface_type == "speed_glass" and hardware.mouse_weight_class == "ultralight":
            glide_hint = (
                " Low-friction Speed/Glass + Ultralight glide accounted for (gentle step)."
                if is_en
                else " Учтён низкий фрикцион Speed/Glass + Ultralight (щадящий шаг)."
            )
        reason = (
            f"{setting_name}: {rec_disp} instead of {cur_disp} — overshoots {bucket.overshoot_rate:.0f}% (avg {bucket.avg_overshoot_deg:.2f}°).{timing_hint}{optic_hint}{glide_hint}"
            if is_en
            else f"{setting_name}: {rec_disp} вместо {cur_disp} — перелёты {bucket.overshoot_rate:.0f}% (ср. {bucket.avg_overshoot_deg:.2f}°).{timing_hint}{optic_hint}{glide_hint}"
        )
    else:
        delta_pct = step_pct
        rec_raw = current_val * (1.0 + delta_pct / 100.0)
        rec_val = round(rec_raw, decimals)
        if rec_val == cur_rounded:
            rec_val = round(cur_rounded + (10 ** (-decimals)), decimals)
        rec_cm360 = (
            calculate_cm_per_360(eff_dpi, rec_val, game.yaw)
            if is_hipfire
            else calculate_cm_per_360(eff_dpi, profile.sensitivity, game.yaw, rec_val)
        )
        status = "raise_sens"
        rec_disp = _fmt_val(rec_val, decimals, unit_suffix)
        action_summary = (
            f"{rec_disp} instead of {cur_disp} ({delta_pct:+.1f}% · {rec_cm360:.1f} {cm_unit})"
            if is_en
            else f"{rec_disp} вместо {cur_disp} ({delta_pct:+.1f}% · {rec_cm360:.1f} {cm_unit})"
        )
        timing = getattr(profile, "ads_transition_timing", "gradual")
        timing_hint = ""
        if not is_hipfire and timing == "gradual" and phase_summary and phase_summary.ads_in_undershoots > 0:
            timing_hint = (
                " Gradual smooths speed across the zoom animation — test Instant for snappier switches."
                if is_en
                else " При Gradual переход сглажен по анимации — для резких переводов проверь Instant."
            )
        inertia_hint = ""
        if hardware.pad_surface_type == "control" or hardware.mouse_weight_class == "heavy":
            inertia_hint = (
                " Higher static friction/inertia (Control / Heavy) accounted for."
                if is_en
                else " Учтено повышенное трение/инерция (Control / Heavy)."
            )
        reason = (
            f"{setting_name}: {rec_disp} instead of {cur_disp} — undershoots {bucket.undershoot_rate:.0f}% (avg {bucket.avg_undershoot_deg:.2f}°).{timing_hint}{inertia_hint}"
            if is_en
            else f"{setting_name}: {rec_disp} вместо {cur_disp} — недолёты {bucket.undershoot_rate:.0f}% (ср. {bucket.avg_undershoot_deg:.2f}°).{timing_hint}{inertia_hint}"
        )

    return SlotRecommendation(
        bucket_name=bucket.bucket_name,
        mode=bucket.mode,
        tier_label=tier_label,
        setting_name=setting_name,
        status=status,
        confidence_label=conf_lbl,
        episodes_count=bucket.episodes_count,
        flicks_count=bucket.flicks_count,
        overshoot_rate=bucket.overshoot_rate,
        avg_overshoot_deg=bucket.avg_overshoot_deg,
        undershoot_rate=bucket.undershoot_rate,
        avg_undershoot_deg=bucket.avg_undershoot_deg,
        smoothness_score=bucket.smoothness_score,
        tracking_jitter_dps=bucket.tracking_jitter_dps,
        avg_micro_adjustment_ms=bucket.avg_micro_adjustment_ms,
        delta_pct=delta_pct,
        current_value=cur_rounded,
        recommended_value=rec_val,
        current_display=cur_disp,
        recommended_display=rec_disp,
        action_summary=action_summary,
        current_cm360=round(current_cm360, 2),
        recommended_cm360=round(rec_cm360, 2),
        reason=reason,
        jitter_note=jitter_note,
    )


def build_advisor_report(
    results: AnalysisResult | Sequence[AnalysisResult],
    game: GamePreset,
    profile: UserGameProfile,
    hardware: HardwareProfile,
    all_games: dict[str, GamePreset],
    all_profiles: dict[str, UserGameProfile] | None = None,
    eff_dpi: float | None = None,
    lang: str = "ru",
) -> AdvisorReport:
    """Generate complete hardware-aware AdvisorReport from 1+ AnalysisResults."""
    is_en = lang == "en"
    cm_unit = "cm/360°" if is_en else "см/360°"
    if isinstance(results, AnalysisResult):
        merged = results
        n_reports = 1
    else:
        merged = merge_analysis_results(results)
        n_reports = len(results)

    dpi = float(eff_dpi) if eff_dpi and eff_dpi > 0 else hardware.mouse.effective_dpi_x
    cur_hip_cm = calculate_cm_per_360(dpi, profile.sensitivity, game.yaw)

    phase_summary = _analyze_ads_phases(merged.episodes)
    slots: list[SlotRecommendation] = []
    # Sort Hipfire first, then ADS tiers alphabetically
    ordered_keys = sorted(merged.buckets.keys(), key=lambda k: (0 if k == "Hipfire" else 1, k))
    for k in ordered_keys:
        slots.append(_evaluate_slot(merged.buckets[k], game, profile, hardware, dpi, phase_summary, lang=lang))

    hip_slot = next((s for s in slots if s.mode == "Hipfire"), None)
    rec_hip_sens = hip_slot.recommended_value if hip_slot is not None else profile.sensitivity
    rec_hip_cm = calculate_cm_per_360(dpi, rec_hip_sens, game.yaw)

    ergo = evaluate_ergonomics_corridor(rec_hip_cm, hardware.grip_type, hardware.space_cm, lang=lang)
    warnings = list(hardware.collect_warnings(lang=lang))
    if not ergo.fits_180:
        warnings.insert(0, ergo.message)
    elif not ergo.in_grip_corridor:
        warnings.append(ergo.message)

    # MW4 (2026) ADS Transition Timing & 1-3-1 Adaptation Diagnostics
    timing = getattr(profile, "ads_transition_timing", "gradual")
    ads_sens_type = getattr(profile, "ads_sens_type", "relative")
    timing_notes: list[str] = []

    if ads_sens_type == "legacy":
        timing_notes.append(
            "ADS Sens Type = Legacy: Monitor Distance Coefficient (MDC) slider does not apply; Relative is recommended for consistent MW4 muscle memory."
            if is_en
            else "Режим ADS = Legacy: ползунок Monitor Distance Coefficient (MDC) не применяется; для предсказуемой мышечной памяти в MW4 рекомендуется Relative."
        )
    if timing == "instant":
        if phase_summary.ads_in_overshoots > 0:
            timing_notes.append(
                f"ADS-in ({phase_summary.ads_in_overshoots} overshoots): Instant applies ADS multiplier immediately on RMB press — test the lowered slot multiplier or Gradual."
                if is_en
                else f"ADS-in ({phase_summary.ads_in_overshoots} перелёт.): при Instant множитель ADS включается мгновенно в момент нажатия ПКМ — проверь сниженный множитель слота или режим Gradual."
            )
        if phase_summary.ads_out_errors > 0:
            timing_notes.append(
                f"ADS-out ({phase_summary.ads_out_errors} exit spikes): in MW4 with Instant, hipfire sensitivity returns only after the full ADS-out animation completes — account for exit delay before lowering base sens."
                if is_en
                else f"ADS-out ({phase_summary.ads_out_errors} сбоев на выходе): в MW4 при Instant возврат к Hipfire-сенсе происходит только после полного завершения анимации ADS-out — учитывай задержку выхода из прицела перед снижением базы."
            )
        if not timing_notes:
            timing_notes.append(
                "Timing = Instant: immediate multiplier on ADS-in, hipfire returns after ADS-out completes."
                if is_en
                else "Режим Instant: мгновенный переход на входе ADS-in, возврат к Hipfire после полного завершения ADS-out."
            )
    elif timing == "gradual":
        if phase_summary.ads_in_undershoots > 0:
            timing_notes.append(
                f"ADS-in ({phase_summary.ads_in_undershoots} undershoots): Gradual smooths speed across the ADS animation — raise the slot multiplier or test Instant for snappier switches."
                if is_en
                else f"ADS-in ({phase_summary.ads_in_undershoots} недолёт.): при Gradual скорость сглажена по ходу анимации прицеливания — для более резкого доведения увеличь множитель слота или проверь Instant."
            )
        else:
            timing_notes.append(
                "Timing = Gradual: sensitivity transitions smoothly across the zoom animation (optimal for steady tracking)."
                if is_en
                else "Режим Gradual: плавное изменение чувствительности синхронно с анимацией зума (оптимально для стабильного трекинга)."
            )
    elif timing == "after_zoom":
        timing_notes.append(
            "Timing = After Zoom: ADS multiplier engages only after the zoom animation finishes; hipfire speed remains active during ADS-in."
            if is_en
            else "Режим After Zoom: переключение на множитель ADS происходит только после полного завершения анимации зума; во время входа ADS-in действует базовая Hipfire-сенса."
        )

    # Optic Position (Far / Default / Close) visual shake check in ADS-hold
    optic_pos = getattr(profile, "optic_position", "far")
    jitter_limit_hold = BASE_JITTER_THRESHOLD_DPS * hardware.jitter_tolerance_multiplier()
    ads_hold_shaky = (
        phase_summary.ads_episodes > 0
        and (
            phase_summary.ads_hold_avg_err_deg >= 0.7
            or phase_summary.ads_hold_avg_jitter_dps > jitter_limit_hold * 0.8
            or phase_summary.ads_in_overshoots > 0
        )
    )
    if optic_pos == "close" and ads_hold_shaky:
        timing_notes.append(
            f"ADS-hold + Optic Position = Close (hold err {phase_summary.ads_hold_avg_err_deg:.2f}°, jitter {phase_summary.ads_hold_avg_jitter_dps:.1f}°/s): close optic placement amplifies visual recoil and weapon shake without changing cm/360°. Test shifting Optic Position forward to Far before making a strong ADS multiplier drop."
            if is_en
            else f"ADS-hold + Положение прицела = Close (ошибка удержания {phase_summary.ads_hold_avg_err_deg:.2f}°, джиттер {phase_summary.ads_hold_avg_jitter_dps:.1f}°/с): близкая посадка прицела усиливает визуальную тряску и отдачу без изменения см/360°. Проверь сдвиг прицела вперёд (Far) перед сильным снижением множителя ADS."
        )

    adaptation_note: str | None = None
    if hardware.finger_layout == "1-3-1":
        if phase_summary.ads_in_overshoots > 0:
            adaptation_note = (
                "1-3-1 Layout (Adaptation Mode): mild horizontal overshoots on ADS-in are often caused by ring-finger RMB tension — avoid aggressively lowering base hipfire sens; adjust the ADS slot first and allow 2–3 sessions to adapt."
                if is_en
                else "Раскладка 1-3-1 (режим адаптации): зафиксированы горизонтальные перелёты на входе ADS-in. Часто это связано с непривычным давлением безымянного пальца на ПКМ — не занижай базовую Hipfire-сенсу агрессивно, сначала подстрой слот ADS и дай 2–3 сессии на адаптацию."
            )
        else:
            adaptation_note = (
                "1-3-1 Layout active (Index LMB, Middle Wheel, Ring RMB): no ADS-in entry overshoots detected — control is stable."
                if is_en
                else "Раскладка 1-3-1 активна (указательный ЛКМ, средний колесо, безымянный ПКМ): перелётов на входе ADS-in не выявлено — контроль стабилен."
            )

    # Determine overall confidence & headline
    total_flicks = sum(s.flicks_count for s in slots)
    overall_conf = _confidence_label(total_flicks, lang=lang)

    actionable = [s for s in slots if s.status in ("lower_sens", "raise_sens")]
    if actionable:
        headline = "  |  ".join(f"{s.setting_name}: {s.action_summary}" for s in actionable[:2])
    elif not slots or total_flicks < MIN_FLICKS_FOR_RECOMMENDATION:
        headline = (
            "Insufficient sample size — load 1–2 more combat clips for a confident adjustment."
            if is_en
            else "Мало данных для уверенной корректировки — загрузите ещё 1–2 клипа с перестрелками."
        )
    else:
        headline = (
            "Overshoot/undershoot balance is on target — current MW4 settings are optimal."
            if is_en
            else "Баланс перелётов и недолётов в норме — текущие настройки оптимальны."
        )

    # Primary verdict card
    primary_slot = actionable[0] if actionable else hip_slot
    if primary_slot is not None:
        primary_label = primary_slot.setting_name
        primary_cur_disp = (
            f"{primary_slot.current_display} ({primary_slot.current_cm360:.1f} {cm_unit})"
            if primary_slot.mode == "Hipfire"
            else primary_slot.current_display
        )
        primary_rec_disp = primary_slot.recommended_display
        primary_copy_val = primary_slot.recommended_display.rstrip("%")
        if primary_slot.status in ("lower_sens", "raise_sens"):
            was_lbl = "was" if is_en else "было"
            primary_rec_sub = (
                f"{was_lbl} {primary_slot.current_display} · {primary_slot.delta_pct:+.1f}% | {primary_slot.recommended_cm360:.1f} {cm_unit}"
                if primary_slot.mode == "Hipfire"
                else f"{was_lbl} {primary_slot.current_display} · {primary_slot.delta_pct:+.1f}% | {primary_slot.recommended_cm360:.1f} {cm_unit}"
            )
        else:
            primary_rec_sub = "no change" if is_en else "без изменений"
    else:
        u_suf = "%" if game.sens_unit == "percent" else ""
        cur_h_disp = _fmt_val(round(profile.sensitivity, game.sens_decimals), game.sens_decimals, u_suf)
        primary_label = "Mouse Sensitivity (Hipfire)" if is_en else game.hipfire_setting_name
        primary_cur_disp = f"{cur_h_disp} ({cur_hip_cm:.1f} {cm_unit})"
        primary_rec_disp = cur_h_disp
        primary_copy_val = cur_h_disp.rstrip("%")
        primary_rec_sub = "no change" if is_en else "без изменений"

    # Cross-game auto-conversion table for all games in games.json (rounded to each game's precision)
    cross_table: list[CrossGameSuggestion] = []
    for gid, dst_game in all_games.items():
        dst_fov = all_profiles[gid].fov if (all_profiles and gid in all_profiles) else dst_game.default_fov
        s_360 = convert_sensitivity(game, dst_game, rec_hip_sens, dpi, dpi, method="360_distance")
        s_mdv0 = convert_sensitivity(
            game, dst_game, rec_hip_sens, dpi, dpi, method="mdv",
            src_fov=profile.fov, dst_fov=dst_fov, mdv_percent=0.0,
        )
        s_mdv100 = convert_sensitivity(
            game, dst_game, rec_hip_sens, dpi, dpi, method="mdv",
            src_fov=profile.fov, dst_fov=dst_fov, mdv_percent=100.0,
        )
        d = dst_game.sens_decimals
        cross_table.append(
            CrossGameSuggestion(
                game_id=gid,
                game_name=dst_game.name,
                sens_unit=dst_game.sens_unit,
                sens_decimals=d,
                fov=dst_fov,
                hipfire_360_sens=round(s_360, d),
                mdv_0_sens=round(s_mdv0, d),
                mdv_100_sens=round(s_mdv100, d),
                cm_per_360=round(rec_hip_cm, 2),
            )
        )

    return AdvisorReport(
        game_id=game.id,
        game_name=game.name,
        dpi_used=round(dpi, 1),
        reports_merged=n_reports,
        total_episodes=len(merged.episodes),
        current_hipfire_sens=round(profile.sensitivity, game.sens_decimals),
        recommended_hipfire_sens=round(rec_hip_sens, game.sens_decimals),
        current_hipfire_cm360=round(cur_hip_cm, 2),
        recommended_hipfire_cm360=round(rec_hip_cm, 2),
        primary_label=primary_label,
        primary_current_display=primary_cur_disp,
        primary_recommended_display=primary_rec_disp,
        primary_recommended_sub=primary_rec_sub,
        primary_copy_value=primary_copy_val,
        overall_confidence=overall_conf,
        headline=headline,
        slot_recommendations=slots,
        cross_game_table=cross_table,
        warnings=warnings,
        ads_phase_summary=phase_summary,
        timing_notes=timing_notes,
        adaptation_note=adaptation_note,
        ergonomics_note=ergo.message,
    )
