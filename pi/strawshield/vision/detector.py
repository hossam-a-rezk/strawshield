"""Leaf disease detection with YOLOv8 (Ultralytics), plus a mock used by the simulator."""
from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


@dataclass
class Detection:
    label: str
    confidence: float
    box: tuple[float, float, float, float]   # x1, y1, x2, y2 (pixels)
    center: tuple[float, float]               # Xc, Yc
    status: str                               # infected | healthy | other

    def to_dict(self) -> dict:
        d = asdict(self)
        d["confidence"] = round(self.confidence, 3)
        d["box"] = [round(v, 1) for v in self.box]
        d["center"] = [round(v, 1) for v in self.center]
        return d


class BaseDetector:
    name = "base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.confidence = float(cfg.get("confidence", 0.45))
        self.targets = {norm(c) for c in cfg.get("target_classes", [])}
        self.healthy = {norm(c) for c in cfg.get("healthy_classes", [])}
        self.class_names: list[str] = []
        self.last_ms = 0.0

    def classify(self, label: str) -> str:
        n = norm(label)
        if n in self.targets:
            return "infected"
        if n in self.healthy:
            return "healthy"
        return "other"

    def make(self, label: str, conf: float, box) -> Detection:
        x1, y1, x2, y2 = (float(v) for v in box)
        return Detection(label=label, confidence=float(conf), box=(x1, y1, x2, y2),
                         center=((x1 + x2) / 2.0, (y1 + y2) / 2.0), status=self.classify(label))

    def detect(self, frame) -> list[Detection]:
        t0 = time.perf_counter()
        dets = self._detect(frame)
        self.last_ms = (time.perf_counter() - t0) * 1000.0
        return dets

    def _detect(self, frame) -> list[Detection]:
        raise NotImplementedError

    def status(self) -> dict:
        return {"backend": self.name, "confidence": self.confidence,
                "classes": self.class_names, "target_classes": sorted(self.cfg.get("target_classes", [])),
                "targets_in_model": [c for c in self.class_names if norm(c) in self.targets]}


class YoloDetector(BaseDetector):
    name = "yolo"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        from ultralytics import YOLO

        model_path = cfg["model"]
        if not Path(model_path).exists():
            raise FileNotFoundError(model_path)
        self.model = YOLO(model_path)
        names = self.model.names
        self.class_names = [names[i] for i in sorted(names)] if isinstance(names, dict) else list(names)
        self.model_file = Path(model_path).name
        matched = [c for c in self.class_names if norm(c) in self.targets]
        if not matched:
            log.warning("Model %s has none of the target classes %s. It will not trigger cuts. "
                        "Train/replace with the strawberry disease model (best.pt).",
                        self.model_file, cfg.get("target_classes"))
        log.info("YOLO model %s loaded (%d classes)", self.model_file, len(self.class_names))

    def _detect(self, frame) -> list[Detection]:
        res = self.model.predict(frame, imgsz=int(self.cfg.get("imgsz", 640)), conf=self.confidence,
                                 verbose=False)[0]
        out = []
        if res.boxes is None:
            return out
        for xyxy, conf, cls in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist(), res.boxes.cls.tolist()):
            label = self.class_names[int(cls)] if int(cls) < len(self.class_names) else str(int(cls))
            out.append(self.make(label, conf, xyxy))
        return out

    def status(self) -> dict:
        s = super().status()
        s["model"] = self.model_file
        return s


class MockDetector(BaseDetector):
    """Reads the simulator's ground truth so the full pipeline can be exercised."""
    name = "mock"

    def __init__(self, cfg: dict, camera=None):
        super().__init__(cfg)
        self.camera = camera
        self.class_names = ["Leaf Spot", "Angular Leafspot", "Powdery Mildew Leaf", "healthy"]
        self._rnd = random.Random(42)

    def _detect(self, frame) -> list[Detection]:
        time.sleep(0.02 + self._rnd.random() * 0.03)  # pretend inference time
        truth = getattr(self.camera, "truth", []) if self.camera else []
        h, w = frame.shape[:2]
        out = []
        for leaf in truth:
            if not (0 < leaf["cx"] < w):
                continue
            conf = self._rnd.uniform(0.6, 0.95)
            if conf < self.confidence:
                continue
            j = self._rnd.uniform(-3, 3)
            box = (leaf["cx"] - leaf["rx"] + j, leaf["cy"] - leaf["ry"] + j,
                   leaf["cx"] + leaf["rx"] + j, leaf["cy"] + leaf["ry"] + j)
            label = leaf["disease"] if leaf["infected"] else "healthy"
            out.append(self.make(label, conf, box))
        return out

    def status(self) -> dict:
        s = super().status()
        s["model"] = "simulated"
        return s


def create_detector(cfg: dict, sim: bool, camera=None) -> BaseDetector:
    backend = cfg.get("backend", "auto")
    if backend == "mock":
        return MockDetector(cfg, camera)
    if backend == "auto" and sim:
        return MockDetector(cfg, camera)
    try:
        return YoloDetector(cfg)
    except Exception as exc:
        if backend == "yolo":
            raise
        log.warning("YOLO unavailable (%s); using mock detector", exc)
        return MockDetector(cfg, camera)
