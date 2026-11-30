"""Unit tests for Stage 1: Module A (math_engine) and Module E (hardware_profile).

Compatible with both `python -m unittest discover -s tests -v` and `pytest`.
"""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from core.hardware_profile import (
    HardwareProfile,
    MouseProfile,
    SurfaceProfile,
    load_hardware_presets,
    save_hardware_presets,
)
from core.math_engine import (
    ASPECT_16_9,
    UserGameProfile,
    ZoomTier,
    calculate_cm_per_360,
    calculate_edpi,
    calculate_sensitivity_from_cm360,
    compute_zoom_table,
    convert_sensitivity,
    degrees_per_count,
    degrees_to_pixels,
    focal_length_px,
    game_fov_to_vfov,
    hfov_to_vfov,
    load_game_presets,
    mdv_scale_factor,
    pixels_to_degrees,
    vfov_to_hfov,
    zoom_vfov,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GAMES_JSON = PROJECT_ROOT / "data" / "games.json"
HW_JSON = PROJECT_ROOT / "data" / "hardware_presets.json"


class TestGamePresets(unittest.TestCase):
    def setUp(self) -> None:
        self.games = load_game_presets(GAMES_JSON)

    def test_all_six_core_games_loaded(self) -> None:
        expected = {
            "call_of_duty",
            "battlefield",
            "fortnite",
            "the_finals",
            "cs2",
            "valorant",
        }
        self.assertTrue(expected.issubset(self.games.keys()))
        for game_id in expected:
            preset = self.games[game_id]
            self.assertGreater(preset.yaw, 0.0)
            self.assertIn(preset.fov_type, ("HFOV_16_9", "HFOV_4_3", "VFOV"))
            self.assertGreaterEqual(len(preset.default_zoom_tiers), 2)


class TestSensitivityAndDistanceMath(unittest.TestCase):
    def setUp(self) -> None:
        self.games = load_game_presets(GAMES_JSON)

    def test_known_cm_per_360_benchmarks(self) -> None:
        # CS2: 800 DPI, sens 1.0, yaw 0.022 -> 51.9545 cm/360
        cs2_cm = calculate_cm_per_360(800, 1.0, self.games["cs2"].yaw)
        self.assertAlmostEqual(cs2_cm, 51.9545, places=3)

        # Call of Duty: 1600 DPI, sens 2.90, yaw 0.0066 -> 29.8589 cm/360
        cod_cm = calculate_cm_per_360(1600, 2.90, self.games["call_of_duty"].yaw)
        self.assertAlmostEqual(cod_cm, 29.8589, places=3)

        # Valorant: 800 DPI, sens 0.35, yaw 0.07 -> 46.6531 cm/360
        val_cm = calculate_cm_per_360(800, 0.35, self.games["valorant"].yaw)
        self.assertAlmostEqual(val_cm, 46.6531, places=3)

        # Fortnite: 800 DPI, sens 6.4%, yaw 0.005555 -> 32.1512 cm/360
        fn_cm = calculate_cm_per_360(800, 6.4, self.games["fortnite"].yaw)
        self.assertAlmostEqual(fn_cm, 32.1512, places=2)

        # The Finals: 800 DPI, sens 50, yaw 0.001 -> 22.86 cm/360
        finals_cm = calculate_cm_per_360(800, 50.0, self.games["the_finals"].yaw)
        self.assertAlmostEqual(finals_cm, 22.86, places=2)

        # Battlefield: 800 DPI, sens 10, yaw 1/450 -> 51.435 cm/360
        bf_cm = calculate_cm_per_360(800, 10.0, self.games["battlefield"].yaw)
        self.assertAlmostEqual(bf_cm, 51.435, places=2)

    def test_cm360_inverse_roundtrip(self) -> None:
        yaw = self.games["call_of_duty"].yaw
        for target_cm in (18.5, 29.82, 42.0, 65.0):
            sens = calculate_sensitivity_from_cm360(target_cm, 1600, yaw)
            recomputed = calculate_cm_per_360(1600, sens, yaw)
            self.assertAlmostEqual(recomputed, target_cm, places=6)

    def test_edpi_scalar_and_percent(self) -> None:
        self.assertAlmostEqual(calculate_edpi(1600, 2.90, "scalar"), 4640.0, places=4)
        self.assertAlmostEqual(calculate_edpi(800, 6.4, "percent"), 51.2, places=4)

    def test_invalid_inputs_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            degrees_per_count(0.0, 0.022)
        with self.assertRaises(ValueError):
            calculate_cm_per_360(-800, 1.0, 0.022)
        with self.assertRaises(ValueError):
            calculate_sensitivity_from_cm360(0.0, 800, 0.022)


class TestFovAndProjectionMath(unittest.TestCase):
    def test_cs2_hfov_4_3_to_vfov_and_16_9(self) -> None:
        # CS2 90° HFOV (4:3) -> 73.7398° VFOV -> 106.2602° HFOV (16:9)
        vfov = game_fov_to_vfov(90.0, "HFOV_4_3")
        self.assertAlmostEqual(vfov, 73.7398, places=3)
        hfov_16_9 = vfov_to_hfov(vfov, ASPECT_16_9)
        self.assertAlmostEqual(hfov_16_9, 106.2602, places=3)

    def test_battlefield_vfov_to_16_9(self) -> None:
        vfov = game_fov_to_vfov(74.0, "VFOV")
        self.assertAlmostEqual(vfov, 74.0, places=6)
        hfov = vfov_to_hfov(vfov, ASPECT_16_9)
        self.assertAlmostEqual(hfov, 106.517, places=2)

    def test_hfov_vfov_roundtrip(self) -> None:
        vfov = hfov_to_vfov(120.0, ASPECT_16_9)
        self.assertAlmostEqual(vfov, 88.506, places=2)
        self.assertAlmostEqual(vfov_to_hfov(vfov, ASPECT_16_9), 120.0, places=6)

    def test_focal_length_and_pixels_to_degrees_roundtrip(self) -> None:
        # 1440p at 90° VFOV -> tan(45°) = 1 -> f = 1440 / 2 = 720 px
        f = focal_length_px(1440, 90.0)
        self.assertAlmostEqual(f, 720.0, places=6)

        # At center, delta_px == f -> 45 degrees
        self.assertAlmostEqual(pixels_to_degrees(720.0, 1440, 90.0), 45.0, places=6)

        # Round-trip for arbitrary angles
        for angle in (-25.0, -3.5, 0.0, 7.25, 30.0):
            px = degrees_to_pixels(angle, 1440, 88.5)
            back = pixels_to_degrees(px, 1440, 88.5)
            self.assertAlmostEqual(back, angle, places=6)

    def test_off_center_differential_angle_smaller_than_center(self) -> None:
        # Rectilinear projection stretches edges: same delta_px near edge = smaller angle
        center_deg = pixels_to_degrees(50.0, 1440, 88.5, offset_from_center_px=0.0)
        edge_deg = pixels_to_degrees(50.0, 1440, 88.5, offset_from_center_px=600.0)
        self.assertLess(edge_deg, center_deg)

    def test_zoom_vfov_reduces_fov(self) -> None:
        hip_vfov = game_fov_to_vfov(120.0, "HFOV_16_9")
        z2 = zoom_vfov(hip_vfov, 2.0)
        self.assertLess(z2, hip_vfov)
        # tan(z2/2) should equal tan(hip/2) / 2
        self.assertAlmostEqual(
            math.tan(math.radians(z2) / 2.0),
            math.tan(math.radians(hip_vfov) / 2.0) / 2.0,
            places=6,
        )


class TestMdvAndCrossGameConverter(unittest.TestCase):
    def setUp(self) -> None:
        self.games = load_game_presets(GAMES_JSON)

    def test_360_distance_conversion_preserves_exact_cm360(self) -> None:
        cod = self.games["call_of_duty"]
        cs2 = self.games["cs2"]
        val = self.games["valorant"]

        src_cm = calculate_cm_per_360(1600, 2.90, cod.yaw)

        cs2_sens = convert_sensitivity(cod, cs2, src_sens=2.90, src_dpi=1600, dst_dpi=800, method="360_distance")
        self.assertAlmostEqual(calculate_cm_per_360(800, cs2_sens, cs2.yaw), src_cm, places=6)

        val_sens = convert_sensitivity(cod, val, src_sens=2.90, src_dpi=1600, dst_dpi=1600, method="360_distance")
        self.assertAlmostEqual(calculate_cm_per_360(1600, val_sens, val.yaw), src_cm, places=6)

    def test_mdv_identity_and_continuity(self) -> None:
        self.assertAlmostEqual(mdv_scale_factor(75.0, 75.0, 0.0), 1.0, places=6)
        self.assertAlmostEqual(mdv_scale_factor(75.0, 75.0, 100.0), 1.0, places=6)
        self.assertAlmostEqual(mdv_scale_factor(75.0, 75.0, 133.33), 1.0, places=6)

        # Continuity as mdv_percent approaches 0
        s_zero = mdv_scale_factor(88.5, 45.0, 0.0)
        s_tiny = mdv_scale_factor(88.5, 45.0, 0.001)
        self.assertAlmostEqual(s_zero, s_tiny, places=6)

        # Tighter target FOV must yield scale < 1.0
        self.assertLess(mdv_scale_factor(88.5, 45.0, 0.0), 1.0)
        self.assertLess(mdv_scale_factor(88.5, 45.0, 100.0), 1.0)

    def test_mdv_cross_game_conversion(self) -> None:
        cod = self.games["call_of_duty"]
        val = self.games["valorant"]
        sens_360 = convert_sensitivity(cod, val, 2.90, 1600, method="360_distance")
        sens_mdv0 = convert_sensitivity(
            cod, val, 2.90, 1600, method="mdv", src_fov=120.0, dst_fov=103.0, mdv_percent=0.0
        )
        # Valorant has narrower FOV (103° vs 120°), so MDV 0% sens must be lower than 360° match
        self.assertLess(sens_mdv0, sens_360)

    def test_compute_zoom_table_cod_mdv_relative(self) -> None:
        cod = self.games["call_of_duty"]
        profile = UserGameProfile(
            game_id="call_of_duty",
            dpi=1600,
            sensitivity=2.90,
            fov=120.0,
            polling_hz=4000,
            mdv_coeff=1.33,
            zoom_tiers=[
                ZoomTier("Hipfire", 1.0, 1.0),
                ZoomTier("Low Zoom (1x-2x)", 1.5, 0.90),
                ZoomTier("High Zoom (4x-6x)", 4.0, 1.18),
            ],
        )
        rows = compute_zoom_table(cod, profile)
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(rows[0].cm_per_360, 29.86, places=2)
        # Higher zoom -> narrower VFOV and slower physical turn (larger cm/360)
        self.assertLess(rows[1].effective_vfov_deg, rows[0].effective_vfov_deg)
        self.assertLess(rows[2].effective_vfov_deg, rows[1].effective_vfov_deg)
        self.assertGreater(rows[1].cm_per_360, rows[0].cm_per_360)
        self.assertGreater(rows[2].cm_per_360, rows[1].cm_per_360)


class TestHardwareProfile(unittest.TestCase):
    def test_load_hardware_presets(self) -> None:
        presets = load_hardware_presets(HW_JSON)
        self.assertGreaterEqual(len(presets), 1)
        ids = {p.id for p in presets}
        self.assertIn("wlmouse_huan_zofia", ids)

    def test_true_dpi_and_deviation(self) -> None:
        # 6400 counts over 10.16 cm (4 inches) -> exactly 1600 True DPI
        self.assertAlmostEqual(HardwareProfile.calculate_true_dpi(6400, 10.16), 1600.0, places=2)

        # 1648 True DPI vs 1600 nominal -> +3.0% deviation
        mouse = MouseProfile(dpi_x=1600, true_dpi_x=1648.0)
        self.assertEqual(mouse.effective_dpi_x, 1648.0)
        self.assertAlmostEqual(mouse.dpi_deviation_pct_x(), 3.0, places=2)

    def test_surface_control_index_ordering(self) -> None:
        fast_glass = HardwareProfile(
            mouse=MouseProfile(weight_g=42.0),
            surface=SurfaceProfile(pad_type="Speed Glass", skates_type="PTFE Dots"),
        )
        control_glass = HardwareProfile(
            mouse=MouseProfile(weight_g=49.0),
            surface=SurfaceProfile(pad_type="Control Glass", skates_type="PTFE Dots"),
        )
        mud_cloth = HardwareProfile(
            mouse=MouseProfile(weight_g=75.0),
            surface=SurfaceProfile(pad_type="Control / Mud Cloth", skates_type="Full-size PTFE"),
        )
        self.assertLess(fast_glass.surface_control_index(), control_glass.surface_control_index())
        self.assertLess(control_glass.surface_control_index(), mud_cloth.surface_control_index())

    def test_jitter_tolerance_for_lightweight_glass(self) -> None:
        glass_light = HardwareProfile(
            mouse=MouseProfile(weight_g=49.0),
            surface=SurfaceProfile(pad_type="Control Glass"),
        )
        cloth_normal = HardwareProfile(
            mouse=MouseProfile(weight_g=63.0),
            surface=SurfaceProfile(pad_type="Balanced Cloth"),
        )
        self.assertGreater(
            glass_light.jitter_tolerance_multiplier(),
            cloth_normal.jitter_tolerance_multiplier(),
        )

    def test_pad_width_180_check(self) -> None:
        hw = HardwareProfile(
            surface=SurfaceProfile(pad_model="GLSSWRKS Zofia", width_cm=52.5, height_cm=45.0)
        )
        # 29.8 cm/360 -> 14.9 cm for 180° (easily fits in 48.5 cm usable width)
        ok = hw.check_pad_width_for_180(29.8)
        self.assertTrue(ok.fits_180)
        self.assertGreater(ok.margin_cm, 30.0)

        # 110 cm/360 -> 55 cm for 180° (exceeds 48.5 cm usable width)
        too_slow = hw.check_pad_width_for_180(110.0)
        self.assertFalse(too_slow.fits_180)
        self.assertLess(too_slow.margin_cm, 0.0)

    def test_collect_warnings(self) -> None:
        hw = HardwareProfile(
            mouse=MouseProfile(
                polling_hz=1000,
                motion_sync=True,
                angle_snapping=True,
                ripple_control=True,
                external_accel="Linear",
            ),
            surface=SurfaceProfile(pad_type="Speed Glass", skates_type="Glass Skates"),
        )
        warnings = hw.collect_warnings()
        self.assertEqual(len(warnings), 5)

    def test_save_and_reload_roundtrip(self) -> None:
        original = HardwareProfile()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "hw.json"
            save_hardware_presets(target, [original])
            reloaded = load_hardware_presets(target)
            self.assertEqual(len(reloaded), 1)
            self.assertEqual(reloaded[0].id, original.id)
            self.assertEqual(reloaded[0].mouse.model, original.mouse.model)
            self.assertEqual(reloaded[0].surface.pad_model, original.surface.pad_model)


if __name__ == "__main__":
    unittest.main()
