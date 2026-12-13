"""Camera capture: Raspberry Pi Camera Module 2 (picamera2), USB/OpenCV, or a simulator.

Every backend returns BGR numpy frames (OpenCV order).
"""
from __future__ import annotations

import logging
import math
import random
import threading
import time

import numpy as np

log = logging.getLogger(__name__)


class BaseCamera:
    name = "base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.width = int(cfg.get("width", 640))
        self.height = int(cfg.get("height", 480))
        self._frame = None
        self._frame_id = 0
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self.fps = 0.0

    def _capture(self):
        raise NotImplementedError

    def _postprocess(self, frame):
        if self.cfg.get("hflip"):
            frame = frame[:, ::-1]
        if self.cfg.get("vflip"):
            frame = frame[::-1]
        return np.ascontiguousarray(frame)

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="camera", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        period = 1.0 / max(1, int(self.cfg.get("fps", 20)))
        last = time.perf_counter()
        while self._running:
            t0 = time.perf_counter()
            try:
                frame = self._capture()
            except Exception as exc:  # keep the robot alive if the camera hiccups
                log.warning("camera capture failed: %s", exc)
                time.sleep(0.5)
                continue
            if frame is not None:
                frame = self._postprocess(frame)
                with self._lock:
                    self._frame = frame
                    self._frame_id += 1
                now = time.perf_counter()
                dt = now - last
                last = now
                if dt > 0:
                    self.fps = 0.9 * self.fps + 0.1 * (1.0 / dt) if self.fps else 1.0 / dt
            spare = period - (time.perf_counter() - t0)
            if spare > 0:
                time.sleep(spare)

    def read(self):
        """Latest frame (copy) and its id."""
        with self._lock:
            if self._frame is None:
                return None, 0
            return self._frame.copy(), self._frame_id

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def status(self) -> dict:
        return {"backend": self.name, "width": self.width, "height": self.height, "fps": round(self.fps, 1)}


class PiCamera(BaseCamera):
    name = "picamera2"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        from picamera2 import Picamera2

        self.cam = Picamera2()
        # "RGB888" in picamera2 is stored B,G,R in memory = OpenCV order.
        conf = self.cam.create_video_configuration(
            main={"size": (self.width, self.height), "format": "RGB888"},
            controls={"FrameRate": int(cfg.get("fps", 20))})
        self.cam.configure(conf)
        self.cam.start()
        time.sleep(0.5)

    def _capture(self):
        return self.cam.capture_array("main")

    def stop(self) -> None:
        super().stop()
        try:
            self.cam.stop()
            self.cam.close()
        except Exception:
            pass


class OpenCVCamera(BaseCamera):
    name = "opencv"

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        import cv2

        self.cap = cv2.VideoCapture(int(cfg.get("opencv_index", 0)))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        if not self.cap.isOpened():
            raise RuntimeError("OpenCV camera could not be opened")

    def _capture(self):
        ok, frame = self.cap.read()
        if not ok:
            raise RuntimeError("no frame")
        import cv2
        if frame.shape[1] != self.width or frame.shape[0] != self.height:
            frame = cv2.resize(frame, (self.width, self.height))
        return frame

    def stop(self) -> None:
        super().stop()
        self.cap.release()


class SimCamera(BaseCamera):
    """Synthetic strawberry row. Leaves scroll by when the robot drives forward.

    Keeps a ground-truth list of infected leaves so the mock detector and the
    whole detect -> aim -> cut loop can be tested without hardware.
    """
    name = "sim"
    SPACING = 150

    def __init__(self, cfg: dict, motion=None):
        super().__init__(cfg)
        self.motion = motion or (lambda: 0.0)
        self.offset = 0.0
        self.removed: set[int] = set()
        self.truth: list[dict] = []
        self._last_t = time.perf_counter()

    def _leaf(self, i: int) -> dict:
        rnd = random.Random(i * 7919 + 13)
        return {
            "i": i,
            "x": i * self.SPACING + rnd.uniform(-25, 25),
            "y": rnd.uniform(0.35, 0.72) * self.height,
            "rx": rnd.uniform(38, 55),
            "ry": rnd.uniform(26, 38),
            "angle": rnd.uniform(-35, 35),
            "infected": rnd.random() < 0.4,
            "disease": rnd.choice(["Leaf Spot", "Angular Leafspot", "Powdery Mildew Leaf"]),
            "spots": [(rnd.uniform(-0.5, 0.5), rnd.uniform(-0.4, 0.4), rnd.uniform(4, 9)) for _ in range(5)],
        }

    def remove_near(self, x: float, y: float, radius: float = 60) -> bool:
        best, best_d = None, radius
        for leaf in self.truth:
            d = math.hypot(leaf["cx"] - x, leaf["cy"] - y)
            if d < best_d:
                best, best_d = leaf, d
        if best is not None:
            self.removed.add(best["i"])
            return True
        return False

    def _capture(self):
        import cv2

        now = time.perf_counter()
        dt, self._last_t = now - self._last_t, now
        self.offset += float(self.motion()) * 220.0 * dt

        img = np.zeros((self.height, self.width, 3), np.uint8)
        img[:] = (58, 84, 112)  # soil (BGR)
        rng = np.random.default_rng(1)
        noise = rng.integers(0, 18, (self.height, self.width, 1), dtype=np.uint8)
        img = cv2.add(img, np.repeat(noise, 3, axis=2))
        cv2.rectangle(img, (0, int(self.height * 0.82)), (self.width, self.height), (40, 62, 86), -1)

        truth = []
        first = int((self.offset - 100) // self.SPACING)
        last = int((self.offset + self.width + 100) // self.SPACING) + 1
        for i in range(first, last + 1):
            if i in self.removed:
                continue
            leaf = self._leaf(i)
            cx = leaf["x"] - self.offset
            cy = leaf["y"]
            if cx < -80 or cx > self.width + 80:
                continue
            color = (70, 160, 60) if not leaf["infected"] else (60, 140, 95)
            center = (int(cx), int(cy))
            cv2.line(img, center, (int(cx), int(self.height * 0.9)), (40, 110, 50), 4)
            cv2.ellipse(img, center, (int(leaf["rx"]), int(leaf["ry"])), leaf["angle"], 0, 360, color, -1)
            cv2.ellipse(img, center, (int(leaf["rx"]), int(leaf["ry"])), leaf["angle"], 0, 360, (35, 95, 35), 2)
            cv2.line(img, (int(cx - leaf["rx"] * 0.8), int(cy)), (int(cx + leaf["rx"] * 0.8), int(cy)), (45, 120, 45), 2)
            if leaf["infected"]:
                for sx, sy, r in leaf["spots"]:
                    cv2.circle(img, (int(cx + sx * leaf["rx"]), int(cy + sy * leaf["ry"])), int(r), (40, 50, 110), -1)
                    cv2.circle(img, (int(cx + sx * leaf["rx"]), int(cy + sy * leaf["ry"])), int(r) + 2, (60, 120, 150), 1)
            truth.append({"i": leaf["i"], "cx": cx, "cy": cy, "rx": leaf["rx"], "ry": leaf["ry"],
                          "infected": leaf["infected"], "disease": leaf["disease"]})
        self.truth = truth
        return img


def create_camera(cfg: dict, sim: bool, motion=None) -> BaseCamera:
    backend = cfg.get("backend", "auto")
    if sim or backend == "sim":
        return SimCamera(cfg, motion=motion)
    if backend in ("auto", "picamera2"):
        try:
            return PiCamera(cfg)
        except Exception as exc:
            if backend == "picamera2":
                raise
            log.warning("picamera2 unavailable (%s); trying OpenCV", exc)
    return OpenCVCamera(cfg)
