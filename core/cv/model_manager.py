"""ONNX model path resolution, CUDA/CPU provider selection, and one-time YOLO11n export."""

from __future__ import annotations

import shutil
from pathlib import Path

from core import paths

PROJECT_ROOT = paths.APP_DIR
MODELS_DIR = paths.MODELS_DIR
DEFAULT_YOLO_ONNX = paths.DEFAULT_YOLO_ONNX


_DLLS_PRELOADED = False


def preload_ort_dlls() -> None:
    """Safely preload ONNX Runtime GPU/CUDA DLLs once per process."""
    global _DLLS_PRELOADED
    if _DLLS_PRELOADED:
        return
    _DLLS_PRELOADED = True
    try:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
    except Exception:
        pass


def get_preferred_ort_providers() -> list[str]:
    """Return ONNX Runtime execution providers prioritizing CUDA with safe CPU fallback."""
    preload_ort_dlls()
    try:
        import onnxruntime as ort

        avail = ort.get_available_providers()
        providers: list[str] = []
        if "CUDAExecutionProvider" in avail:
            providers.append("CUDAExecutionProvider")
        providers.append("CPUExecutionProvider")
        return providers
    except ImportError:
        return ["CPUExecutionProvider"]


def resolve_model_path(custom_onnx_path: str | None = None) -> Path | None:
    """Resolve custom game ONNX model if present, else default `models/yolo11n.onnx`."""
    if custom_onnx_path:
        p = Path(custom_onnx_path)
        if p.is_file():
            return p
    if DEFAULT_YOLO_ONNX.is_file():
        return DEFAULT_YOLO_ONNX
    return None


def ensure_default_yolo11n_onnx(target_path: Path = DEFAULT_YOLO_ONNX, imgsz: int = 640) -> Path:
    """Download and export `yolo11n.onnx` (640x640) once into `models/` if missing.

    Uses `ultralytics` for one-time export. Once exported, runtime inference needs only `onnxruntime`.
    """
    target = Path(target_path)
    if target.is_file():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            "Для одноразового экспорта yolo11n.onnx установите ultralytics "
            "(pip install ultralytics) или укажите готовый .onnx файл в профиле игры."
        ) from exc

    model = YOLO("yolo11n.pt")
    exported = Path(
        model.export(
            format="onnx",
            imgsz=imgsz,
            simplify=True,
            dynamic=False,
            opset=12,
        )
    )
    if exported.resolve() != target.resolve():
        shutil.move(str(exported), str(target))
    return target
