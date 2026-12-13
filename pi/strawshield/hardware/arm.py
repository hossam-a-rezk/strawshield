"""4-servo 3D-printed arm on a PCA9685 16-channel PWM driver (I2C).

Joints: base (yaw), shoulder, elbow, cutter (micro-cutter / gripper).
Moves are interpolated in small steps to keep peak torque low and avoid jitter.
"""
from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger(__name__)

JOINTS = ("base", "shoulder", "elbow", "cutter")


class BaseArm:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.servos = cfg["servos"]
        self.angles = {j: float(self.servos[j]["home"]) for j in JOINTS}
        self.moving = False
        self._lock = threading.RLock()
        self._abort = threading.Event()

    # -- to implement
    def _write(self, joint: str, angle: float) -> None:
        raise NotImplementedError

    def release(self) -> None:
        """Stop sending pulses (servos go limp)."""

    def close(self) -> None:
        self.release()

    # -- helpers
    def clamp(self, joint: str, angle: float) -> float:
        s = self.servos[joint]
        return max(float(s["min"]), min(float(s["max"]), float(angle)))

    def abort(self) -> None:
        self._abort.set()

    def clear_abort(self) -> None:
        self._abort.clear()

    def init_pose(self) -> None:
        for j in JOINTS:
            self._write(j, self.angles[j])

    def set_angle(self, joint: str, angle: float, smooth: bool = True) -> float:
        return self.move({joint: angle}, smooth=smooth)[joint]

    def move(self, targets: dict, smooth: bool = True) -> dict:
        """Move several joints together. Returns the final angles."""
        for j in targets:
            if j not in JOINTS:
                raise ValueError(f"unknown joint: {j}")
        goal = {j: self.clamp(j, a) for j, a in targets.items()}
        with self._lock:
            self.moving = True
            try:
                if not smooth:
                    for j, a in goal.items():
                        self._write(j, a)
                        self.angles[j] = a
                    return dict(self.angles)
                step = float(self.cfg.get("step_degrees", 2.0))
                delay = float(self.cfg.get("step_delay", 0.012))
                while not self._abort.is_set():
                    done = True
                    for j, target in goal.items():
                        cur = self.angles[j]
                        diff = target - cur
                        if abs(diff) > 1e-3:
                            done = False
                            cur = target if abs(diff) <= step else cur + step * (1 if diff > 0 else -1)
                            self._write(j, cur)
                            self.angles[j] = cur
                    if done:
                        break
                    time.sleep(delay)
                return dict(self.angles)
            finally:
                self.moving = False

    def pose(self, name: str, smooth: bool = True) -> dict:
        poses = self.cfg.get("poses", {})
        if name not in poses:
            raise ValueError(f"unknown pose: {name}")
        return self.move(poses[name], smooth=smooth)

    def cutter(self, action: str) -> float:
        if action not in ("open", "close"):
            raise ValueError("cutter action must be open or close")
        angle = self.cfg["cutter_open"] if action == "open" else self.cfg["cutter_closed"]
        return self.set_angle("cutter", angle)

    def status(self) -> dict:
        return {"angles": {j: round(a, 1) for j, a in self.angles.items()},
                "moving": self.moving,
                "limits": {j: [self.servos[j]["min"], self.servos[j]["max"]] for j in JOINTS}}


class PCA9685Arm(BaseArm):
    def __init__(self, cfg: dict):
        super().__init__(cfg)
        from adafruit_servokit import ServoKit  # needs I2C enabled

        self.kit = ServoKit(channels=16, address=int(cfg.get("i2c_address", 0x40)),
                            frequency=int(cfg.get("pwm_frequency", 50)))
        for j in JOINTS:
            s = self.servos[j]
            self.kit.servo[s["channel"]].set_pulse_width_range(s.get("min_pulse", 500), s.get("max_pulse", 2500))
        self.init_pose()
        log.info("PCA9685 arm ready at 0x%02x", int(cfg.get("i2c_address", 0x40)))

    def _write(self, joint: str, angle: float) -> None:
        self.kit.servo[self.servos[joint]["channel"]].angle = angle

    def release(self) -> None:
        for j in JOINTS:
            self.kit.servo[self.servos[j]["channel"]].angle = None


class SimArm(BaseArm):
    def __init__(self, cfg: dict):
        sim_cfg = dict(cfg)
        sim_cfg["step_delay"] = min(float(cfg.get("step_delay", 0.012)), 0.006)
        super().__init__(sim_cfg)

    def _write(self, joint: str, angle: float) -> None:
        pass


def create_arm(cfg: dict, sim: bool) -> BaseArm:
    return SimArm(cfg) if sim else PCA9685Arm(cfg)
