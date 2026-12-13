"""Drive train: 4 DC gear motors on an L298N dual H-bridge.

Left wheel pair -> channel A (ENA, IN1, IN2), right pair -> channel B (ENB, IN3, IN4).
On the Pi 5 gpiozero talks to the RP1 chip through the lgpio pin factory.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)

ACTIONS = ("forward", "backward", "left", "right", "stop")


class BaseDrive:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.action = "stop"
        self.speed = 0.0
        self.left = 0.0   # -1..1 applied duty
        self.right = 0.0
        self._lock = threading.Lock()

    # -- to implement
    def _apply(self, left: float, right: float) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self.stop()

    # -- public API
    def set_tracks(self, left: float, right: float) -> None:
        left = max(-1.0, min(1.0, float(left)))
        right = max(-1.0, min(1.0, float(right)))
        if self.cfg.get("invert_left"):
            left = -left
        if self.cfg.get("invert_right"):
            right = -right
        with self._lock:
            self.left, self.right = left, right
            self._apply(left, right)

    def drive(self, action: str, speed: float | None = None) -> None:
        if action not in ACTIONS:
            raise ValueError(f"unknown drive action: {action}")
        if speed is None:
            speed = self.cfg["turn_speed"] if action in ("left", "right") else self.cfg["default_speed"]
        speed = max(0.0, min(1.0, float(speed)))
        tracks = {
            "forward": (speed, speed),
            "backward": (-speed, -speed),
            "left": (-speed, speed),     # spin in place (skid steer)
            "right": (speed, -speed),
            "stop": (0.0, 0.0),
        }[action]
        self.action = action
        self.speed = 0.0 if action == "stop" else speed
        self.set_tracks(*tracks)

    def stop(self) -> None:
        self.drive("stop")

    def status(self) -> dict:
        return {"action": self.action, "speed": round(self.speed, 2),
                "left": round(self.left, 2), "right": round(self.right, 2)}


class L298NDrive(BaseDrive):
    def __init__(self, cfg: dict):
        super().__init__(cfg)
        from gpiozero import Motor  # imported here so the sim runs without gpiozero

        l, r = cfg["left"], cfg["right"]
        self._left = Motor(forward=l["in1"], backward=l["in2"], enable=l["ena"], pwm=True)
        self._right = Motor(forward=r["in3"], backward=r["in4"], enable=r["enb"], pwm=True)
        log.info("L298N ready (left IN1=%s IN2=%s ENA=%s, right IN3=%s IN4=%s ENB=%s)",
                 l["in1"], l["in2"], l["ena"], r["in3"], r["in4"], r["enb"])

    @staticmethod
    def _set(motor, value: float) -> None:
        if value > 0:
            motor.forward(value)
        elif value < 0:
            motor.backward(-value)
        else:
            motor.stop()

    def _apply(self, left: float, right: float) -> None:
        self._set(self._left, left)
        self._set(self._right, right)

    def close(self) -> None:
        super().close()
        self._left.close()
        self._right.close()


class SimDrive(BaseDrive):
    def _apply(self, left: float, right: float) -> None:
        log.debug("sim drive L=%.2f R=%.2f", left, right)


def create_drive(cfg: dict, sim: bool) -> BaseDrive:
    if sim:
        return SimDrive(cfg)
    return L298NDrive(cfg)
