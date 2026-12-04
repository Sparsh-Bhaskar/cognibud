"""NanoDet-Plus-m (COCO, 416×416) object detector via OpenCV DNN — used to spot phones.

Model: OpenCV Zoo ``object_detection_nanodet_2022nov.onnx`` (Apache-2.0, ~3.8 MB).
Decoding follows the reference implementation in opencv_zoo/models/object_detection_nanodet.
Runs on CPU; on the Jetson Nano it is invoked about once per second from a
background thread so it never slows the face pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np

MODEL_FILE = "object_detection_nanodet_2022nov.onnx"
COCO_CELL_PHONE = 67
COCO_PERSON = 0
COCO_BOOK = 73


@dataclass(frozen=True)
class Detection:
    class_id: int
    score: float
    box: Tuple[float, float, float, float]  # x1, y1, x2, y2 in source-image pixels


class NanoDet:
    strides = (8, 16, 32, 64)
    size = 416
    reg_max = 7

    def __init__(self, model_path: Path, score_threshold: float = 0.35, iou_threshold: float = 0.6) -> None:
        self.net = cv2.dnn.readNet(str(model_path))
        self.score_threshold = score_threshold
        self.iou_threshold = iou_threshold
        self.mean = np.array([103.53, 116.28, 123.675], dtype=np.float32).reshape(1, 1, 3)
        self.std = np.array([57.375, 57.12, 58.395], dtype=np.float32).reshape(1, 1, 3)
        self.project = np.arange(self.reg_max + 1, dtype=np.float32)
        self.anchors = []
        for s in self.strides:
            n = self.size // s
            xv, yv = np.meshgrid(np.arange(n) * s, np.arange(n) * s)
            self.anchors.append(np.column_stack((xv.flatten() + 0.5 * (s - 1), yv.flatten() + 0.5 * (s - 1))))

    def _letterbox(self, img: np.ndarray) -> Tuple[np.ndarray, float, int, int]:
        h, w = img.shape[:2]
        scale = self.size / max(h, w)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((self.size, self.size, 3), dtype=np.uint8)
        top, left = (self.size - nh) // 2, (self.size - nw) // 2
        canvas[top : top + nh, left : left + nw] = resized
        return canvas, scale, left, top

    def detect(self, bgr: np.ndarray) -> List[Detection]:
        canvas, scale, left, top = self._letterbox(bgr)
        x = (canvas.astype(np.float32) - self.mean) / self.std
        self.net.setInput(cv2.dnn.blobFromImage(x))
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        # Pair outputs by shape (the output order differs between OpenCV engines):
        # class scores have 80 channels, box distributions 4*(reg_max+1).
        cls_by_n = {o.reshape(-1, o.shape[-1]).shape[0]: o for o in outs if o.shape[-1] == 80}
        reg_by_n = {o.reshape(-1, o.shape[-1]).shape[0]: o for o in outs if o.shape[-1] == 4 * (self.reg_max + 1)}
        boxes, scores = [], []
        for stride, anchors in zip(self.strides, self.anchors):
            n = anchors.shape[0]
            if n not in cls_by_n or n not in reg_by_n:
                continue  # this model has no output level for this stride
            cls, reg = cls_by_n[n], reg_by_n[n]
            cls = cls.reshape(-1, cls.shape[-1])
            reg = reg.reshape(-1, self.reg_max + 1)
            e = np.exp(reg - reg.max(axis=1, keepdims=True))
            dist = (e / e.sum(axis=1, keepdims=True)) @ self.project
            dist = dist.reshape(-1, 4) * stride
            x1 = np.clip(anchors[:, 0] - dist[:, 0], 0, self.size)
            y1 = np.clip(anchors[:, 1] - dist[:, 1], 0, self.size)
            x2 = np.clip(anchors[:, 0] + dist[:, 2], 0, self.size)
            y2 = np.clip(anchors[:, 1] + dist[:, 3], 0, self.size)
            boxes.append(np.column_stack([x1, y1, x2, y2]))
            scores.append(cls)
        b = np.concatenate(boxes)
        s = np.concatenate(scores)
        class_ids = s.argmax(axis=1)
        conf = s.max(axis=1)
        keep = conf >= self.score_threshold
        if not keep.any():
            return []
        b, conf, class_ids = b[keep], conf[keep], class_ids[keep]
        wh = b.copy()
        wh[:, 2:] -= wh[:, :2]
        idx = cv2.dnn.NMSBoxesBatched(wh.tolist(), conf.tolist(), class_ids.tolist(), self.score_threshold, self.iou_threshold)
        out = []
        for i in np.array(idx).flatten():
            x1, y1, x2, y2 = b[i]
            out.append(Detection(
                int(class_ids[i]), float(conf[i]),
                ((x1 - left) / scale, (y1 - top) / scale, (x2 - left) / scale, (y2 - top) / scale),
            ))
        return out
