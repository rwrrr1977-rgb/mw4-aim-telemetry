"""Persistent JSON storage for user game profiles and hardware setup."""

from __future__ import annotations

import json
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from core import paths
from core.hardware_profile import HardwareProfile, load_hardware_presets
from core.math_engine import GamePreset, UserGameProfile, ZoomTier, load_game_presets

CURRENT_SCHEMA_VERSION = 1

PROJECT_ROOT = paths.APP_DIR
DEFAULT_GAMES_JSON = paths.GAMES_JSON
DEFAULT_HW_PRESETS_JSON = paths.HW_PRESETS_JSON
DEFAULT_USER_STATE_JSON = paths.USER_STATE_JSON


@dataclass
class UserAppState:
    active_game_id: str = "call_of_duty"
    use_true_dpi: bool = True
    language: str = "en"  # "en" | "ru"
    game_profiles: dict[str, UserGameProfile] = field(default_factory=dict)
    hardware_profile: HardwareProfile = field(default_factory=HardwareProfile)
    last_vod_path: str | None = None
    preset_history: list[dict] = field(default_factory=list)


class ProfileStore:
    """Manages loading & auto-saving user profiles cleanly outside `ui/`."""

    def __init__(
        self,
        games_path: Path = DEFAULT_GAMES_JSON,
        hw_presets_path: Path = DEFAULT_HW_PRESETS_JSON,
        state_path: Path = DEFAULT_USER_STATE_JSON,
    ) -> None:
        self.games_path = Path(games_path)
        self.hw_presets_path = Path(hw_presets_path)
        self.state_path = Path(state_path)
        self.games: dict[str, GamePreset] = load_game_presets(self.games_path)
        self.hw_presets: list[HardwareProfile] = load_hardware_presets(self.hw_presets_path)
        self.state: UserAppState = self._load_or_init()

    def _default_profile_for(self, game: GamePreset, dpi: float) -> UserGameProfile:
        tiers = [ZoomTier(t.label, t.zoom_factor, t.multiplier) for t in game.default_zoom_tiers]
        return UserGameProfile(
            game_id=game.id,
            dpi=dpi,
            sensitivity=game.default_sens,
            fov=game.default_fov,
            polling_hz=1000,
            mdv_coeff=game.default_mdv_coeff,
            zoom_tiers=tiers,
        )

    def _load_or_init(self) -> UserAppState:
        default_hw = deepcopy(self.hw_presets[0]) if self.hw_presets else HardwareProfile()
        state = UserAppState(
            active_game_id="call_of_duty" if "call_of_duty" in self.games else next(iter(self.games)),
            hardware_profile=default_hw,
        )

        if self.state_path.is_file():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    if raw.get("active_game_id") in self.games:
                        state.active_game_id = raw["active_game_id"]
                    state.use_true_dpi = bool(raw.get("use_true_dpi", True))
                    if raw.get("language") in ("en", "ru"):
                        state.language = str(raw["language"])
                    state.last_vod_path = raw.get("last_vod_path")
                    if isinstance(raw.get("preset_history"), list):
                        state.preset_history = [x for x in raw["preset_history"] if isinstance(x, dict)]
                    if "hardware_profile" in raw and isinstance(raw["hardware_profile"], dict):
                        state.hardware_profile = HardwareProfile.from_dict(raw["hardware_profile"])
                    for gid, pdata in raw.get("game_profiles", {}).items():
                        if gid in self.games and isinstance(pdata, dict):
                            state.game_profiles[gid] = UserGameProfile.from_dict(pdata)
            except (OSError, ValueError, TypeError, KeyError):
                pass

        # Ensure every known game has a profile
        base_dpi = state.hardware_profile.mouse.effective_dpi_x
        for gid, preset in self.games.items():
            if gid not in state.game_profiles:
                state.game_profiles[gid] = self._default_profile_for(preset, base_dpi)
                state.game_profiles[gid].polling_hz = state.hardware_profile.mouse.polling_hz

        return state

    def get_game_profile(self, game_id: str) -> UserGameProfile:
        if game_id not in self.state.game_profiles:
            preset = self.games[game_id]
            self.state.game_profiles[game_id] = self._default_profile_for(
                preset, self.state.hardware_profile.mouse.effective_dpi_x
            )
        return self.state.game_profiles[game_id]

    def effective_dpi_for_profile(self, profile: UserGameProfile) -> float:
        """Return calibrated True DPI if linked, else profile's manual DPI."""
        if self.state.use_true_dpi:
            return self.state.hardware_profile.mouse.effective_dpi_x
        return profile.dpi

    def save_snapshot(self, name: str, note: str = "") -> dict:
        """Save current active game + MW4 ADS settings + ergonomics as a rollbackable snapshot."""
        gid = self.state.active_game_id
        prof = self.get_game_profile(gid)
        hw = self.state.hardware_profile
        eff_dpi = self.effective_dpi_for_profile(prof)
        snap = {
            "id": uuid.uuid4().hex[:10],
            "name": name.strip() or f"Пресет {datetime.now().strftime('%d.%m %H:%M')}",
            "note": note.strip(),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "game_id": gid,
            "effective_dpi": round(eff_dpi, 1),
            "mouse_weight_class": hw.mouse_weight_class,
            "pad_surface_type": hw.pad_surface_type,
            "grip_type": hw.grip_type,
            "finger_layout": hw.finger_layout,
            "space_cm": hw.space_cm,
            "profile": prof.to_dict(),
        }
        self.state.preset_history.insert(0, snap)
        self.state.preset_history = self.state.preset_history[:30]
        self.save()
        return snap

    def restore_snapshot(self, snapshot_id: str) -> bool:
        """Restore a previously saved preset snapshot."""
        snap = next((s for s in self.state.preset_history if s.get("id") == snapshot_id), None)
        if not snap:
            return False
        gid = str(snap.get("game_id", self.state.active_game_id))
        if gid in self.games and isinstance(snap.get("profile"), dict):
            self.state.active_game_id = gid
            self.state.game_profiles[gid] = UserGameProfile.from_dict(snap["profile"])
        if snap.get("mouse_weight_class") in ("ultralight", "medium", "heavy"):
            self.state.hardware_profile.mouse_weight_class = snap["mouse_weight_class"]
        if snap.get("pad_surface_type") in ("speed_glass", "hybrid", "control"):
            self.state.hardware_profile.pad_surface_type = snap["pad_surface_type"]
        if snap.get("grip_type") in ("palm", "claw", "fingertip", "hybrid"):
            self.state.hardware_profile.grip_type = snap["grip_type"]
        if snap.get("finger_layout") in ("1-2-2", "1-3-1"):
            self.state.hardware_profile.finger_layout = snap["finger_layout"]
        if snap.get("space_cm"):
            self.state.hardware_profile.space_cm = float(snap["space_cm"])
        self.save()
        return True

    def delete_snapshot(self, snapshot_id: str) -> bool:
        before = len(self.state.preset_history)
        self.state.preset_history = [s for s in self.state.preset_history if s.get("id") != snapshot_id]
        if len(self.state.preset_history) != before:
            self.save()
            return True
        return False

    def save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "active_game_id": self.state.active_game_id,
            "use_true_dpi": self.state.use_true_dpi,
            "language": self.state.language,
            "last_vod_path": self.state.last_vod_path,
            "preset_history": self.state.preset_history,
            "hardware_profile": self.state.hardware_profile.to_dict(),
            "game_profiles": {
                gid: prof.to_dict() for gid, prof in self.state.game_profiles.items()
            },
        }
        self.state_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
