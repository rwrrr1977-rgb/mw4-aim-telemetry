"""ONNX Runtime target detector (`person` class) + lightweight IoU/linear tracker.

- Uses `onnxruntime-gpu` (`CUDAExecutionProvider`) with automatic fallback to `CPUExecutionProvider`.
- Supports custom `.onnx` model paths per game profile, or default `models/yolo11n.onnx`.
- Filters detections by confidence, bounding box size, and excludes self-weapon viewmodel zone.
- For high-FPS clips (>=100 FPS), supports running ONNX every 2nd frame and predicting
  intermediate positions via `SimpleTargetTracker` with stable `track_id`s.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import cv2
import numpy as np

from core.cv.model_manager import get_preferred_ort_providers, resolve_model_path


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    class_id: int = 0
    track_id: int = -1

    @property
    def cx(self) -> float:
        return 0.5 * (self.x1 + self.x2)

    @property
    def cy(self) -> float:
        # Aim point slightly above geometric bbox center (upper chest / head area)
        return self.y1 + 0.38 * (self.y2 - self.y1)

    @property
    def width(self) -> float:
        return max(1.0, self.x2 - self.x1)

    @property
    def height(self) -> float:
        return max(1.0, self.y2 - self.y1)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)


class TargetDetectorProtocol(Protocol):
    active_backend: str

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _is_in_weapon_zone(det: Detection, frame_w: int, frame_h: int) -> bool:
    """Reject false positives overlapping the player's own weapon/hands in bottom-right."""
    cx, cy = det.cx, det.cy
    if cx > frame_w * 0.62 and cy > frame_h * 0.60:
        return True
    # Reject huge foreground occlusion boxes (>55% of frame width or >85% height)
    if det.width > frame_w * 0.55 or det.height > frame_h * 0.85:
        return True
    return False


class OnnxPersonDetector:
    """YOLOv8 / YOLO11 ONNX Runtime detector for class `person` (class_id == 0)."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        conf_threshold: float = 0.35,
        iou_threshold: float = 0.45,
        input_size: int = 640,
        min_box_px: int = 14,
    ) -> None:
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.input_size = input_size
        self.min_box_px = min_box_px
        self.active_backend = "None"
        self.model_path: Path | None = resolve_model_path(str(model_path) if model_path else None)
        self._session = None
        self._input_name: str = ""

        if self.model_path is not None:
            self._init_session(self.model_path)

    def _init_session(self, path: Path) -> None:
        import onnxruntime as ort

        providers = get_preferred_ort_providers()
        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        # Try CUDA first if listed, gracefully fallback to CPU if CUDA/cuDNN DLLs are missing
        if "CUDAExecutionProvider" in providers:
            try:
                sess = ort.InferenceSession(str(path), sess_options=sess_opts, providers=providers)
                active = sess.get_providers()
                self._session = sess
                self.active_backend = "CUDA" if "CUDAExecutionProvider" in active else "CPU"
            except Exception:
                self._session = ort.InferenceSession(
                    str(path), sess_options=sess_opts, providers=["CPUExecutionProvider"]
                )
                self.active_backend = "CPU"
        else:
            self._session = ort.InferenceSession(
                str(path), sess_options=sess_opts, providers=["CPUExecutionProvider"]
            )
            self.active_backend = "CPU"

        self._input_name = self._session.get_inputs()[0].name

    @property
    def is_ready(self) -> bool:
        return self._session is not None

    def _letterbox(self, frame_bgr: np.ndarray) -> tuple[np.ndarray, float, float, float]:
        h, w = frame_bgr.shape[:2]
        size = self.input_size
        scale = min(size / w, size / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        pad_x = (size - nw) / 2.0
        pad_y = (size - nh) / 2.0
        canvas = np.full((size, size, 3), 114, dtype=np.uint8)
        top, left = int(round(pad_y)), int(round(pad_x))
        canvas[top : top + nh, left : left + nw] = resized
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.transpose(rgb, (2, 0, 1))[np.newaxis, ...]
        return np.ascontiguousarray(blob), scale, pad_x, pad_y

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        if self._session is None:
            return []
        h, w = frame_bgr.shape[:2]
        blob, scale, pad_x, pad_y = self._letterbox(frame_bgr)
        outputs = self._session.run(None, {self._input_name: blob})
        raw = outputs[0]
        if raw.ndim == 3:
            raw = raw[0]
        # YOLO11/v8 standard export shape is (4 + num_classes, num_anchors) -> transpose to (N, C)
        if raw.shape[0] < raw.shape[1] and raw.shape[0] <= 128:
            raw = raw.T

        if raw.shape[1] < 5:
            return []

        # Class 0 = person in COCO
        person_scores = raw[:, 4]
        keep = person_scores >= self.conf_threshold
        if not np.any(keep):
            return []

        filt = raw[keep]
        scores = person_scores[keep]

        # xywh -> xyxy in original frame coords
        cx = (filt[:, 0] - pad_x) / scale
        cy = (filt[:, 1] - pad_y) / scale
        bw = filt[:, 2] / scale
        bh = filt[:, 3] / scale

        x1 = np.clip(cx - bw * 0.5, 0, w)
        y1 = np.clip(cy - bh * 0.5, 0, h)
        x2 = np.clip(cx + bw * 0.5, 0, w)
        y2 = np.clip(cy + bh * 0.5, 0, h)

        boxes_xywh = [[float(x1[i]), float(y1[i]), float(x2[i] - x1[i]), float(y2[i] - y1[i])] for i in range(len(scores))]
        indices = cv2.dnn.NMSBoxes(boxes_xywh, scores.tolist(), self.conf_threshold, self.iou_threshold)
        if len(indices) == 0:
            return []

        results: list[Detection] = []
        for idx in np.array(indices).reshape(-1):
            det = Detection(
                x1=float(x1[idx]),
                y1=float(y1[idx]),
                x2=float(x2[idx]),
                y2=float(y2[idx]),
                confidence=float(scores[idx]),
                class_id=0,
            )
            if det.width < self.min_box_px or det.height < self.min_box_px:
                continue
            if _is_in_weapon_zone(det, w, h):
                continue
            results.append(det)
        return results


@dataclass
class _TrackState:
    track_id: int
    det: Detection
    vx: float = 0.0
    vy: float = 0.0
    missed_frames: int = 0


class SimpleTargetTracker:
    """Lightweight IoU + linear-velocity tracker for stable `track_id`s & intermediate frame prediction."""

    def __init__(self, iou_threshold: float = 0.25, max_missed: int = 4) -> None:
        self.iou_threshold = iou_threshold
        self.max_missed = max_missed
        self._tracks: dict[int, _TrackState] = {}
        self._next_id: int = 1

    def reset(self) -> None:
        self._tracks.clear()
        self._next_id = 1

    def predict(self, camera_dx_px: float = 0.0, camera_dy_px: float = 0.0) -> list[Detection]:
        """Predict target positions on skipped frames (e.g., every 2nd frame on >=100 FPS clips)."""
        predicted: list[Detection] = []
        stale: list[int] = []
        for tid, st in self._tracks.items():
            st.missed_frames += 1
            if st.missed_frames > self.max_missed:
                stale.append(tid)
                continue
            # Target shifts opposite to camera pan + its own linear velocity
            shift_x = st.vx - camera_dx_px
            shift_y = st.vy - camera_dy_px
            d = st.det
            new_det = Detection(
                x1=d.x1 + shift_x,
                y1=d.y1 + shift_y,
                x2=d.x2 + shift_x,
                y2=d.y2 + shift_y,
                confidence=d.confidence * 0.95,
                class_id=d.class_id,
                track_id=tid,
            )
            st.det = new_det
            predicted.append(new_det)
        for tid in stale:
            del self._tracks[tid]
        return predicted

    def update(self, detections: Sequence[Detection]) -> list[Detection]:
        """Match fresh detections to active tracks by IoU and assign stable `track_id`s."""
        unmatched_dets = list(detections)
        matched_tids: set[int] = set()
        output: list[Detection] = []

        # Greedy best-IoU matching
        pairs: list[tuple[float, int, int]] = []
        for tid, st in self._tracks.items():
            for di, det in enumerate(unmatched_dets):
                score = _iou(st.det.bbox, det.bbox)
                if score >= self.iou_threshold:
                    pairs.append((score, tid, di))
        pairs.sort(key=lambda x: x[0], reverse=True)

        used_dets: set[int] = set()
        for _, tid, di in pairs:
            if tid in matched_tids or di in used_dets:
                continue
            matched_tids.add(tid)
            used_dets.add(di)
            st = self._tracks[tid]
            det = unmatched_dets[di]
            det.track_id = tid
            st.vx = 0.5 * st.vx + 0.5 * (det.cx - st.det.cx)
            st.vy = 0.5 * st.vy + 0.5 * (det.cy - st.det.cy)
            st.det = det
            st.missed_frames = 0
            output.append(det)

        # Age unmatched tracks
        stale: list[int] = []
        for tid, st in self._tracks.items():
            if tid not in matched_tids:
                st.missed_frames += 1
                if st.missed_frames > self.max_missed:
                    stale.append(tid)
        for tid in stale:
            del self._tracks[tid]

        # Spawn new tracks for unmatched detections
        for di, det in enumerate(unmatched_dets):
            if di not in used_dets:
                tid = self._next_id
                self._next_id += 1
                det.track_id = tid
                self._tracks[tid] = _TrackState(track_id=tid, det=det)
                output.append(det)

        return output
