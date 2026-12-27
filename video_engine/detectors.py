"""Modern CPU detectors for "what is in this frame", used to keep overlays off people and things.

* YuNet (OpenCV zoo, MIT): faces at any angle, small or large, in poor light - far better than Haar cascades.
* NanoDet-Plus (OpenCV zoo, Apache 2.0): COCO objects - people (any pose, from behind, seated), screens,
  laptops, phones, books, cars...

Both models ship in ``assets/models`` and run through OpenCV's DNN module. If a model is missing or OpenCV is
too old, the functions return nothing and callers fall back to the Haar/HOG detectors.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).resolve().parent.parent / "assets" / "models"
YUNET = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
NANODET = MODELS_DIR / "object_detection_nanodet_2022nov.onnx"

# COCO ids that matter for overlays. People are fully "occupied"; these objects carry information or are the
# subject of the shot (a laptop screen, a TV, a document) and are avoided too.
PERSON = 0
INFO_OBJECTS = {
    2: "car", 5: "bus", 7: "truck", 56: "chair", 57: "couch", 60: "dining table", 62: "tv", 63: "laptop",
    64: "mouse", 66: "keyboard", 67: "cell phone", 73: "book", 74: "clock", 39: "bottle", 41: "cup",
}

_lock = threading.Lock()
_face_net = None
_obj_net = None
_anchors: list[np.ndarray] | None = None
_STRIDES = (8, 16, 32, 64)
_SIZE = 416
_REG_MAX = 7


def available() -> bool:
    try:
        import cv2

        return YUNET.is_file() and NANODET.is_file() and hasattr(cv2, "FaceDetectorYN")
    except ImportError:
        return False


def faces(bgr: np.ndarray, score: float = 0.55) -> list[tuple[float, float, float, float]]:
    """Normalised (x0, y0, x1, y1) face boxes."""
    global _face_net
    if not YUNET.is_file():
        return []
    import cv2

    h, w = bgr.shape[:2]
    try:
        with _lock:
            if _face_net is None:
                _face_net = cv2.FaceDetectorYN.create(str(YUNET), "", (w, h), score, 0.3, 5000)
            _face_net.setInputSize((w, h))
            _face_net.setScoreThreshold(score)
            _, dets = _face_net.detect(bgr)
    except Exception as exc:  # noqa: BLE001
        logger.debug("YuNet failed: %s", exc)
        return []
    out = []
    for d in (dets if dets is not None else []):
        x, y, bw, bh = (float(v) for v in d[:4])
        out.append((max(0.0, x / w), max(0.0, y / h), min(1.0, (x + bw) / w), min(1.0, (y + bh) / h)))
    return out


def _anchor_grid() -> list[np.ndarray]:
    global _anchors
    if _anchors is None:
        _anchors = []
        for s in _STRIDES:
            n = int(_SIZE / s)
            xv, yv = np.meshgrid(np.arange(n) * s, np.arange(n) * s)
            _anchors.append(np.column_stack((xv.flatten() + 0.5 * (s - 1), yv.flatten() + 0.5 * (s - 1))))
    return _anchors


def objects(bgr: np.ndarray, score: float = 0.38) -> list[tuple[float, float, float, float, int, float]]:
    """Normalised (x0, y0, x1, y1, coco_id, confidence) for people and information-carrying objects."""
    global _obj_net
    if not NANODET.is_file():
        return []
    import cv2

    h, w = bgr.shape[:2]
    k = _SIZE / max(w, h)  # letterbox: keep the shape, pad to 416 x 416
    nw, nh = int(round(w * k)), int(round(h * k))
    canvas = np.zeros((_SIZE, _SIZE, 3), np.uint8)
    ox, oy = (_SIZE - nw) // 2, (_SIZE - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    img = (canvas.astype(np.float32) - np.array([103.53, 116.28, 123.675], np.float32)) / np.array(
        [57.375, 57.12, 58.395], np.float32)
    try:
        with _lock:
            if _obj_net is None:
                _obj_net = cv2.dnn.readNet(str(NANODET))
            _obj_net.setInput(cv2.dnn.blobFromImage(img))
            outs = _obj_net.forward(_obj_net.getUnconnectedOutLayersNames())
    except Exception as exc:  # noqa: BLE001
        logger.debug("NanoDet failed: %s", exc)
        return []
    project = np.arange(_REG_MAX + 1)
    boxes, scores = [], []
    for stride, cls, reg, anchors in zip(_STRIDES, outs[::2], outs[1::2], _anchor_grid()):
        cls = cls.squeeze(0) if cls.ndim == 3 else cls
        reg = reg.squeeze(0) if reg.ndim == 3 else reg
        e = np.exp(reg.reshape(-1, _REG_MAX + 1))
        dist = (e / e.sum(axis=1, keepdims=True)) @ project
        dist = dist.reshape(-1, 4) * stride
        x1, y1 = anchors[:, 0] - dist[:, 0], anchors[:, 1] - dist[:, 1]
        x2, y2 = anchors[:, 0] + dist[:, 2], anchors[:, 1] + dist[:, 3]
        boxes.append(np.clip(np.column_stack([x1, y1, x2, y2]), 0, _SIZE))
        scores.append(cls)
    b = np.concatenate(boxes)
    sc = np.concatenate(scores)
    cid = sc.argmax(axis=1)
    conf = sc.max(axis=1)
    keep = (conf >= score) & np.isin(cid, [PERSON, *INFO_OBJECTS])
    if not keep.any():
        return []
    b, cid, conf = b[keep], cid[keep], conf[keep]
    wh = b.copy()
    wh[:, 2:] -= wh[:, :2]
    idx = cv2.dnn.NMSBoxes(wh.tolist(), conf.tolist(), score, 0.5)
    out = []
    for i in np.array(idx).flatten():
        x0, y0, x1, y1 = b[i]
        out.append((max(0.0, (x0 - ox) / nw), max(0.0, (y0 - oy) / nh), min(1.0, (x1 - ox) / nw),
                    min(1.0, (y1 - oy) / nh), int(cid[i]), float(conf[i])))
    return out


__all__ = ["INFO_OBJECTS", "PERSON", "available", "faces", "objects"]
