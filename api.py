"""pywebview Python <-> JS API bridge (`api.py`) for ATHENA // AIM LAB.

Connects the local HTML5/CSS3/JS frontend directly to 100% of `core/`:
- `core/math_engine.py`, `core/hardware_profile.py`, `core/profile_store.py`
- `core/dpi_capture.py` (Win32 Raw Input HWND_MESSAGE + ClipCursor)
- `core/video_loader.py` (metadata, JPEG base64 previews, episode frame rendering, text config parser)
- `core/vod_analyzer.py` (background CUDA/CPU CV pipeline with live JS progress callbacks)
- `core/advisor.py` (hardware-aware recommendations, multi-report session merge, Markdown/JSON export)
- `core/updater.py` (GitHub/local .zip patch, 1-slot rollback, Zero-Bloat cleanup)
"""

from __future__ import annotations

import base64
import ctypes
import json
import sys
import threading
import traceback
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Any

from core import paths
from core.hardware_profile import PAD_CONTROL_BASE, SKATES_CONTROL_MOD
from core.match_log import MatchLogStore
from core.math_engine import (
    ASPECT_16_9,
    ZoomTier,
    calculate_cm_per_360,
    calculate_edpi,
    compute_zoom_table,
    convert_sensitivity,
    evaluate_ergonomics_corridor,
    game_fov_to_vfov,
    vfov_to_hfov,
)
from core.profile_store import ProfileStore
from core.updater import (
    apply_zip_patch,
    check_github_update,
    cleanup_maintenance,
    download_patch_zip,
    get_maintenance_stats,
    load_version_info,
    restart_application,
    rollback_previous_version,
    save_github_repo,
)

_ORT_PRELOADED = False


def _ensure_ort_dlls() -> None:
    global _ORT_PRELOADED
    if _ORT_PRELOADED:
        return
    _ORT_PRELOADED = True
    try:
        import onnxruntime as _ort

        if hasattr(_ort, "preload_dlls"):
            _ort.preload_dlls()
    except Exception:
        pass


def _preview_to_data_url(preview: Any | None, quality: int = 84) -> str | None:
    if preview is None:
        return None
    import cv2
    import numpy as np

    rgb = np.frombuffer(preview.rgb_bytes, dtype=np.uint8).reshape((preview.height, preview.width, 3))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, enc = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        return None
    b64 = base64.b64encode(enc.tobytes()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


class AthenaApi:
    """Exposed to JavaScript as `window.pywebview.api`."""

    def __init__(self, store: ProfileStore | None = None) -> None:
        self._store = store or ProfileStore()
        self._match_log = MatchLogStore()
        self._window: Any = None
        self._maximized = False
        self._dpi_ctrl: Any = None

        self._current_vod: Any = None
        self._active_match_scan_id: str | None = None
        self._analysis_cancel: threading.Event | None = None
        self._analysis_thread: threading.Thread | None = None

        self._raw_results: list[Any] = []
        self._merged_result: Any = None
        self._advisor_report: Any = None
        self._excluded_ids: set[int] = set()

        self._backend_label = "AUTO"
        self._backend_checked = False

    def _get_dpi_ctrl(self) -> Any:
        if self._dpi_ctrl is None:
            from core.dpi_capture import DpiCalibrationController

            self._dpi_ctrl = DpiCalibrationController()
        return self._dpi_ctrl

    def detect_compute_backend(self) -> dict[str, Any]:
        """Lazily detect CUDA/CPU ONNX Runtime backend (never blocks startup)."""
        if not self._backend_checked:
            _ensure_ort_dlls()
            try:
                from core.cv.model_manager import get_preferred_ort_providers

                providers = get_preferred_ort_providers()
                self._backend_label = "CUDA" if "CUDAExecutionProvider" in providers else "CPU"
            except Exception:
                self._backend_label = "CPU"
            self._backend_checked = True
        return {"backend": self._backend_label}

    def attach_window(self, window: Any) -> None:
        self._window = window

    def _emit_js(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._window is None:
            return
        try:
            js_payload = json.dumps(payload, ensure_ascii=False)
            self._window.evaluate_js(f"window.__athenaDispatch && window.__athenaDispatch({json.dumps(event_name)}, {js_payload});")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Window Controls (frameless custom titlebar)
    # ------------------------------------------------------------------

    def minimize_window(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def toggle_maximize(self) -> bool:
        if self._window is None:
            return False
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True
        return self._maximized

    def set_window_title(self, title: str) -> None:
        if self._window is not None:
            try:
                self._window.set_title(str(title))
            except Exception:
                pass

    def close_window(self) -> None:
        if self._dpi_ctrl is not None:
            self._dpi_ctrl.stop(10.0, "X", 1600)
        if self._analysis_cancel is not None:
            self._analysis_cancel.set()
        self._store.save()
        if self._window is not None:
            self._window.destroy()

    def start_resize(self, direction: str) -> bool:
        """Trigger native Win32 edge/corner resize on a frameless pywebview window."""
        if sys.platform != "win32":
            return False
        ht_map = {
            "w": 10,   # HTLEFT
            "e": 11,   # HTRIGHT
            "n": 12,   # HTTOP
            "nw": 13,  # HTTOPLEFT
            "ne": 14,  # HTTOPRIGHT
            "s": 15,   # HTBOTTOM
            "sw": 16,  # HTBOTTOMLEFT
            "se": 17,  # HTBOTTOMRIGHT
        }
        ht_code = ht_map.get(str(direction).lower())
        if ht_code is None:
            return False

        hwnd = 0
        try:
            if self._window is not None and getattr(self._window, "native", None) is not None:
                hwnd = int(self._window.native.Handle.ToInt64())
        except Exception:
            hwnd = 0
        if not hwnd:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        if not hwnd:
            return False

        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, 0x00A1, ht_code, 0)  # WM_NCLBUTTONDOWN
        return True

    # ------------------------------------------------------------------
    # Initial State & Game Profile
    # ------------------------------------------------------------------

    def _build_game_state(self) -> dict[str, Any]:
        gid = self._store.state.active_game_id
        preset = self._store.games[gid]
        profile = self._store.get_game_profile(gid)
        hw = self._store.state.hardware_profile
        eff_dpi = self._store.effective_dpi_for_profile(profile)

        cm360 = calculate_cm_per_360(eff_dpi, profile.sensitivity, preset.yaw)
        edpi = calculate_edpi(eff_dpi, profile.sensitivity, preset.sens_unit)
        vfov = game_fov_to_vfov(profile.fov, preset.fov_type)
        hfov_16_9 = vfov_to_hfov(vfov, ASPECT_16_9)
        pad_check = hw.check_pad_width_for_180(cm360)
        lang = self._store.state.language
        ergonomics = evaluate_ergonomics_corridor(cm360, hw.grip_type, hw.space_cm, lang=lang)

        calc_prof = deepcopy(profile)
        calc_prof.dpi = eff_dpi
        zoom_rows = [
            asdict(z)
            for z in compute_zoom_table(preset, calc_prof, display_aspect=ASPECT_16_9, eff_dpi=eff_dpi)
        ]

        return {
            "active_game_id": gid,
            "use_true_dpi": self._store.state.use_true_dpi,
            "effective_dpi": round(eff_dpi, 1),
            "is_true_dpi": bool(hw.mouse.true_dpi_x and hw.mouse.true_dpi_x > 0),
            "preset": asdict(preset),
            "profile": profile.to_dict(),
            "metrics": {
                "cm_per_360": round(cm360, 2),
                "cm_per_180": round(cm360 / 2.0, 2),
                "edpi": round(edpi, 1),
                "vfov": round(vfov, 2),
                "hfov_16_9": round(hfov_16_9, 2),
                "pad_check": asdict(pad_check),
                "ergonomics": asdict(ergonomics),
            },
            "zoom_table": zoom_rows,
            "preset_history": self._store.state.preset_history,
        }

    def _build_hardware_state(self) -> dict[str, Any]:
        hw = self._store.state.hardware_profile
        step_min, step_max = hw.recommended_overshoot_step_pct()
        return {
            "profile": hw.to_dict(),
            "presets": [{"id": p.id, "name": p.name} for p in self._store.hw_presets],
            "pad_types": list(PAD_CONTROL_BASE.keys()),
            "skates_types": list(SKATES_CONTROL_MOD.keys()),
            "derived": {
                "effective_dpi_x": round(hw.mouse.effective_dpi_x, 1),
                "effective_dpi_y": round(hw.mouse.effective_dpi_y, 1),
                "dpi_deviation_x": hw.mouse.dpi_deviation_pct_x(),
                "dpi_deviation_y": hw.mouse.dpi_deviation_pct_y(),
                "surface_control_index": hw.surface_control_index(),
                "jitter_tolerance_multiplier": hw.jitter_tolerance_multiplier(),
                "step_min_pct": step_min,
                "step_max_pct": step_max,
                "warnings": hw.collect_warnings(lang=self._store.state.language),
            },
        }

    def get_initial_state(self) -> dict[str, Any]:
        ver = load_version_info()
        games_list = [
            {
                "id": g.id,
                "name": g.name,
                "engine": g.engine,
                "yaw": g.yaw,
                "fov_type": g.fov_type,
                "fov_min": g.fov_min,
                "fov_max": g.fov_max,
                "fov_locked": g.fov_locked,
                "sens_unit": g.sens_unit,
                "default_fov": g.default_fov,
            }
            for g in self._store.games.values()
        ]
        return {
            "version": asdict(ver),
            "language": self._store.state.language,
            "backend": self._backend_label,
            "app_dir": str(paths.APP_DIR),
            "games": games_list,
            "game_state": self._build_game_state(),
            "hardware_state": self._build_hardware_state(),
            "match_log": self._match_log.list_dicts(),
        }

    def set_language(self, lang: str) -> dict[str, Any]:
        if lang in ("en", "ru"):
            self._store.state.language = lang
            self._store.save()
        advisor = self._build_advisor_payload() if self._merged_result is not None else None
        return {
            "ok": True,
            "language": self._store.state.language,
            "game_state": self._build_game_state(),
            "hardware_state": self._build_hardware_state(),
            "advisor": advisor,
        }

    def select_game(self, game_id: str) -> dict[str, Any]:
        if game_id in self._store.games:
            self._store.state.active_game_id = game_id
            self._store.save()
        return self._build_game_state()

    def update_game_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        gid = self._store.state.active_game_id
        prof = self._store.get_game_profile(gid)
        if "use_true_dpi" in payload:
            self._store.state.use_true_dpi = bool(payload["use_true_dpi"])
        if not self._store.state.use_true_dpi and "dpi" in payload:
            prof.dpi = max(50.0, float(payload["dpi"]))
        if "sensitivity" in payload:
            prof.sensitivity = max(0.0001, float(payload["sensitivity"]))
        if "fov" in payload:
            preset = self._store.games[gid]
            prof.fov = max(preset.fov_min, min(preset.fov_max, float(payload["fov"])))
        if "mdv_coeff" in payload:
            prof.mdv_coeff = max(0.0, float(payload["mdv_coeff"]))
        if "ads_fov_mode" in payload and payload["ads_fov_mode"] in ("affected", "independent"):
            prof.ads_fov_mode = payload["ads_fov_mode"]
        if "ads_sens_type" in payload and payload["ads_sens_type"] in ("relative", "legacy"):
            prof.ads_sens_type = payload["ads_sens_type"]
        if "ads_transition_timing" in payload and payload["ads_transition_timing"] in ("instant", "gradual", "after_zoom"):
            prof.ads_transition_timing = payload["ads_transition_timing"]
        if "optic_position" in payload and payload["optic_position"] in ("far", "default", "close"):
            prof.optic_position = payload["optic_position"]
        if "polling_hz" in payload:
            prof.polling_hz = max(125, int(payload["polling_hz"]))
        self._store.save()
        return self._build_game_state()

    def apply_mdc_multipliers(self) -> dict[str, Any]:
        """Apply MW4 coherent MDC-matched multipliers (rounded to 0.01) to all ADS zoom slots."""
        gid = self._store.state.active_game_id
        preset = self._store.games[gid]
        prof = self._store.get_game_profile(gid)
        eff_dpi = self._store.effective_dpi_for_profile(prof)
        rows = compute_zoom_table(preset, prof, display_aspect=ASPECT_16_9, eff_dpi=eff_dpi)
        prof.zoom_tiers = [
            ZoomTier(
                label=r.label,
                zoom_factor=r.zoom_factor,
                multiplier=1.0 if r.zoom_factor <= 1.0 else r.mdc_recommended_multiplier,
            )
            for r in rows
        ]
        self._store.save()
        return self._build_game_state()

    def save_preset_snapshot(self, name: str, note: str = "") -> dict[str, Any]:
        snap = self._store.save_snapshot(str(name), str(note))
        return {"ok": True, "snapshot": snap, "game_state": self._build_game_state()}

    def restore_preset_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        ok = self._store.restore_snapshot(str(snapshot_id))
        return {
            "ok": ok,
            "game_state": self._build_game_state(),
            "hardware_state": self._build_hardware_state(),
        }

    def delete_preset_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        ok = self._store.delete_snapshot(str(snapshot_id))
        return {"ok": ok, "game_state": self._build_game_state()}

    def update_zoom_tiers(self, tiers_data: list[dict[str, Any]]) -> dict[str, Any]:
        gid = self._store.state.active_game_id
        prof = self._store.get_game_profile(gid)
        cleaned: list[ZoomTier] = []
        for t in tiers_data:
            lbl = str(t.get("label", "Zoom")).strip() or "Zoom"
            zf = max(0.5, float(t.get("zoom_factor", 1.0)))
            mult = max(0.05, float(t.get("multiplier", 1.0)))
            cleaned.append(ZoomTier(label=lbl, zoom_factor=zf, multiplier=mult))
        if cleaned:
            prof.zoom_tiers = cleaned
            self._store.save()
        return self._build_game_state()

    def reset_zoom_tiers(self) -> dict[str, Any]:
        gid = self._store.state.active_game_id
        preset = self._store.games[gid]
        prof = self._store.get_game_profile(gid)
        prof.zoom_tiers = [ZoomTier(t.label, t.zoom_factor, t.multiplier) for t in preset.default_zoom_tiers]
        self._store.save()
        return self._build_game_state()

    def import_text_config(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False, "message": "Окно не инициализировано"}
        import webview

        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("Config Files (*.cfg;*.ini;*.txt;*.cod22;*.cod23;*.cod24;*.prof)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        path = files[0]
        gid = self._store.state.active_game_id
        from core.video_loader import parse_text_config

        parsed = parse_text_config(path, gid)
        if not parsed:
            return {"ok": False, "message": "Ключи sensitivity / FOV в выбранном файле не найдены."}
        prof = self._store.get_game_profile(gid)
        if "sensitivity" in parsed:
            prof.sensitivity = parsed["sensitivity"]
        if "fov" in parsed:
            prof.fov = parsed["fov"]
        if "mdv_coeff" in parsed:
            prof.mdv_coeff = parsed["mdv_coeff"]
        prof.config_path = path
        self._store.save()
        return {"ok": True, "game_state": self._build_game_state(), "message": f"Импортировано из {Path(path).name}"}

    def choose_custom_onnx(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False}
        import webview

        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(paths.MODELS_DIR),
            allow_multiple=False,
            file_types=("ONNX Models (*.onnx)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        prof = self._store.get_game_profile(self._store.state.active_game_id)
        prof.custom_onnx_path = files[0]
        self._store.save()
        return {"ok": True, "game_state": self._build_game_state()}

    def clear_custom_onnx(self) -> dict[str, Any]:
        prof = self._store.get_game_profile(self._store.state.active_game_id)
        prof.custom_onnx_path = None
        self._store.save()
        return {"ok": True, "game_state": self._build_game_state()}

    # ------------------------------------------------------------------
    # Cross-Game Converter
    # ------------------------------------------------------------------

    def convert_sensitivity_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        src_game = self._store.games[str(payload["src_game_id"])]
        dst_game = self._store.games[str(payload["dst_game_id"])]
        src_dpi = max(50.0, float(payload["src_dpi"]))
        dst_dpi = max(50.0, float(payload["dst_dpi"]))
        src_sens = max(0.0001, float(payload["src_sens"]))
        src_fov = float(payload.get("src_fov", src_game.default_fov))
        dst_fov = float(payload.get("dst_fov", dst_game.default_fov))
        mode = str(payload.get("mode", "360_distance"))
        mdv_custom = float(payload.get("mdv_percent", 133.33))

        if mode == "360_distance":
            converted = convert_sensitivity(src_game, dst_game, src_sens, src_dpi, dst_dpi, method="360_distance")
        else:
            pct = 0.0 if mode == "mdv_0" else (100.0 if mode == "mdv_100" else mdv_custom)
            converted = convert_sensitivity(
                src_game, dst_game, src_sens, src_dpi, dst_dpi,
                method="mdv", src_fov=src_fov, dst_fov=dst_fov, mdv_percent=pct,
            )

        src_cm = calculate_cm_per_360(src_dpi, src_sens, src_game.yaw)
        dst_cm = calculate_cm_per_360(dst_dpi, converted, dst_game.yaw)
        s_vfov = game_fov_to_vfov(src_fov, src_game.fov_type)
        d_vfov = game_fov_to_vfov(dst_fov, dst_game.fov_type)

        all_rows = []
        for g in self._store.games.values():
            gp = self._store.get_game_profile(g.id)
            s360 = convert_sensitivity(src_game, g, src_sens, src_dpi, dst_dpi, method="360_distance")
            sm0 = convert_sensitivity(
                src_game, g, src_sens, src_dpi, dst_dpi, method="mdv",
                src_fov=src_fov, dst_fov=gp.fov, mdv_percent=0.0,
            )
            sm100 = convert_sensitivity(
                src_game, g, src_sens, src_dpi, dst_dpi, method="mdv",
                src_fov=src_fov, dst_fov=gp.fov, mdv_percent=100.0,
            )
            all_rows.append({
                "game_id": g.id,
                "game_name": g.name,
                "fov": gp.fov,
                "fov_type": g.fov_type,
                "sens_unit": g.sens_unit,
                "s_360": round(s360, 4),
                "s_mdv0": round(sm0, 4),
                "s_mdv100": round(sm100, 4),
            })

        return {
            "converted_sens": round(converted, 4),
            "dst_sens_unit": dst_game.sens_unit,
            "src_cm360": round(src_cm, 2),
            "dst_cm360": round(dst_cm, 2),
            "src_vfov": round(s_vfov, 1),
            "dst_vfov": round(d_vfov, 1),
            "all_games": all_rows,
        }

    # ------------------------------------------------------------------
    # Hardware Profile & True DPI Calibrator (Win32 Raw Input + ClipCursor)
    # ------------------------------------------------------------------

    def load_hardware_preset(self, preset_id: str) -> dict[str, Any]:
        preset = next((p for p in self._store.hw_presets if p.id == preset_id), None)
        if preset is not None:
            self._store.state.hardware_profile = deepcopy(preset)
            self._store.save()
        return {
            "hardware_state": self._build_hardware_state(),
            "game_state": self._build_game_state(),
        }

    def update_hardware_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        hw = self._store.state.hardware_profile
        m = payload.get("mouse", {})
        s = payload.get("surface", {})
        if m:
            hw.mouse.model = str(m.get("model", hw.mouse.model)).strip() or "Custom Mouse"
            hw.mouse.weight_g = max(20.0, float(m.get("weight_g", hw.mouse.weight_g)))
            hw.mouse.dpi_x = max(100, int(m.get("dpi_x", hw.mouse.dpi_x)))
            hw.mouse.dpi_y = max(100, int(m.get("dpi_y", hw.mouse.dpi_y)))
            tdx = m.get("true_dpi_x")
            tdy = m.get("true_dpi_y")
            hw.mouse.true_dpi_x = float(tdx) if tdx and float(tdx) > 0 else None
            hw.mouse.true_dpi_y = float(tdy) if tdy and float(tdy) > 0 else None
            hw.mouse.polling_hz = int(m.get("polling_hz", hw.mouse.polling_hz))
            hw.mouse.lod_mm = float(m.get("lod_mm", hw.mouse.lod_mm))
            hw.mouse.external_accel = m.get("external_accel", hw.mouse.external_accel)
            hw.mouse.motion_sync = bool(m.get("motion_sync", hw.mouse.motion_sync))
            hw.mouse.angle_snapping = bool(m.get("angle_snapping", hw.mouse.angle_snapping))
            hw.mouse.ripple_control = bool(m.get("ripple_control", hw.mouse.ripple_control))
        if s:
            hw.surface.pad_model = str(s.get("pad_model", hw.surface.pad_model)).strip() or "Custom Pad"
            hw.surface.pad_type = s.get("pad_type", hw.surface.pad_type)
            hw.surface.skates_type = s.get("skates_type", hw.surface.skates_type)
            hw.surface.width_cm = max(15.0, float(s.get("width_cm", hw.surface.width_cm)))
            hw.surface.height_cm = max(15.0, float(s.get("height_cm", hw.surface.height_cm)))
        if "mouse_weight_class" in payload and payload["mouse_weight_class"] in ("ultralight", "medium", "heavy"):
            hw.mouse_weight_class = payload["mouse_weight_class"]
            hw.mouse.weight_g = {"ultralight": 48.0, "medium": 65.0, "heavy": 85.0}[hw.mouse_weight_class]
        if "pad_surface_type" in payload and payload["pad_surface_type"] in ("speed_glass", "hybrid", "control"):
            hw.pad_surface_type = payload["pad_surface_type"]
            hw.surface.pad_type = {
                "speed_glass": "Control Glass",
                "hybrid": "Speed Cloth / Hybrid",
                "control": "Control / Mud Cloth",
            }[hw.pad_surface_type]
        if "grip_type" in payload and payload["grip_type"] in ("palm", "claw", "fingertip", "hybrid"):
            hw.grip_type = payload["grip_type"]
        if "finger_layout" in payload and payload["finger_layout"] in ("1-2-2", "1-3-1"):
            hw.finger_layout = payload["finger_layout"]
        if "space_cm" in payload:
            hw.space_cm = max(15.0, min(150.0, float(payload["space_cm"])))
            hw.surface.width_cm = hw.space_cm

        self._store.save()
        return {
            "hardware_state": self._build_hardware_state(),
            "game_state": self._build_game_state(),
        }

    def start_dpi_calibration(self) -> dict[str, Any]:
        return asdict(self._get_dpi_ctrl().start())

    def poll_dpi_calibration(self, distance_cm: float, axis: str) -> dict[str, Any]:
        hw = self._store.state.hardware_profile
        nom = hw.mouse.dpi_y if axis == "Y" else hw.mouse.dpi_x
        return asdict(self._get_dpi_ctrl().poll(float(distance_cm), str(axis), nom))

    def stop_dpi_calibration(self, distance_cm: float, axis: str) -> dict[str, Any]:
        hw = self._store.state.hardware_profile
        nom = hw.mouse.dpi_y if axis == "Y" else hw.mouse.dpi_x
        return asdict(self._get_dpi_ctrl().stop(float(distance_cm), str(axis), nom))

    def reset_dpi_calibration(self) -> dict[str, Any]:
        return asdict(self._get_dpi_ctrl().reset())

    def apply_true_dpi(self, axis: str, true_dpi: float) -> dict[str, Any]:
        hw = self._store.state.hardware_profile
        val = round(float(true_dpi), 1)
        if axis == "X":
            hw.mouse.true_dpi_x = val
        elif axis == "Y":
            hw.mouse.true_dpi_y = val
        else:
            hw.mouse.true_dpi_x = val
            hw.mouse.true_dpi_y = val
        self._store.save()
        return {
            "hardware_state": self._build_hardware_state(),
            "game_state": self._build_game_state(),
        }

    # ------------------------------------------------------------------
    # VOD Loader & Offline CUDA/CPU CV Analysis
    # ------------------------------------------------------------------

    def choose_vod_file(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False}
        import webview

        start_dir = ""
        if self._store.state.last_vod_path:
            p = Path(self._store.state.last_vod_path).parent
            if p.is_dir():
                start_dir = str(p)
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=start_dir,
            allow_multiple=False,
            file_types=("Video Files (*.mp4;*.mkv;*.mov;*.avi;*.webm)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        return self.probe_vod_file(files[0])

    def probe_vod_file(self, video_path: str) -> dict[str, Any]:
        try:
            from core.video_loader import extract_preview_frame, probe_video

            meta = probe_video(video_path)
            preview = extract_preview_frame(video_path, target_width=760)
            self._current_vod = meta
            self._store.state.last_vod_path = meta.path
            self._store.save()
            d = asdict(meta)
            d["resolution_str"] = meta.resolution_str
            d["duration_str"] = meta.duration_str
            return {
                "ok": True,
                "metadata": d,
                "preview_url": _preview_to_data_url(preview),
                "preview_ts": preview.timestamp_sec if preview else 0.0,
            }
        except Exception as exc:
            traceback.print_exc()
            return {"ok": False, "message": str(exc)}

    def start_vod_analysis(self) -> dict[str, Any]:
        if self._current_vod is None:
            return {"ok": False, "message": "Сначала выберите видеофайл."}
        if self._analysis_thread is not None and self._analysis_thread.is_alive():
            return {"ok": False, "message": "Анализ уже выполняется."}

        gid = self._store.state.active_game_id
        game = self._store.games[gid]
        profile = self._store.get_game_profile(gid)
        hw = self._store.state.hardware_profile
        eff_dpi = (
            hw.mouse.effective_dpi_x
            if (hw.mouse.true_dpi_x and hw.mouse.true_dpi_x > 0)
            else self._store.effective_dpi_for_profile(profile)
        )

        video_path = self._current_vod.path
        report_path = paths.REPORTS_DIR / f"{Path(video_path).stem}_report.json"
        cancel_ev = threading.Event()
        self._analysis_cancel = cancel_ev

        def _worker() -> None:
            try:
                _ensure_ort_dlls()
                from core.vod_analyzer import VodAnalyzer

                analyzer = VodAnalyzer(game=game, profile=profile, effective_dpi=eff_dpi)

                def _on_prog(prog: Any) -> None:
                    self._backend_label = prog.backend
                    self._emit_js("cv_progress", asdict(prog))

                res = analyzer.analyze(
                    video_path=video_path,
                    progress_cb=_on_prog,
                    cancel_event=cancel_ev,
                    save_report_path=report_path,
                )
                self._backend_label = res.backend_used
                self._backend_checked = True
                self._raw_results = [res]
                self._merged_result = res
                self._excluded_ids.clear()
                adv_payload = self._build_advisor_payload()
                if self._active_match_scan_id and adv_payload:
                    rep_d = adv_payload.get("report") or {}
                    summary = f"{len(res.episodes)} ep · {rep_d.get('primary_recommended_display', '')}"
                    self._match_log.update_scan_summary(self._active_match_scan_id, summary)
                    self._active_match_scan_id = None
                self._emit_js(
                    "cv_finished",
                    {
                        "report_path": str(report_path),
                        "processed_frames": res.processed_frames,
                        "processing_fps": res.processing_fps,
                        "episodes_count": len(res.episodes),
                        "backend": res.backend_used,
                        "notes": res.notes,
                        "advisor": adv_payload,
                        "match_log": self._match_log.list_dicts(),
                    },
                )
            except Exception as exc:
                self._active_match_scan_id = None
                traceback.print_exc()
                self._emit_js("cv_error", {"message": f"{type(exc).__name__}: {exc}"})

        self._analysis_thread = threading.Thread(target=_worker, daemon=True, name="AthenaVodAnalyzer")
        self._analysis_thread.start()
        return {"ok": True}

    def cancel_vod_analysis(self) -> dict[str, Any]:
        if self._analysis_cancel is not None:
            self._analysis_cancel.set()
        return {"ok": True}

    # ------------------------------------------------------------------
    # Advisor, Episode Inspector & Frame Overlay
    # ------------------------------------------------------------------

    def _build_advisor_payload(self) -> dict[str, Any] | None:
        if self._merged_result is None:
            return None
        from core.advisor import build_advisor_report
        from core.cv.metrics import AnalysisResult, aggregate_buckets

        gid = self._store.state.active_game_id
        game = self._store.games[gid]
        profile = self._store.get_game_profile(gid)
        hw = self._store.state.hardware_profile
        eff_dpi = (
            hw.mouse.effective_dpi_x
            if (hw.mouse.true_dpi_x and hw.mouse.true_dpi_x > 0)
            else self._store.effective_dpi_for_profile(profile)
        )

        included_eps = [ep for ep in self._merged_result.episodes if ep.episode_id not in self._excluded_ids]
        filtered = AnalysisResult(
            video_path=self._merged_result.video_path,
            game_id=self._merged_result.game_id,
            dpi_used=eff_dpi,
            sensitivity=profile.sensitivity,
            fov=profile.fov,
            backend_used=self._merged_result.backend_used,
            total_frames=self._merged_result.total_frames,
            processed_frames=self._merged_result.processed_frames,
            duration_sec=self._merged_result.duration_sec,
            processing_fps=self._merged_result.processing_fps,
            buckets=aggregate_buckets(included_eps),
            episodes=included_eps,
            notes=self._merged_result.notes,
        )
        rep = build_advisor_report(
            results=filtered,
            game=game,
            profile=profile,
            hardware=hw,
            all_games=self._store.games,
            all_profiles=self._store.state.game_profiles,
            eff_dpi=eff_dpi,
            lang=self._store.state.language,
        )
        rep.reports_merged = max(1, len(self._raw_results))
        self._advisor_report = rep

        return {
            "report": rep.to_dict(),
            "is_true_dpi": bool(hw.mouse.true_dpi_x and hw.mouse.true_dpi_x > 0),
            "excluded_ids": sorted(self._excluded_ids),
            "all_episodes": [asdict(ep) for ep in self._merged_result.episodes],
            "has_video_file": bool(self._merged_result.video_path and Path(self._merged_result.video_path).is_file()),
        }

    def load_report_files(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False}
        import webview

        start_dir = str(paths.REPORTS_DIR) if paths.REPORTS_DIR.is_dir() else str(paths.APP_DIR)
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=start_dir,
            allow_multiple=True,
            file_types=("JSON Reports (*.json)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        try:
            from core.advisor import load_analysis_result_json, merge_analysis_results

            loaded = [load_analysis_result_json(p) for p in files]
            self._raw_results = loaded
            self._merged_result = merge_analysis_results(loaded)
            self._excluded_ids.clear()
            return {"ok": True, "advisor": self._build_advisor_payload()}
        except Exception as exc:
            traceback.print_exc()
            return {"ok": False, "message": str(exc)}

    def toggle_episode_exclusion(self, episode_id: int, included: bool) -> dict[str, Any]:
        eid = int(episode_id)
        if included:
            self._excluded_ids.discard(eid)
        else:
            self._excluded_ids.add(eid)
        return {"ok": True, "advisor": self._build_advisor_payload()}

    def refresh_advisor(self) -> dict[str, Any]:
        return {"ok": True, "advisor": self._build_advisor_payload()}

    def get_episode_frame(self, episode_id: int, sample_idx: int) -> dict[str, Any]:
        if self._merged_result is None:
            return {"ok": False}
        ep = next((e for e in self._merged_result.episodes if e.episode_id == int(episode_id)), None)
        if ep is None or not ep.timestamps_sec:
            return {"ok": False}
        idx = max(0, min(int(sample_idx), len(ep.timestamps_sec) - 1))
        ts = ep.timestamps_sec[idx]
        vpath = self._merged_result.video_path
        if not vpath or not Path(vpath).is_file():
            return {"ok": False, "message": "Исходный видеофайл не найден на диске."}
        from core.video_loader import render_episode_frame

        frame = render_episode_frame(
            video_path=vpath,
            timestamp_sec=ts,
            error_x_deg=ep.error_x_deg,
            error_y_deg=ep.error_y_deg,
            sample_idx=idx,
            vfov_deg=ep.effective_vfov_deg,
            target_width=640,
        )
        return {
            "ok": frame is not None,
            "image_url": _preview_to_data_url(frame, quality=82),
            "timestamp_sec": round(ts, 2),
            "error_x_deg": ep.error_x_deg[idx] if idx < len(ep.error_x_deg) else 0.0,
        }

    def apply_recommendations(self) -> dict[str, Any]:
        rep = self._advisor_report
        if rep is None:
            return {"ok": False, "message": "Нет активного отчёта."}
        gid = self._store.state.active_game_id
        prof = self._store.get_game_profile(gid)
        changed = False
        for s in rep.slot_recommendations:
            if s.status not in ("lower_sens", "raise_sens"):
                continue
            if s.mode == "Hipfire":
                prof.sensitivity = s.recommended_value
                changed = True
            else:
                tier = next((t for t in prof.zoom_tiers if t.label == s.tier_label), None)
                if tier is not None:
                    tier.multiplier = s.recommended_value
                    changed = True
        if changed:
            self._store.save()
        return {
            "ok": changed,
            "game_state": self._build_game_state(),
            "advisor": self._build_advisor_payload(),
        }

    def export_advisor_report(self, fmt: str = "md") -> dict[str, Any]:
        rep = self._advisor_report
        if rep is None or self._window is None:
            return {"ok": False}
        import webview

        ext = "json" if fmt == "json" else "md"
        ft = ("JSON (*.json)",) if ext == "json" else ("Markdown (*.md)",)
        paths.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        dest = self._window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(paths.REPORTS_DIR),
            save_filename=f"advisor_{rep.game_id}.{ext}",
            file_types=ft,
        )
        if not dest:
            return {"ok": False, "cancelled": True}
        out = Path(dest if isinstance(dest, str) else dest[0])
        if ext == "json":
            out.write_text(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            out.write_text(rep.to_markdown(), encoding="utf-8")
        return {"ok": True, "path": str(out)}

    # ------------------------------------------------------------------
    # Lightweight Match Log & 1-Click Quick Scan (100% local JSON)
    # ------------------------------------------------------------------

    def get_match_log(self) -> dict[str, Any]:
        return {"ok": True, "entries": self._match_log.list_dicts()}

    def pick_match_video_path(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False}
        import webview

        start_dir = ""
        if self._store.state.last_vod_path:
            p = Path(self._store.state.last_vod_path).parent
            if p.is_dir():
                start_dir = str(p)
        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=start_dir,
            allow_multiple=False,
            file_types=("Video Files (*.mp4;*.mkv;*.mov;*.avi;*.webm)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        return {"ok": True, "path": files[0], "name": Path(files[0]).name}

    def add_match_log_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        gid = self._store.state.active_game_id
        prof = self._store.get_game_profile(gid)
        eff_dpi = self._store.effective_dpi_for_profile(prof)
        optic = getattr(prof, "optic_position", "far")
        default_summary = f"Sens {prof.sensitivity} · {eff_dpi:.0f} DPI · FOV {prof.fov:.0f} · MDC {prof.mdv_coeff:.2f} · {optic.capitalize()}"
        entry = self._match_log.add_entry(
            title=str(payload.get("title", "")),
            mode_weapon=str(payload.get("mode_weapon", "")),
            preset_summary=str(payload.get("preset_summary") or default_summary),
            tags=payload.get("tags") if isinstance(payload.get("tags"), list) else [],
            notes=str(payload.get("notes", "")),
            video_path=payload.get("video_path"),
            profile_snapshot=prof.to_dict(),
            played_at=payload.get("played_at"),
        )
        return {"ok": True, "entry": entry.to_dict(), "entries": self._match_log.list_dicts()}

    def attach_match_video(self, entry_id: str) -> dict[str, Any]:
        picked = self.pick_match_video_path()
        if not picked.get("ok"):
            return picked
        updated = self._match_log.attach_video(str(entry_id), str(picked["path"]))
        return {"ok": updated is not None, "entries": self._match_log.list_dicts()}

    def delete_match_log_entry(self, entry_id: str) -> dict[str, Any]:
        ok = self._match_log.delete_entry(str(entry_id))
        return {"ok": ok, "entries": self._match_log.list_dicts()}

    def quick_scan_match(self, entry_id: str) -> dict[str, Any]:
        """Probe attached clip of a Match Log entry and immediately launch Quick Scan CV."""
        entry = self._match_log.get_entry(str(entry_id))
        is_en = self._store.state.language == "en"
        if entry is None:
            return {"ok": False, "message": "Match entry not found." if is_en else "Запись матча не найдена."}
        if not entry.video_path or not Path(entry.video_path).is_file():
            return {"ok": False, "message": "Attach a local video clip first." if is_en else "Сначала прикрепи локальный видеофайл к матчу."}
        probed = self.probe_vod_file(entry.video_path)
        if not probed.get("ok"):
            return probed
        self._active_match_scan_id = entry.id
        started = self.start_vod_analysis()
        if not started.get("ok"):
            self._active_match_scan_id = None
            return started
        return {"ok": True, "vod": probed}

    # ------------------------------------------------------------------
    # Updater & Zero-Bloat Maintenance
    # ------------------------------------------------------------------

    def get_maintenance_info(self) -> dict[str, Any]:
        return {
            "version": asdict(load_version_info()),
            "stats": asdict(get_maintenance_stats()),
            "app_dir": str(paths.APP_DIR),
        }

    def check_updates_online(self, github_repo: str) -> dict[str, Any]:
        try:
            save_github_repo(github_repo)
            info = load_version_info()
            rel = check_github_update(github_repo, info.version)
            return {"ok": True, "release": asdict(rel), "current_version": info.version}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def download_and_apply_update(self, download_url: str) -> dict[str, Any]:
        try:
            zpath = download_patch_zip(download_url)
            _, msg = apply_zip_patch(zpath)
            return {"ok": True, "message": msg}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def install_local_patch(self) -> dict[str, Any]:
        if self._window is None:
            return {"ok": False}
        import webview

        files = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(paths.APP_DIR),
            allow_multiple=False,
            file_types=("ZIP Patch (*.zip)", "All Files (*.*)"),
        )
        if not files:
            return {"ok": False, "cancelled": True}
        try:
            _, msg = apply_zip_patch(files[0])
            return {"ok": True, "message": msg, "maintenance": self.get_maintenance_info()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def rollback_version(self) -> dict[str, Any]:
        try:
            msg = rollback_previous_version()
            return {"ok": True, "message": msg, "maintenance": self.get_maintenance_info()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def run_cleanup(self, clear_reports: bool, clear_backup: bool, clear_cache: bool) -> dict[str, Any]:
        freed = cleanup_maintenance(
            clear_reports=bool(clear_reports),
            clear_backup=bool(clear_backup),
            clear_tmp=bool(clear_cache),
            clear_pycache=bool(clear_cache),
        )
        return {"ok": True, "freed_mb": freed, "maintenance": self.get_maintenance_info()}

    def restart_app(self) -> None:
        restart_application()
        self.close_window()
