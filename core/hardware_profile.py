"""Module E: Hardware & Surface Profile (100% offline, passive data model).

Stores mouse, sensor, skates, and mousepad parameters, computes real True DPI
deviation, calculates an integral `surface_control_index`, checks mousepad width
against 180-degree turns, and generates hardware-aware thresholds & warnings.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

PadType = Literal[
    "Speed Glass",
    "Control Glass",
    "Speed Cloth / Hybrid",
    "Balanced Cloth",
    "Control / Mud Cloth",
]

SkatesType = Literal[
    "PTFE Dots",
    "Full-size PTFE",
    "Hardened / UHMW-PE",
    "Glass Skates",
]

ExternalAccelType = Literal["Off", "Linear", "Classic", "Motivity"]
MouseWeightClass = Literal["ultralight", "medium", "heavy"]
PadSurfaceType = Literal["speed_glass", "hybrid", "control"]

WEIGHT_CLASS_META: dict[str, tuple[str, float, float]] = {
    # key: (label_ru, representative_weight_g, control_mod)
    "ultralight": ("Ultralight (<55 г)", 48.0, -0.07),
    "medium": ("Medium (55–75 г)", 65.0, 0.0),
    "heavy": ("Heavy (>75 г)", 85.0, 0.09),
}

SURFACE_CLASS_META: dict[str, tuple[str, float, PadType]] = {
    # key: (label_ru, base_control_index, legacy_pad_type)
    "speed_glass": ("Speed / Glass", 0.22, "Control Glass"),
    "hybrid": ("Hybrid", 0.50, "Speed Cloth / Hybrid"),
    "control": ("Control", 0.80, "Control / Mud Cloth"),
}

PAD_CONTROL_BASE: dict[str, float] = {
    "Speed Glass": 0.12,
    "Control Glass": 0.28,
    "Speed Cloth / Hybrid": 0.48,
    "Balanced Cloth": 0.68,
    "Control / Mud Cloth": 0.90,
}

SKATES_CONTROL_MOD: dict[str, float] = {
    "Glass Skates": -0.14,
    "PTFE Dots": -0.06,
    "Full-size PTFE": 0.04,
    "Hardened / UHMW-PE": 0.08,
}


@dataclass
class MouseProfile:
    model: str = "WLMOUSE Huan"
    weight_g: float = 49.0
    dpi_x: int = 1600
    dpi_y: int = 1600
    true_dpi_x: float | None = None
    true_dpi_y: float | None = None
    polling_hz: int = 4000
    lod_mm: float = 1.0
    motion_sync: bool = False
    angle_snapping: bool = False
    ripple_control: bool = False
    external_accel: ExternalAccelType = "Off"

    @property
    def effective_dpi_x(self) -> float:
        """Returns calibrated True DPI X if available, otherwise nominal DPI X."""
        return float(self.true_dpi_x) if self.true_dpi_x and self.true_dpi_x > 0 else float(self.dpi_x)

    @property
    def effective_dpi_y(self) -> float:
        """Returns calibrated True DPI Y if available, otherwise nominal DPI Y."""
        return float(self.true_dpi_y) if self.true_dpi_y and self.true_dpi_y > 0 else float(self.dpi_y)

    def dpi_deviation_pct_x(self) -> float | None:
        """Percentage deviation of True DPI X from nominal DPI X."""
        if not self.true_dpi_x or self.dpi_x <= 0:
            return None
        return round(((self.true_dpi_x - self.dpi_x) / self.dpi_x) * 100.0, 2)

    def dpi_deviation_pct_y(self) -> float | None:
        """Percentage deviation of True DPI Y from nominal DPI Y."""
        if not self.true_dpi_y or self.dpi_y <= 0:
            return None
        return round(((self.true_dpi_y - self.dpi_y) / self.dpi_y) * 100.0, 2)


@dataclass
class SurfaceProfile:
    pad_model: str = "GLSSWRKS Zofia"
    pad_type: PadType = "Control Glass"
    skates_type: SkatesType = "PTFE Dots"
    width_cm: float = 52.5
    height_cm: float = 45.0

    @property
    def is_glass(self) -> bool:
        return "glass" in self.pad_type.lower()


@dataclass
class PadWidthCheck:
    fits_180: bool
    required_180_cm: float
    usable_width_cm: float
    margin_cm: float
    message: str


@dataclass
class HardwareProfile:
    id: str = "custom_mw4"
    name: str = "MW4 / Warzone Setup"
    mouse: MouseProfile = field(default_factory=MouseProfile)
    surface: SurfaceProfile = field(default_factory=SurfaceProfile)
    mouse_weight_class: MouseWeightClass = "ultralight"   # "ultralight" | "medium" | "heavy"
    pad_surface_type: PadSurfaceType = "speed_glass"      # "speed_glass" | "hybrid" | "control"
    grip_type: str = "claw"          # "palm" | "claw" | "fingertip" | "hybrid"
    finger_layout: str = "1-2-2"     # "1-2-2" | "1-3-1"
    space_cm: float = 48.0           # Usable desk/pad width for mouse sweeps (cm)

    def surface_control_index(self) -> float:
        """Compute integral friction/control index in [0.0, 1.0] from pad_surface_type & mouse_weight_class."""
        _, pad_score, _ = SURFACE_CLASS_META.get(self.pad_surface_type, SURFACE_CLASS_META["hybrid"])
        _, _, weight_mod = WEIGHT_CLASS_META.get(self.mouse_weight_class, WEIGHT_CLASS_META["medium"])
        return round(max(0.0, min(1.0, pad_score + weight_mod)), 3)

    def jitter_tolerance_multiplier(self) -> float:
        """Multiplier for acceptable micro-jitter threshold in Advisor.

        Speed/Glass + Ultralight mouse (<55g) has minimal static friction, so slight
        micro-oscillation during tracking is natural and should not be misclassified
        as excessive sensitivity.
        """
        if self.pad_surface_type == "speed_glass" and self.mouse_weight_class == "ultralight":
            return 1.38
        if self.pad_surface_type == "speed_glass":
            return 1.22
        if self.mouse_weight_class == "ultralight":
            return 1.14
        if self.pad_surface_type == "control" and self.mouse_weight_class == "heavy":
            return 0.90
        return 1.0

    def recommended_overshoot_step_pct(self) -> tuple[float, float]:
        """Suggested gentle sensitivity adjustment step range (min%, max%)."""
        if self.pad_surface_type == "speed_glass":
            return (3.0, 5.5) if self.mouse_weight_class == "ultralight" else (3.5, 6.5)
        if self.pad_surface_type == "control":
            return (5.0, 9.0) if self.mouse_weight_class == "heavy" else (4.5, 8.0)
        return (4.0, 7.5)

    def check_pad_width_for_180(
        self, cm_per_360: float, edge_margin_cm: float = 4.0
    ) -> PadWidthCheck:
        """Check whether a 180-degree swipe fits within usable mousepad width."""
        if cm_per_360 <= 0:
            raise ValueError("cm_per_360 must be positive")
        required_180 = cm_per_360 / 2.0
        usable_w = max(5.0, self.surface.width_cm - edge_margin_cm)
        margin = round(usable_w - required_180, 2)
        fits = margin >= 0.0
        if fits:
            msg = (
                f"Разворот 180° ({required_180:.1f} см) помещается в рабочую ширину "
                f"коврика {self.surface.pad_model} ({usable_w:.1f} см, запас {margin:.1f} см)."
            )
        else:
            msg = (
                f"Внимание: для 180° нужно {required_180:.1f} см, а рабочая ширина "
                f"коврика {self.surface.pad_model} — {usable_w:.1f} см "
                f"(не хватает {abs(margin):.1f} см — придётся перекладывать мышь)."
            )
        return PadWidthCheck(
            fits_180=fits,
            required_180_cm=round(required_180, 2),
            usable_width_cm=round(usable_w, 2),
            margin_cm=margin,
            message=msg,
        )

    def collect_warnings(self, lang: str = "ru") -> list[str]:
        """Generate hardware/firmware warnings that affect aim trajectory."""
        is_en = lang == "en"
        warnings: list[str] = []
        if self.mouse.angle_snapping:
            warnings.append(
                "Angle Snapping ON: artificial line straightening distorts natural flick arcs and micro-adjustments. Recommended: OFF."
                if is_en
                else "Angle Snapping ВКЛ: искусственное выравнивание линий искажает естественную дугу флика и мешает микродоводке. Рекомендуется выключить."
            )
        if self.mouse.ripple_control:
            warnings.append(
                "Ripple Control ON: high-DPI smoothing adds latency and smears micro-corrections. Recommended: OFF."
                if is_en
                else "Ripple Control ВКЛ: сглаживание на высоких DPI добавляет задержку и смазывает микрокоррекции. Рекомендуется выключить."
            )
        if self.mouse.motion_sync and self.mouse.polling_hz <= 1000:
            warnings.append(
                "Motion Sync ON at <=1000 Hz adds ~0.5–1 ms latency (negligible at 4000–8000 Hz)."
                if is_en
                else "Motion Sync ВКЛ при <=1000 Hz добавляет ~0.5–1 мс задержки (на 4000–8000 Hz влияние минимально: ~0.1–0.25 мс)."
            )
        if self.mouse.external_accel != "Off":
            warnings.append(
                f"External acceleration ({self.mouse.external_accel}) is active: physical cm/360° varies with hand speed."
                if is_en
                else f"Внешнее ускорение ({self.mouse.external_accel}) активно: физический cm/360° зависит от скорости руки, учитывайте это при конвертации."
            )
        if self.surface.is_glass and self.surface.skates_type == "Glass Skates":
            warnings.append(
                "Glass skates on a glass pad are not recommended (rapid wear & inconsistent glide). Use PTFE / UHMW-PE."
                if is_en
                else "Стеклянные глайды на стеклянном коврике: крайне не рекомендуется (быстрый износ покрытия и непредсказуемое трение). Используйте PTFE / UHMW-PE."
            )
        return warnings

    @staticmethod
    def calculate_true_dpi(counts: int, distance_cm: float) -> float:
        """Compute actual True DPI from measured sensor counts over a known distance in cm."""
        if counts <= 0:
            raise ValueError("counts must be positive")
        if distance_cm <= 0:
            raise ValueError("distance_cm must be positive")
        inches = distance_cm / 2.54
        return round(counts / inches, 2)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "HardwareProfile":
        mouse_data = data.get("mouse", {})
        surface_data = data.get("surface", {})
        mouse = MouseProfile(**mouse_data)
        surf = SurfaceProfile(**surface_data)

        w_cls = str(data.get("mouse_weight_class", ""))
        if w_cls not in ("ultralight", "medium", "heavy"):
            w_cls = "ultralight" if mouse.weight_g < 55.0 else ("heavy" if mouse.weight_g > 75.0 else "medium")

        p_surf = str(data.get("pad_surface_type", ""))
        if p_surf not in ("speed_glass", "hybrid", "control"):
            pt = surf.pad_type.lower()
            p_surf = "speed_glass" if "glass" in pt else ("control" if "control" in pt or "mud" in pt else "hybrid")

        grip = str(data.get("grip_type", "claw"))
        if grip not in ("palm", "claw", "fingertip", "hybrid"):
            grip = "claw"
        layout = str(data.get("finger_layout", "1-2-2"))
        if layout not in ("1-2-2", "1-3-1"):
            layout = "1-2-2"
        space = float(data.get("space_cm", surf.width_cm))
        return cls(
            id=str(data.get("id", "custom_mw4")),
            name=str(data.get("name", "MW4 / Warzone Setup")),
            mouse=mouse,
            surface=surf,
            mouse_weight_class=w_cls,  # type: ignore[arg-type]
            pad_surface_type=p_surf,  # type: ignore[arg-type]
            grip_type=grip,
            finger_layout=layout,
            space_cm=space,
        )


def load_hardware_presets(json_path: str | Path) -> list[HardwareProfile]:
    """Load hardware presets from a JSON file."""
    path = Path(json_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [HardwareProfile.from_dict(item) for item in raw.get("presets", [])]


def save_hardware_presets(json_path: str | Path, presets: list[HardwareProfile]) -> None:
    """Persist hardware presets to a JSON file."""
    path = Path(json_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"presets": [p.to_dict() for p in presets]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
