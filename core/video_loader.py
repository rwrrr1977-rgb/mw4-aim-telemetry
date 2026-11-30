"""Module B: Passive VOD Loader, Metadata Prober, Preview Extractor & Text Config Parser.

100% offline and anti-cheat safe:
- Reads only user-selected local video files (MP4/MKV/MOV/AVI).
- Uses `ffprobe` when available on PATH for accurate codec & VFR detection,
  with a safe fallback to OpenCV (`cv2.VideoCapture`).
- Optional local text config parser reads only a static file on disk.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any


SUPPORTED_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".avi", ".webm")


@dataclass
class VideoMetadata:
    path: str
    filename: str
    file_size_mb: float
    width: int
    height: int
    fps: float
    avg_fps: float
    r_frame_rate: float
    duration_sec: float
    frame_count: int
    codec: str
    aspect_ratio: float
    aspect_label: str
    is_vfr: bool
    probe_source: str  # "ffprobe" | "opencv"
    warnings: list[str] = field(default_factory=list)

    @property
    def resolution_str(self) -> str:
        return f"{self.width}×{self.height}"

    @property
    def duration_str(self) -> str:
        total = max(0, int(round(self.duration_sec)))
        mins, secs = divmod(total, 60)
        hrs, mins = divmod(mins, 60)
        if hrs > 0:
            return f"{hrs:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"


@dataclass
class PreviewFrame:
    width: int
    height: int
    bytes_per_line: int
    rgb_bytes: bytes
    timestamp_sec: float


def _parse_fraction(value: str | None) -> float:
    if not value or value in ("0/0", "N/A"):
        return 0.0
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        try:
            return float(value)
        except ValueError:
            return 0.0


def _aspect_label(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "Unknown"
    ratio = width / height
    known = [
        (16 / 9, "16:9"),
        (16 / 10, "16:10"),
        (4 / 3, "4:3"),
        (21 / 9, "21:9"),
        (32 / 9, "32:9"),
        (5 / 4, "5:4"),
    ]
    for target, label in known:
        if abs(ratio - target) < 0.04:
            return label
    g = math.gcd(width, height)
    return f"{width // g}:{height // g}"


def _build_warnings(fps: float, width: int, height: int, is_vfr: bool, probe_source: str) -> list[str]:
    warnings: list[str] = []
    if is_vfr:
        warnings.append(
            "Обнаружен VFR (переменный FPS): угловая скорость между кадрами может плавать. "
            "Для максимальной точности в OBS/ShadowPlay рекомендуется CFR (постоянный FPS)."
        )
    if 0 < fps < 55.0:
        warnings.append(
            f"Низкая частота кадров ({fps:.1f} FPS): для точного разбора быстрых фликов "
            "рекомендуется запись в 60–120 FPS."
        )
    if height < 720:
        warnings.append(
            f"Низкое разрешение ({width}×{height}): мелкие цели на дальних дистанциях "
            "будут хуже детектироваться в Этапе 3."
        )
    if probe_source == "opencv":
        warnings.append(
            "ffprobe не найден в PATH — метаданные прочитаны через OpenCV (проверка VFR оценочная)."
        )
    return warnings


def _probe_with_ffprobe(path: Path) -> VideoMetadata | None:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None

    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        payload: dict[str, Any] = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None

    streams = payload.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not vstream:
        return None

    fmt = payload.get("format", {})
    width = int(vstream.get("width", 0) or 0)
    height = int(vstream.get("height", 0) or 0)
    r_fps = _parse_fraction(vstream.get("r_frame_rate"))
    avg_fps = _parse_fraction(vstream.get("avg_frame_rate"))
    fps = avg_fps if avg_fps > 0 else r_fps

    duration = float(vstream.get("duration") or fmt.get("duration") or 0.0)
    nb_frames_raw = vstream.get("nb_frames")
    if nb_frames_raw and str(nb_frames_raw).isdigit():
        frame_count = int(nb_frames_raw)
    else:
        frame_count = int(round(duration * fps)) if duration > 0 and fps > 0 else 0

    codec = str(vstream.get("codec_name", "unknown")).upper()
    is_vfr = False
    if r_fps > 0 and avg_fps > 0:
        rel_diff = abs(r_fps - avg_fps) / max(r_fps, avg_fps)
        # Distinguish genuine VFR from minor container rounding
        if rel_diff > 0.015:
            is_vfr = True

    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    aspect = round(width / height, 4) if width > 0 and height > 0 else 0.0
    warnings = _build_warnings(fps, width, height, is_vfr, "ffprobe")

    return VideoMetadata(
        path=str(path),
        filename=path.name,
        file_size_mb=size_mb,
        width=width,
        height=height,
        fps=round(fps, 3),
        avg_fps=round(avg_fps, 3),
        r_frame_rate=round(r_fps, 3),
        duration_sec=round(duration, 3),
        frame_count=frame_count,
        codec=codec,
        aspect_ratio=aspect,
        aspect_label=_aspect_label(width, height),
        is_vfr=is_vfr,
        probe_source="ffprobe",
        warnings=warnings,
    )


def _decode_fourcc(fourcc_int: int) -> str:
    if fourcc_int <= 0:
        return "UNKNOWN"
    chars = [chr((fourcc_int >> (8 * i)) & 0xFF) for i in range(4)]
    text = "".join(c if 32 <= ord(c) < 127 else "" for c in chars).strip()
    return text.upper() if text else "UNKNOWN"


def _estimate_vfr_opencv(cap: Any, reported_fps: float, sample_frames: int = 24) -> bool:
    """Lightweight heuristic VFR check via frame timestamp deltas in OpenCV."""
    if reported_fps <= 0:
        return False
    expected_dt = 1000.0 / reported_fps
    timestamps: list[float] = []
    for _ in range(sample_frames):
        ok = cap.grab()
        if not ok:
            break
        ts = float(cap.get(0))  # cv2.CAP_PROP_POS_MSEC == 0
        if ts > 0:
            timestamps.append(ts)
    if len(timestamps) < 8:
        return False
    deltas = [timestamps[i] - timestamps[i - 1] for i in range(1, len(timestamps)) if timestamps[i] > timestamps[i - 1]]
    if len(deltas) < 6:
        return False
    deviations = [abs(dt - expected_dt) / expected_dt for dt in deltas]
    # If more than 25% of sampled frames deviate >12% from nominal frame interval, flag VFR
    bad_count = sum(1 for d in deviations if d > 0.12)
    return (bad_count / len(deviations)) > 0.25


def _probe_with_opencv(path: Path) -> VideoMetadata:
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Не удалось открыть видеофайл: {path.name}")
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fourcc_int = int(cap.get(cv2.CAP_PROP_FOURCC) or 0)
        codec = _decode_fourcc(fourcc_int)
        duration = (frame_count / fps) if (fps > 0 and frame_count > 0) else 0.0
        is_vfr = _estimate_vfr_opencv(cap, fps)
    finally:
        cap.release()

    if width <= 0 or height <= 0:
        raise ValueError(f"Файл не содержит корректного видеопотока: {path.name}")

    size_mb = round(path.stat().st_size / (1024 * 1024), 2)
    aspect = round(width / height, 4)
    warnings = _build_warnings(fps, width, height, is_vfr, "opencv")

    return VideoMetadata(
        path=str(path),
        filename=path.name,
        file_size_mb=size_mb,
        width=width,
        height=height,
        fps=round(fps, 3),
        avg_fps=round(fps, 3),
        r_frame_rate=round(fps, 3),
        duration_sec=round(duration, 3),
        frame_count=frame_count,
        codec=codec,
        aspect_ratio=aspect,
        aspect_label=_aspect_label(width, height),
        is_vfr=is_vfr,
        probe_source="opencv",
        warnings=warnings,
    )


def probe_video(video_path: str | Path) -> VideoMetadata:
    """Extract metadata from a local video file (ffprobe first, OpenCV fallback)."""
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"Видеофайл не найден: {path}")

    meta = _probe_with_ffprobe(path)
    if meta is not None and meta.width > 0 and meta.height > 0:
        return meta
    return _probe_with_opencv(path)


def extract_preview_frame(
    video_path: str | Path,
    target_width: int = 720,
    position_ratio: float = 0.15,
) -> PreviewFrame | None:
    """Read a single preview frame as RGB bytes (no Qt dependency in core/)."""
    import cv2

    path = Path(video_path)
    if not path.is_file():
        return None

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None
    try:
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        target_idx = int(total_frames * position_ratio) if total_frames > 10 else 0
        if target_idx > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
        ok, frame_bgr = cap.read()
        if not ok or frame_bgr is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame_bgr = cap.read()
            target_idx = 0
        if not ok or frame_bgr is None:
            return None

        h, w = frame_bgr.shape[:2]
        if target_width > 0 and w > target_width:
            scale = target_width / float(w)
            new_w = target_width
            new_h = max(1, int(round(h * scale)))
            frame_bgr = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
            h, w = frame_bgr.shape[:2]

        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        ts_sec = round(target_idx / fps, 2) if fps > 0 else 0.0
        return PreviewFrame(
            width=w,
            height=h,
            bytes_per_line=w * 3,
            rgb_bytes=frame_rgb.tobytes(),
            timestamp_sec=ts_sec,
        )
    finally:
        cap.release()


def render_episode_frame(
    video_path: str | Path,
    timestamp_sec: float,
    error_x_deg: list[float],
    error_y_deg: list[float],
    sample_idx: int,
    vfov_deg: float = 88.5,
    target_width: int = 640,
) -> PreviewFrame | None:
    """Seek to an episode timestamp and draw crosshair, target reticle, and aim trail."""
    import cv2
    from core.math_engine import degrees_to_pixels

    path = Path(video_path)
    if not path.is_file():
        return None

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, timestamp_sec * 1000.0))
        ok, frame_bgr = cap.read()
        if not ok or frame_bgr is None:
            return None

        h, w = frame_bgr.shape[:2]
        if target_width > 0 and w > target_width:
            scale = target_width / float(w)
            new_w = target_width
            new_h = max(1, int(round(h * scale)))
            frame_bgr = cv2.resize(frame_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
            h, w = frame_bgr.shape[:2]

        cx, cy = w // 2, h // 2
        # Crosshair center reticle (muted cyan)
        cv2.line(frame_bgr, (cx - 14, cy), (cx + 14, cy), (220, 200, 120), 1, cv2.LINE_AA)
        cv2.line(frame_bgr, (cx, cy - 14), (cx, cy + 14), (220, 200, 120), 1, cv2.LINE_AA)
        cv2.circle(frame_bgr, (cx, cy), 3, (235, 220, 140), -1, cv2.LINE_AA)

        # Convert error degrees to screen pixels around center and draw trajectory trail
        n = min(len(error_x_deg), len(error_y_deg))
        if n > 0:
            idx = max(0, min(sample_idx, n - 1))
            pts: list[tuple[int, int]] = []
            for i in range(idx + 1):
                px = int(round(cx + degrees_to_pixels(error_x_deg[i], h, vfov_deg)))
                py = int(round(cy + degrees_to_pixels(error_y_deg[i], h, vfov_deg)))
                pts.append((px, py))

            for i in range(1, len(pts)):
                cv2.line(frame_bgr, pts[i - 1], pts[i], (100, 180, 255), 2, cv2.LINE_AA)

            tx, ty = pts[-1]
            # Target box & aim error vector
            cv2.line(frame_bgr, (cx, cy), (tx, ty), (90, 150, 240), 1, cv2.LINE_AA)
            box_r = max(12, int(h * 0.055))
            cv2.rectangle(frame_bgr, (tx - box_r, ty - int(box_r * 1.4)), (tx + box_r, ty + int(box_r * 1.4)), (80, 210, 130), 2)
            cv2.circle(frame_bgr, (tx, ty), 4, (80, 210, 130), -1, cv2.LINE_AA)

        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        return PreviewFrame(
            width=w,
            height=h,
            bytes_per_line=w * 3,
            rgb_bytes=frame_rgb.tobytes(),
            timestamp_sec=round(timestamp_sec, 3),
        )
    finally:
        cap.release()


def parse_text_config(config_path: str | Path, game_id: str) -> dict[str, float]:
    """Passively parse sensitivity & FOV from a local text config file.

    Never accesses running processes or game memory — strictly reads a plain file.
    """
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"Файл конфига не найден: {path}")
    text = path.read_text(encoding="utf-8", errors="ignore")
    extracted: dict[str, float] = {}

    patterns_by_game: dict[str, list[tuple[str, str]]] = {
        "call_of_duty": [
            ("sensitivity", r'MouseHorizontalSens[^0-9.-]*([0-9]+(?:\.[0-9]+)?)'),
            ("fov", r'FOV[^0-9.-]*([0-9]+(?:\.[0-9]+)?)'),
            ("mdv_coeff", r'AdsMouseSensitivityMonitorDistanceCoeff[^0-9.-]*([0-9]+(?:\.[0-9]+)?)'),
        ],
        "cs2": [
            ("sensitivity", r'(?:^|\s)sensitivity\s+"?([0-9]+(?:\.[0-9]+)?)"?'),
            ("zoom_mult", r'zoom_sensitivity_ratio(?:_mouse)?\s+"?([0-9]+(?:\.[0-9]+)?)"?'),
        ],
        "battlefield": [
            ("sensitivity", r'GstInput\.MouseSensitivity\s+([0-9]+(?:\.[0-9]+)?)'),
            ("fov", r'GstRender\.FieldOfViewVertical\s+([0-9]+(?:\.[0-9]+)?)'),
            ("mdv_coeff", r'GstInput\.UniformSoldierAimingCoefficient\s+([0-9]+(?:\.[0-9]+)?)'),
        ],
    }

    rules = patterns_by_game.get(
        game_id,
        [
            ("sensitivity", r'(?:mouse)?sensitivity[^0-9.-]*([0-9]+(?:\.[0-9]+)?)'),
            ("fov", r'(?:fieldofview|fov)[^0-9.-]*([0-9]+(?:\.[0-9]+)?)'),
        ],
    )
    for key, pattern in rules:
        m = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if m:
            try:
                val = float(m.group(1))
                if val > 0:
                    extracted[key] = val
            except ValueError:
                pass
    return extracted
