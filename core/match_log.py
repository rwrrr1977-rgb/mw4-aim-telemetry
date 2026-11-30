"""Lightweight local Match Log (`data/match_log.json`) for MW4 / Warzone sessions.

Links manual in-game match history notes (match label, weapon/mode, active MW4
sensitivity snapshot, overshoot/undershoot & ADS phase tags, optional local VOD
clip path) to 1-click Quick Scan analysis — 100% offline, no game memory reading
or network calls.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from core import paths

DEFAULT_MATCH_LOG_JSON = paths.DATA_DIR / "match_log.json"


@dataclass
class MatchLogEntry:
    id: str
    title: str
    played_at: str
    mode_weapon: str = ""
    preset_summary: str = ""
    tags: list[str] = field(default_factory=list)  # e.g. ["overshoot", "ads_in", "ads_hold"]
    notes: str = ""
    video_path: str | None = None
    last_scan_summary: str = ""
    profile_snapshot: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatchLogEntry":
        raw_tags = data.get("tags", [])
        tags = [str(t) for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, list) else []
        snap = data.get("profile_snapshot", {})
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            title=str(data.get("title") or "MW4 Match"),
            played_at=str(data.get("played_at") or datetime.now().strftime("%Y-%m-%d %H:%M")),
            mode_weapon=str(data.get("mode_weapon") or ""),
            preset_summary=str(data.get("preset_summary") or ""),
            tags=tags,
            notes=str(data.get("notes") or ""),
            video_path=str(data["video_path"]) if data.get("video_path") else None,
            last_scan_summary=str(data.get("last_scan_summary") or ""),
            profile_snapshot=snap if isinstance(snap, dict) else {},
        )


class MatchLogStore:
    """Pure-Python JSON store for local match log entries."""

    def __init__(self, log_path: Path = DEFAULT_MATCH_LOG_JSON) -> None:
        self.log_path = Path(log_path)
        self.entries: list[MatchLogEntry] = self._load()

    def _load(self) -> list[MatchLogEntry]:
        if not self.log_path.is_file():
            return []
        try:
            raw = json.loads(self.log_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [MatchLogEntry.from_dict(x) for x in raw if isinstance(x, dict)]
        except (OSError, ValueError, TypeError):
            pass
        return []

    def save(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [e.to_dict() for e in self.entries[:100]]
        self.log_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_dicts(self) -> list[dict[str, Any]]:
        out = []
        for e in self.entries:
            d = e.to_dict()
            d["has_video"] = bool(e.video_path and Path(e.video_path).is_file())
            d["video_name"] = Path(e.video_path).name if e.video_path else ""
            out.append(d)
        return out

    def add_entry(
        self,
        title: str,
        mode_weapon: str,
        preset_summary: str,
        tags: list[str],
        notes: str,
        video_path: str | None = None,
        profile_snapshot: dict[str, Any] | None = None,
        played_at: str | None = None,
    ) -> MatchLogEntry:
        entry = MatchLogEntry(
            id=uuid.uuid4().hex[:10],
            title=title.strip() or f"Match {datetime.now().strftime('%d.%m %H:%M')}",
            played_at=(played_at or "").strip() or datetime.now().strftime("%Y-%m-%d %H:%M"),
            mode_weapon=mode_weapon.strip(),
            preset_summary=preset_summary.strip(),
            tags=[str(t) for t in tags if t],
            notes=notes.strip(),
            video_path=video_path.strip() if video_path and video_path.strip() else None,
            profile_snapshot=profile_snapshot or {},
        )
        self.entries.insert(0, entry)
        self.entries = self.entries[:100]
        self.save()
        return entry

    def get_entry(self, entry_id: str) -> MatchLogEntry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    def attach_video(self, entry_id: str, video_path: str) -> MatchLogEntry | None:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        entry.video_path = video_path
        self.save()
        return entry

    def update_scan_summary(self, entry_id: str, summary: str) -> None:
        entry = self.get_entry(entry_id)
        if entry is not None:
            entry.last_scan_summary = summary
            self.save()

    def delete_entry(self, entry_id: str) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.id != entry_id]
        if len(self.entries) != before:
            self.save()
            return True
        return False
