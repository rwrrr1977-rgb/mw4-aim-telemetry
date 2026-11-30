"""Stage 4 unit & UI smoke tests (`core/advisor.py` and `ui/analysis_tab.py`)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.advisor import (
    build_advisor_report,
    load_analysis_result_json,
    merge_analysis_results,
)
from core.cv.metrics import AnalysisResult, EngagementEpisode, aggregate_buckets
from core.hardware_profile import HardwareProfile, MouseProfile, SurfaceProfile
from core.math_engine import UserGameProfile, ZoomTier, load_game_presets
from core.profile_store import DEFAULT_GAMES_JSON, ProfileStore


def _make_episode(
    ep_id: int,
    classification: str,
    mode: str = "Hipfire",
    zoom_tier: str = "Hipfire",
    overshoot_deg: float = 0.0,
    undershoot_deg: float = 0.0,
    jitter_dps: float = 15.0,
) -> EngagementEpisode:
    return EngagementEpisode(
        episode_id=ep_id,
        start_sec=ep_id * 2.0,
        end_sec=ep_id * 2.0 + 0.5,
        duration_ms=500.0,
        mode=mode,
        zoom_tier=zoom_tier,
        target_track_id=ep_id,
        classification=classification,
        overshoot_deg=overshoot_deg,
        undershoot_deg=undershoot_deg,
        micro_adjustment_ms=110.0 if classification != "tracking" else None,
        tracking_jitter_dps=jitter_dps,
        smoothness_score=max(0.0, 100.0 - jitter_dps),
        recoil_frames_pct=0.0,
        timestamps_sec=[ep_id * 2.0 + i * 0.05 for i in range(6)],
        error_x_deg=[4.0, 2.0, 0.2, -1.2, -0.4, 0.0] if classification == "overshoot" else [4.0, 2.5, 1.8, 1.0, 0.4, 0.0],
        error_y_deg=[0.5, 0.3, 0.1, 0.0, 0.0, 0.0],
        error_radial_deg=[4.0, 2.0, 0.3, 1.2, 0.4, 0.0],
        cam_vel_yaw_dps=[0.0, 40.0, 36.0, 28.0, -16.0, -8.0],
        effective_vfov_deg=88.5,
    )


def _make_result(episodes: list[EngagementEpisode], video_path: str = "") -> AnalysisResult:
    return AnalysisResult(
        video_path=video_path,
        game_id="call_of_duty",
        dpi_used=1600.0,
        sensitivity=2.90,
        fov=120.0,
        backend_used="CUDA",
        total_frames=600,
        processed_frames=600,
        duration_sec=10.0,
        processing_fps=45.0,
        buckets=aggregate_buckets(episodes),
        episodes=episodes,
    )


def _default_cod_setup() -> tuple[dict, UserGameProfile, HardwareProfile]:
    games = load_game_presets(DEFAULT_GAMES_JSON)
    profile = UserGameProfile(
        game_id="call_of_duty",
        dpi=1600,
        sensitivity=2.90,
        fov=120.0,
        zoom_tiers=[
            ZoomTier("Hipfire", 1.0, 1.0),
            ZoomTier("Low Zoom (1x-2x)", 1.5, 0.90),
        ],
    )
    hw_glass = HardwareProfile(
        mouse=MouseProfile(model="WLMOUSE Huan", weight_g=49.0, dpi_x=1600, true_dpi_x=1600.0),
        surface=SurfaceProfile(pad_model="GLSSWRKS Zofia", pad_type="Control Glass", skates_type="PTFE Dots", width_cm=52.5, height_cm=45.0),
    )
    return games, profile, hw_glass


def test_advisor_overshoot_lowers_sens_and_undershoot_raises_sens() -> None:
    games, profile, hw_glass = _default_cod_setup()
    cod = games["call_of_duty"]

    # 1. Overshoot dominance (7 overshoot, 1 undershoot) -> lower sens (higher cm/360)
    eps_over = [_make_episode(i, "overshoot", overshoot_deg=1.8) for i in range(1, 8)] + [
        _make_episode(8, "undershoot", undershoot_deg=0.9)
    ]
    rep_over = build_advisor_report(_make_result(eps_over), cod, profile, hw_glass, games)
    hip = rep_over.slot_recommendations[0]
    assert hip.status == "lower_sens"
    assert -6.0 <= hip.delta_pct <= -3.0  # Glass gentle step 3–6%
    assert rep_over.recommended_hipfire_sens < rep_over.current_hipfire_sens
    assert rep_over.recommended_hipfire_cm360 > rep_over.current_hipfire_cm360
    assert len(rep_over.cross_game_table) == len(games)

    # 2. Undershoot dominance (7 undershoot, 1 overshoot) -> raise sens (lower cm/360)
    eps_under = [_make_episode(i, "undershoot", undershoot_deg=1.7) for i in range(1, 8)] + [
        _make_episode(8, "overshoot", overshoot_deg=0.8)
    ]
    rep_under = build_advisor_report(_make_result(eps_under), cod, profile, hw_glass, games)
    hip_u = rep_under.slot_recommendations[0]
    assert hip_u.status == "raise_sens"
    assert 3.0 <= hip_u.delta_pct <= 6.0
    assert rep_under.recommended_hipfire_sens > rep_under.current_hipfire_sens
    assert rep_under.recommended_hipfire_cm360 < rep_under.current_hipfire_cm360


def test_advisor_glass_jitter_tolerance_does_not_falsely_lower_sens() -> None:
    games, profile, hw_glass = _default_cod_setup()
    cod = games["call_of_duty"]

    # Balanced overshoot/undershoot (3 vs 3) with 38 deg/s micro-jitter:
    # Above cloth baseline (32 deg/s), but within glass+lightweight tolerance (32 * 1.35 = 43.2 deg/s)
    eps = (
        [_make_episode(i, "overshoot", overshoot_deg=0.9, jitter_dps=38.0) for i in range(1, 4)]
        + [_make_episode(i, "undershoot", undershoot_deg=0.9, jitter_dps=38.0) for i in range(4, 7)]
    )
    rep = build_advisor_report(_make_result(eps), cod, profile, hw_glass, games)
    hip = rep.slot_recommendations[0]
    assert hip.status == "optimal"
    assert hip.delta_pct == 0.0
    assert hip.jitter_note is not None and "допуска для стекла" in hip.jitter_note


def test_advisor_low_data_guard_and_multi_report_merge(tmp_path: Path) -> None:
    games, profile, hw_glass = _default_cod_setup()
    cod = games["call_of_duty"]

    # Single clip with only 3 flicks -> "low_data", 0% shift
    r1 = _make_result([_make_episode(i, "overshoot", overshoot_deg=2.0) for i in range(1, 4)])
    rep_small = build_advisor_report(r1, cod, profile, hw_glass, games)
    assert rep_small.slot_recommendations[0].status == "low_data"
    assert rep_small.slot_recommendations[0].delta_pct == 0.0

    # Save 2 reports to JSON, reload, merge -> 6 flicks total -> unlocks recommendation!
    r2 = _make_result([_make_episode(i, "overshoot", overshoot_deg=2.0) for i in range(1, 4)])
    p1 = r1.save_json(tmp_path / "clip1_report.json")
    p2 = r2.save_json(tmp_path / "clip2_report.json")

    loaded = [load_analysis_result_json(p1), load_analysis_result_json(p2)]
    merged = merge_analysis_results(loaded)
    assert len(merged.episodes) == 6

    rep_merged = build_advisor_report(loaded, cod, profile, hw_glass, games)
    assert rep_merged.reports_merged == 2
    assert rep_merged.slot_recommendations[0].status == "lower_sens"
    md = rep_merged.to_markdown()
    assert "# Aim VOD Advisor" in md
    assert "Автопересчёт в другие игры" in md


def test_advisor_pad_width_180_warning() -> None:
    games, profile, _ = _default_cod_setup()
    cod = games["call_of_duty"]
    # Very slow sens (~96 cm/360 -> 48 cm for 180°) on a small 35 cm mousepad
    profile.sensitivity = 0.90
    small_pad_hw = HardwareProfile(
        mouse=MouseProfile(weight_g=60.0, dpi_x=1600, angle_snapping=True),
        surface=SurfaceProfile(pad_model="Mini Pad", pad_type="Balanced Cloth", width_cm=35.0, height_cm=30.0),
    )
    eps = [_make_episode(i, "overshoot", overshoot_deg=1.5) for i in range(1, 7)]
    rep = build_advisor_report(_make_result(eps), cod, profile, small_pad_hw, games)
    assert any("180°" in w for w in rep.warnings)
    assert any("Angle Snapping" in w for w in rep.warnings)


def test_analysis_tab_offscreen_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.analysis_tab import AnalysisTab

    app = QApplication.instance() or QApplication([])
    store = ProfileStore(state_path=tmp_path / "stage4_state.json")
    tab = AnalysisTab(store)

    eps = (
        [_make_episode(i, "overshoot", mode="Hipfire", zoom_tier="Hipfire", overshoot_deg=1.7) for i in range(1, 7)]
        + [_make_episode(i, "undershoot", mode="ADS", zoom_tier="Low Zoom (1x-2x)", undershoot_deg=1.4) for i in range(7, 13)]
    )
    res = _make_result(eps)
    tab.load_analysis_result(res)
    app.processEvents()

    assert tab.ep_table.rowCount() == 12
    assert tab.slots_table.rowCount() == 2
    assert tab.cross_table.rowCount() == len(store.games)
    assert tab.apply_btn.isEnabled()

    # Scrub frame slider on selected episode
    tab.frame_slider.setValue(3)
    app.processEvents()

    # Apply recommendations -> updates ProfileStore Hipfire sensitivity
    orig_sens = store.get_game_profile(store.state.active_game_id).sensitivity
    tab.apply_btn.click()
    app.processEvents()
    new_sens = store.get_game_profile(store.state.active_game_id).sensitivity
    assert new_sens < orig_sens


def test_turn_away_filter_and_manual_exclusion_and_true_dpi(tmp_path: Path) -> None:
    from core.cv.metrics import FrameTelemetry, analyze_episode

    # 1. Turn-away episode: crosshair drifts from -7° to -15° without approaching 0°
    turn_away_frames = [
        FrameTelemetry(
            frame_idx=i,
            timestamp_sec=i / 60.0,
            dt_sec=1.0 / 60.0,
            is_ads=False,
            zoom_tier="Hipfire",
            zoom_factor=1.0,
            effective_vfov_deg=88.5,
            cam_dyaw_deg=0.6,
            cam_dpitch_deg=0.0,
            cam_vel_yaw_dps=36.0,
            cam_vel_pitch_dps=0.0,
            target_track_id=1,
            error_x_deg=-7.0 - i * 0.8,
            error_y_deg=0.2,
            error_radial_deg=7.0 + i * 0.8,
        )
        for i in range(12)
    ]
    ep_away = analyze_episode(1, turn_away_frames)
    assert ep_away.classification == "tracking"
    assert ep_away.overshoot_deg == 0.0
    assert ep_away.undershoot_deg == 0.0

    # 2. Manual exclusion checkbox + True DPI propagation in AnalysisTab
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from ui.analysis_tab import AnalysisTab

    app = QApplication.instance() or QApplication([])
    store = ProfileStore(state_path=tmp_path / "true_dpi_state.json")
    store.state.hardware_profile.mouse.true_dpi_x = 1635.0
    tab = AnalysisTab(store)

    eps = [_make_episode(i, "overshoot", overshoot_deg=1.8) for i in range(1, 6)]
    tab.load_analysis_result(_make_result(eps))
    app.processEvents()

    assert "True DPI: 1635.0" in tab.session_lbl.text()
    assert tab._advisor_report is not None
    assert tab._advisor_report.dpi_used == pytest.approx(1635.0)
    assert tab._advisor_report.slot_recommendations[0].status == "lower_sens"

    # Uncheck 1 episode -> drops from 5 to 4 flicks -> immediately switches to low_data!
    tab.ep_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    app.processEvents()
    assert tab._advisor_report.total_episodes == 4
    assert tab._advisor_report.slot_recommendations[0].status == "low_data"
    assert "Исключено: 1" in tab.session_lbl.text()
