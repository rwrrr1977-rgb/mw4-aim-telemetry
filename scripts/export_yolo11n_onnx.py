"""One-time helper script to download and export `models/yolo11n.onnx` (640x640)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.cv.model_manager import DEFAULT_YOLO_ONNX, ensure_default_yolo11n_onnx


def main() -> int:
    print(f"Checking / exporting YOLO11n ONNX model -> {DEFAULT_YOLO_ONNX}")
    out = ensure_default_yolo11n_onnx(DEFAULT_YOLO_ONNX, imgsz=640)
    print(f"Ready: {out} ({out.stat().st_size / (1024 * 1024):.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
