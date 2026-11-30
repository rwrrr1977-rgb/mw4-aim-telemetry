"""Module A: Game Profiles & Mathematical Engine (100% passive, pure math).

Provides:
- Extensible game engine preset loader (`data/games.json`).
- User game profiles with custom ADS zoom multiplier tables.
- Exact `cm/360°`, `in/360°`, and `eDPI` calculations (supporting True DPI).
- FOV conversions between `HFOV_16_9`, `HFOV_4_3`, `VFOV`, and actual display HFOV.
- Focal length `f = H / (2 * tan(VFOV / 2))` and exact rectilinear pixel-to-degrees math.
- Cross-game sensitivity conversion via `360° Distance` and
  `Monitor Distance Vertical (MDV 0% / 100% / custom %)`.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

FovType = Literal["HFOV_16_9", "HFOV_4_3", "VFOV"]
ConversionMethod = Literal["360_distance", "mdv"]
AdsFovMode = Literal["affected", "independent"]
AdsSensType = Literal["relative", "legacy"]
AdsTransitionTiming = Literal["instant", "gradual", "after_zoom"]
OpticPosition = Literal["far", "default", "close"]
GripType = Literal["palm", "claw", "fingertip", "hybrid"]
FingerLayout = Literal["1-2-2", "1-3-1"]

CM_PER_INCH = 2.54
ASPECT_16_9 = 16.0 / 9.0
ASPECT_4_3 = 4.0 / 3.0
MW4_INDEPENDENT_BASE_HFOV = 80.0

# Comfortable cm/360° corridors per grip style for MW4 / Warzone tracking + flick balance
GRIP_CM360_CORRIDOR: dict[str, tuple[float, float]] = {
    "palm": (32.0, 58.0),
    "claw": (26.0, 46.0),
    "fingertip": (20.0, 38.0),
    "hybrid": (24.0, 48.0),
}

GRIP_LABELS_RU: dict[str, str] = {
    "palm": "Ладонный (Palm)",
    "claw": "Коготь (Claw)",
    "fingertip": "Кончики пальцев (Fingertip)",
    "hybrid": "Гибридный (Hybrid)",
}

GRIP_LABELS_EN: dict[str, str] = {
    "palm": "Palm",
    "claw": "Claw",
    "fingertip": "Fingertip",
    "hybrid": "Hybrid",
}


@dataclass
class ZoomTier:
    label: str
    zoom_factor: float = 1.0
    multiplier: float = 1.0


@dataclass
class GamePreset:
    id: str
    name: str
    engine: str
    yaw: float
    fov_type: FovType
    fov_min: float
    fov_max: float
    default_fov: float
    fov_locked: bool = False
    default_sens: float = 1.0
    sens_unit: str = "scalar"  # "scalar" or "percent"
    sens_decimals: int = 2
    ads_decimals: int = 2
    hipfire_setting_name: str = "Чувствительность мыши"
    ads_setting_prefix: str = "Множитель ADS"
    ads_scaling: str = "mdv_relative"
    default_mdv_coeff: float = 1.33
    default_zoom_tiers: list[ZoomTier] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "GamePreset":
        tiers = [ZoomTier(**t) for t in data.get("default_zoom_tiers", [])]
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            engine=str(data.get("engine", "")),
            yaw=float(data["yaw"]),
            fov_type=data["fov_type"],
            fov_min=float(data.get("fov_min", 60.0)),
            fov_max=float(data.get("fov_max", 120.0)),
            default_fov=float(data.get("default_fov", 90.0)),
            fov_locked=bool(data.get("fov_locked", False)),
            default_sens=float(data.get("default_sens", 1.0)),
            sens_unit=str(data.get("sens_unit", "scalar")),
            sens_decimals=int(data.get("sens_decimals", 2)),
            ads_decimals=int(data.get("ads_decimals", 2)),
            hipfire_setting_name=str(data.get("hipfire_setting_name", "Чувствительность мыши")),
            ads_setting_prefix=str(data.get("ads_setting_prefix", "Множитель ADS")),
            ads_scaling=str(data.get("ads_scaling", "mdv_relative")),
            default_mdv_coeff=float(data.get("default_mdv_coeff", 1.33)),
            default_zoom_tiers=tiers,
        )


@dataclass
class UserGameProfile:
    game_id: str
    dpi: float
    sensitivity: float
    fov: float
    polling_hz: int = 1000
    mdv_coeff: float = 1.33
    ads_fov_mode: AdsFovMode = "affected"
    ads_sens_type: AdsSensType = "relative"
    ads_transition_timing: AdsTransitionTiming = "gradual"
    optic_position: OpticPosition = "far"
    zoom_tiers: list[ZoomTier] = field(default_factory=list)
    config_path: str | None = None
    custom_onnx_path: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "UserGameProfile":
        tiers = [ZoomTier(**t) for t in data.get("zoom_tiers", [])]
        fov_mode = str(data.get("ads_fov_mode", "affected"))
        if fov_mode not in ("affected", "independent"):
            fov_mode = "affected"
        sens_type = str(data.get("ads_sens_type", "relative"))
        if sens_type not in ("relative", "legacy"):
            sens_type = "relative"
        timing = str(data.get("ads_transition_timing", "gradual"))
        if timing not in ("instant", "gradual", "after_zoom"):
            timing = "gradual"
        optic_pos = str(data.get("optic_position", "far"))
        if optic_pos not in ("far", "default", "close"):
            optic_pos = "far"
        return cls(
            game_id=str(data["game_id"]),
            dpi=float(data["dpi"]),
            sensitivity=float(data["sensitivity"]),
            fov=float(data["fov"]),
            polling_hz=int(data.get("polling_hz", 1000)),
            mdv_coeff=float(data.get("mdv_coeff", 1.33)),
            ads_fov_mode=fov_mode,  # type: ignore[arg-type]
            ads_sens_type=sens_type,  # type: ignore[arg-type]
            ads_transition_timing=timing,  # type: ignore[arg-type]
            optic_position=optic_pos,  # type: ignore[arg-type]
            zoom_tiers=tiers,
            config_path=data.get("config_path"),
            custom_onnx_path=data.get("custom_onnx_path"),
        )


@dataclass
class ZoomMetrics:
    label: str
    zoom_factor: float
    multiplier: float
    effective_vfov_deg: float
    effective_hfov_deg: float
    deg_per_count: float
    cm_per_360: float
    cm_per_180: float
    mdv_0_ideal_multiplier: float
    mdv_100_ideal_multiplier: float
    mdc_recommended_multiplier: float
    legacy_mode: bool = False


@dataclass
class ErgonomicsCorridor:
    grip_type: str
    grip_label: str
    cm_per_360: float
    cm_per_180: float
    corridor_min_cm: float
    corridor_max_cm: float
    space_cm: float
    usable_space_cm: float
    fits_180: bool
    in_grip_corridor: bool
    status: str  # "optimal" | "too_fast" | "too_slow" | "pad_limited"
    message: str


def load_game_presets(json_path: str | Path) -> dict[str, GamePreset]:
    """Load game engine presets keyed by `game.id`."""
    path = Path(json_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    presets: dict[str, GamePreset] = {}
    for item in raw.get("games", []):
        preset = GamePreset.from_dict(item)
        presets[preset.id] = preset
    return presets


# ---------------------------------------------------------------------------
# 1. Core Sensitivity & Physical Distance Math
# ---------------------------------------------------------------------------

def degrees_per_count(sensitivity: float, yaw: float, multiplier: float = 1.0) -> float:
    """Angular camera rotation (degrees) per single mouse count."""
    if sensitivity <= 0 or yaw <= 0 or multiplier <= 0:
        raise ValueError("sensitivity, yaw, and multiplier must be positive")
    return sensitivity * yaw * multiplier


def calculate_cm_per_360(
    dpi: float,
    sensitivity: float,
    yaw: float,
    multiplier: float = 1.0,
) -> float:
    """Physical distance in centimeters required for a full 360-degree turn."""
    if dpi <= 0:
        raise ValueError("dpi must be positive")
    dpc = degrees_per_count(sensitivity, yaw, multiplier)
    counts_per_360 = 360.0 / dpc
    return (counts_per_360 / dpi) * CM_PER_INCH


def calculate_sensitivity_from_cm360(
    cm_per_360: float,
    dpi: float,
    yaw: float,
    multiplier: float = 1.0,
) -> float:
    """Inverse of `calculate_cm_per_360`: find in-game sensitivity for a target cm/360°."""
    if cm_per_360 <= 0 or dpi <= 0 or yaw <= 0 or multiplier <= 0:
        raise ValueError("cm_per_360, dpi, yaw, and multiplier must be positive")
    return (360.0 * CM_PER_INCH) / (cm_per_360 * dpi * yaw * multiplier)


def calculate_edpi(dpi: float, sensitivity: float, sens_unit: str = "scalar") -> float:
    """Effective DPI (for percentage games like Fortnite, scales by 0.01)."""
    if dpi <= 0 or sensitivity <= 0:
        raise ValueError("dpi and sensitivity must be positive")
    return dpi * (sensitivity / 100.0) if sens_unit == "percent" else dpi * sensitivity


# ---------------------------------------------------------------------------
# 2. FOV & Rectilinear Projection Math (VFOV / HFOV / Focal Length / px->deg)
# ---------------------------------------------------------------------------

def hfov_to_vfov(hfov_deg: float, aspect_ratio: float) -> float:
    """Convert horizontal FOV (degrees) at given aspect ratio to vertical FOV (degrees)."""
    if not (0.0 < hfov_deg < 180.0):
        raise ValueError("hfov_deg must be in (0, 180)")
    if aspect_ratio <= 0:
        raise ValueError("aspect_ratio must be positive")
    half_h_rad = math.radians(hfov_deg) / 2.0
    half_v_rad = math.atan(math.tan(half_h_rad) / aspect_ratio)
    return math.degrees(2.0 * half_v_rad)


def vfov_to_hfov(vfov_deg: float, aspect_ratio: float) -> float:
    """Convert vertical FOV (degrees) to horizontal FOV (degrees) at given aspect ratio."""
    if not (0.0 < vfov_deg < 180.0):
        raise ValueError("vfov_deg must be in (0, 180)")
    if aspect_ratio <= 0:
        raise ValueError("aspect_ratio must be positive")
    half_v_rad = math.radians(vfov_deg) / 2.0
    half_h_rad = math.atan(math.tan(half_v_rad) * aspect_ratio)
    return math.degrees(2.0 * half_h_rad)


def game_fov_to_vfov(fov_deg: float, fov_type: FovType) -> float:
    """Convert a game's native FOV slider value into true Vertical FOV (degrees)."""
    if fov_type == "VFOV":
        if not (0.0 < fov_deg < 180.0):
            raise ValueError("fov_deg must be in (0, 180)")
        return float(fov_deg)
    if fov_type == "HFOV_16_9":
        return hfov_to_vfov(fov_deg, ASPECT_16_9)
    if fov_type == "HFOV_4_3":
        return hfov_to_vfov(fov_deg, ASPECT_4_3)
    raise ValueError(f"Unsupported fov_type: {fov_type}")


def zoom_vfov(hipfire_vfov_deg: float, zoom_factor: float) -> float:
    """Compute zoomed Vertical FOV using rectilinear focal-length scaling."""
    if zoom_factor <= 0:
        raise ValueError("zoom_factor must be positive")
    if zoom_factor == 1.0:
        return hipfire_vfov_deg
    half_rad = math.radians(hipfire_vfov_deg) / 2.0
    zoomed_half = math.atan(math.tan(half_rad) / zoom_factor)
    return math.degrees(2.0 * zoomed_half)


def focal_length_px(frame_height: int, vfov_deg: float) -> float:
    """Rectilinear focal length in pixels: f = H / (2 * tan(VFOV / 2))."""
    if frame_height <= 0:
        raise ValueError("frame_height must be positive")
    if not (0.0 < vfov_deg < 180.0):
        raise ValueError("vfov_deg must be in (0, 180)")
    return frame_height / (2.0 * math.tan(math.radians(vfov_deg) / 2.0))


def pixels_to_degrees(
    delta_px: float,
    frame_height: int,
    vfov_deg: float,
    offset_from_center_px: float = 0.0,
) -> float:
    """Convert pixel displacement into exact camera rotation angle in degrees.

    When `offset_from_center_px == 0`, computes `atan(delta_px / f)`.
    When `offset_from_center_px != 0`, computes exact differential angle:
    `atan((offset + delta_px) / f) - atan(offset / f)`.
    """
    f = focal_length_px(frame_height, vfov_deg)
    if offset_from_center_px == 0.0:
        return math.degrees(math.atan(delta_px / f))
    a1 = math.atan(offset_from_center_px / f)
    a2 = math.atan((offset_from_center_px + delta_px) / f)
    return math.degrees(a2 - a1)


def degrees_to_pixels(angle_deg: float, frame_height: int, vfov_deg: float) -> float:
    """Inverse of `pixels_to_degrees` around screen center."""
    f = focal_length_px(frame_height, vfov_deg)
    return f * math.tan(math.radians(angle_deg))


# ---------------------------------------------------------------------------
# 3. Monitor Distance Vertical (MDV) & Cross-Game Sensitivity Converter
# ---------------------------------------------------------------------------

def mdv_scale_factor(
    src_vfov_deg: float,
    dst_vfov_deg: float,
    mdv_percent: float = 0.0,
) -> float:
    """Compute angular sensitivity scale factor for Monitor Distance Vertical (MDV).

    Args:
        src_vfov_deg: Source Vertical FOV in degrees.
        dst_vfov_deg: Target Vertical FOV in degrees.
        mdv_percent: Match percentage of half-vertical screen distance:
            - `0.0`   -> MDV 0% (exact focal-length / crosshair tracking match).
            - `100.0` -> MDV 100% (top/bottom vertical screen edge match).
            - `133.33` -> CoD/Battlefield 1.33 coefficient match.
            - `177.78` -> 16:9 horizontal edge match.
    """
    if mdv_percent < 0:
        raise ValueError("mdv_percent must be >= 0")
    t_src = math.tan(math.radians(src_vfov_deg) / 2.0)
    t_dst = math.tan(math.radians(dst_vfov_deg) / 2.0)
    if mdv_percent == 0.0:
        return t_dst / t_src
    c = mdv_percent / 100.0
    return math.atan(c * t_dst) / math.atan(c * t_src)


def convert_sensitivity(
    src_game: GamePreset,
    dst_game: GamePreset,
    src_sens: float,
    src_dpi: float,
    dst_dpi: float | None = None,
    method: ConversionMethod = "360_distance",
    src_fov: float | None = None,
    dst_fov: float | None = None,
    mdv_percent: float = 0.0,
    src_zoom_factor: float = 1.0,
    dst_zoom_factor: float = 1.0,
) -> float:
    """Convert sensitivity between two games using `360_distance` or `mdv`."""
    target_dpi = float(dst_dpi) if dst_dpi is not None else float(src_dpi)
    if src_sens <= 0 or src_dpi <= 0 or target_dpi <= 0:
        raise ValueError("sensitivity and DPI values must be positive")

    src_dpc = degrees_per_count(src_sens, src_game.yaw)

    if method == "360_distance":
        scale = 1.0
    elif method == "mdv":
        s_fov = src_fov if src_fov is not None else src_game.default_fov
        d_fov = dst_fov if dst_fov is not None else dst_game.default_fov
        src_vfov = zoom_vfov(game_fov_to_vfov(s_fov, src_game.fov_type), src_zoom_factor)
        dst_vfov = zoom_vfov(game_fov_to_vfov(d_fov, dst_game.fov_type), dst_zoom_factor)
        scale = mdv_scale_factor(src_vfov, dst_vfov, mdv_percent=mdv_percent)
    else:
        raise ValueError(f"Unsupported conversion method: {method}")

    dst_dpc = src_dpc * scale * (src_dpi / target_dpi)
    return dst_dpc / dst_game.yaw


def evaluate_ergonomics_corridor(
    cm_per_360: float,
    grip_type: str = "claw",
    space_cm: float = 45.0,
    edge_margin_cm: float = 4.0,
    lang: str = "ru",
) -> ErgonomicsCorridor:
    """Check whether cm/360° and cm/180° fit the player's grip corridor and desk space."""
    g = grip_type if grip_type in GRIP_CM360_CORRIDOR else "claw"
    c_min, c_max = GRIP_CM360_CORRIDOR[g]
    is_en = lang == "en"
    grip_label = (GRIP_LABELS_EN if is_en else GRIP_LABELS_RU)[g]
    cm180 = cm_per_360 / 2.0
    usable = max(10.0, float(space_cm) - edge_margin_cm)
    fits_180 = cm180 <= usable
    in_corridor = c_min <= cm_per_360 <= c_max

    if not fits_180:
        deficit = cm180 - usable
        status = "pad_limited"
        msg = (
            f"Desk space limited: a 180° turn needs {cm180:.1f} cm, but usable width is {usable:.1f} cm "
            f"(short by {deficit:.1f} cm — mouse lift/reset required)."
            if is_en
            else f"Не хватает рабочей зоны стола: для разворота 180° нужно {cm180:.1f} см, "
                 f"а доступно {usable:.1f} см (дефицит {deficit:.1f} см — придётся перекладывать мышь)."
        )
    elif cm_per_360 < c_min:
        status = "too_fast"
        msg = (
            f"Sensitivity is twitchy for {grip_label} grip ({cm_per_360:.1f} cm/360° vs {c_min:.0f}–{c_max:.0f} cm/360° corridor): "
            "higher risk of micro-correction overshoots."
            if is_en
            else f"Сенса резковата для хвата «{grip_label}» ({cm_per_360:.1f} см/360° при комфортном "
                 f"коридоре {c_min:.0f}–{c_max:.0f} см/360°): возрастает риск перелётов на микродоводке."
        )
    elif cm_per_360 > c_max:
        status = "too_slow"
        msg = (
            f"Sensitivity is slower than typical for {grip_label} grip ({cm_per_360:.1f} cm/360° vs {c_min:.0f}–{c_max:.0f} cm/360° corridor): "
            "may cause undershoots on fast target switches."
            if is_en
            else f"Сенса тяжелее обычной для хвата «{grip_label}» ({cm_per_360:.1f} см/360° при коридоре "
                 f"{c_min:.0f}–{c_max:.0f} см/360°): возможны недолёты на быстрых разворотах."
        )
    else:
        status = "optimal"
        msg = (
            f"Great balance: {cm_per_360:.1f} cm/360° (180° = {cm180:.1f} cm) fits {grip_label} grip corridor "
            f"({c_min:.0f}–{c_max:.0f} cm) and comfortably clears usable desk width ({usable:.1f} cm)."
            if is_en
            else f"Отличный баланс: {cm_per_360:.1f} см/360° (180° = {cm180:.1f} см) попадает в коридор "
                 f"хвата «{grip_label}» ({c_min:.0f}–{c_max:.0f} см) и свободно помещается на столе ({usable:.1f} см)."
        )

    return ErgonomicsCorridor(
        grip_type=g,
        grip_label=grip_label,
        cm_per_360=round(cm_per_360, 2),
        cm_per_180=round(cm180, 2),
        corridor_min_cm=c_min,
        corridor_max_cm=c_max,
        space_cm=round(float(space_cm), 1),
        usable_space_cm=round(usable, 1),
        fits_180=fits_180,
        in_grip_corridor=in_corridor,
        status=status,
        message=msg,
    )


def compute_zoom_table(
    game: GamePreset,
    profile: UserGameProfile,
    display_aspect: float = ASPECT_16_9,
    eff_dpi: float | None = None,
) -> list[ZoomMetrics]:
    """Calculate MW4-aware per-zoom VFOV, HFOV, cm/360°, cm/180°, and MDC multipliers.

    Respects `ads_fov_mode` ("affected" vs "independent") and `ads_sens_type`
    ("relative" with Monitor Distance Coefficient vs "legacy").
    """
    dpi_val = float(eff_dpi) if eff_dpi and eff_dpi > 0 else float(profile.dpi)
    hip_vfov = game_fov_to_vfov(profile.fov, game.fov_type)
    indep_base_vfov = hfov_to_vfov(MW4_INDEPENDENT_BASE_HFOV, ASPECT_16_9)
    is_legacy = getattr(profile, "ads_sens_type", "relative") == "legacy"
    is_independent = getattr(profile, "ads_fov_mode", "affected") == "independent"

    tiers = profile.zoom_tiers if profile.zoom_tiers else game.default_zoom_tiers
    results: list[ZoomMetrics] = []

    for tier in tiers:
        if tier.zoom_factor <= 1.0:
            eff_vfov = hip_vfov
        elif is_independent:
            # Independent ADS FOV zooms from fixed 80° base HFOV regardless of hipfire FOV
            eff_vfov = zoom_vfov(min(hip_vfov, indep_base_vfov), tier.zoom_factor)
        else:
            eff_vfov = zoom_vfov(hip_vfov, tier.zoom_factor)

        eff_hfov = vfov_to_hfov(eff_vfov, display_aspect)

        if tier.zoom_factor <= 1.0:
            engine_ads_scale = 1.0
        elif game.ads_scaling in ("mdv_relative", "usa_mdv"):
            if is_legacy:
                # Legacy ignores MDC slider and uses linear FOV angle ratio
                engine_ads_scale = eff_vfov / hip_vfov
            else:
                engine_ads_scale = mdv_scale_factor(
                    hip_vfov, eff_vfov, mdv_percent=profile.mdv_coeff * 100.0
                )
        else:
            engine_ads_scale = 1.0

        eff_mult = engine_ads_scale * tier.multiplier
        dpc = degrees_per_count(profile.sensitivity, game.yaw, eff_mult)
        cm360 = calculate_cm_per_360(dpi_val, profile.sensitivity, game.yaw, eff_mult)

        ideal_0 = mdv_scale_factor(hip_vfov, eff_vfov, mdv_percent=0.0) / max(1e-6, engine_ads_scale)
        ideal_100 = mdv_scale_factor(hip_vfov, eff_vfov, mdv_percent=100.0) / max(1e-6, engine_ads_scale)

        # MW4 coherent MDC-matched slot multiplier (step 0.01) — never literal 1:1 cm/360° across zooms
        if tier.zoom_factor <= 1.0:
            mdc_rec = 1.0
        elif is_legacy:
            # In Legacy, show multiplier needed to approximate current MDC feel if user insists on Legacy
            target_scale = mdv_scale_factor(hip_vfov, eff_vfov, mdv_percent=profile.mdv_coeff * 100.0)
            mdc_rec = round(target_scale / max(1e-6, engine_ads_scale), game.ads_decimals)
        else:
            # In Relative with chosen MDC, engine already applies MDC; 1.00 = pure MDC match,
            # while MDV 0% micro-tracking target is slightly tighter on low zoom and relaxes on high zoom
            mdc_rec = round(ideal_0, game.ads_decimals)

        results.append(
            ZoomMetrics(
                label=tier.label,
                zoom_factor=tier.zoom_factor,
                multiplier=round(tier.multiplier, game.ads_decimals),
                effective_vfov_deg=round(eff_vfov, 2),
                effective_hfov_deg=round(eff_hfov, 2),
                deg_per_count=dpc,
                cm_per_360=round(cm360, 2),
                cm_per_180=round(cm360 / 2.0, 2),
                mdv_0_ideal_multiplier=round(ideal_0, 3),
                mdv_100_ideal_multiplier=round(ideal_100, 3),
                mdc_recommended_multiplier=mdc_rec,
                legacy_mode=is_legacy,
            )
        )
    return results
