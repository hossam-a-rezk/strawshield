"""StrawShield robot brain.

Threads
  safety  : reads flame / rain / light sensors, handles E-stop and the manual drive dead-man
  vision  : runs the AI model on the newest camera frame
  arm     : executes manual arm moves (latest request wins)
  auto    : patrol -> stop -> scan -> aim -> cut -> continue (poster logic)
"""
from __future__ import annotations

import collections
import itertools
import logging
import threading
import time
from pathlib import Path

from .hardware import JOINTS, create_arm, create_camera, create_drive, create_sensors
from .kinematics import solve_target
from .vision import create_detector

log = logging.getLogger(__name__)


class SafetyStop(Exception):
    pass


class Robot:
    def __init__(self, cfg: dict, sim: bool = False):
        self.cfg = cfg
        self.sim = sim
        self.started = time.time()
        self._events = collections.deque(maxlen=200)
        self._event_ids = itertools.count(1)
        self._lock = threading.RLock()
        self._stop = threading.Event()

        self.drive = create_drive(cfg["motors"], sim)
        self.arm = create_arm(cfg["arm"], sim)
        self.sensors = create_sensors(cfg["sensors"], sim)
        self.camera = create_camera(cfg["camera"], sim, motion=self._forward_motion)
        self.detector = create_detector(cfg["vision"], sim, camera=self.camera)

        self.mode = "manual"            # manual | auto
        self.state = "idle"
        self.estop = False
        self.flame_latched = False
        self.env = {"flame": False, "rain": False, "dark": False}
        self.detection_enabled = True
        self.busy = False               # arm sequence running
        self.target = None              # current cut target (for overlay)
        self.detections: list = []
        self.detections_at = 0.0
        self.detections_frame = 0
        self._drive_deadline = 0.0

        self.stats = {
            "inference_ms": 0.0, "inference_avg_ms": 0.0, "overall_ms": 0.0, "overall_avg_ms": 0.0,
            "vision_fps": 0.0, "frames": 0, "leaves_removed": 0, "cut_attempts": 0,
            "by_disease": {},
        }
        self._inf_hist = collections.deque(maxlen=50)
        self._overall_hist = collections.deque(maxlen=20)

        self._arm_pending: dict = {}
        self._arm_event = threading.Event()
        self._auto_thread = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.camera.start()
        for name, target in (("safety", self._safety_loop), ("vision", self._vision_loop),
                             ("arm", self._arm_loop)):
            threading.Thread(target=target, name=name, daemon=True).start()
        self.event("info", f"StrawShield started ({'simulation' if self.sim else 'hardware'} mode, "
                           f"camera {self.camera.name}, AI {self.detector.name})")
        ds = self.detector.status()
        if self.detector.name == "yolo" and not ds["targets_in_model"]:
            self.event("warn", f"Model {ds.get('model')} has no disease classes, so it will detect "
                               "but never cut. Load the trained strawberry model.")

    def shutdown(self) -> None:
        self._stop.set()
        self.mode = "manual"
        self.arm.abort()
        try:
            self.drive.close()
        finally:
            self.camera.stop()
            self.sensors.close()
            self.arm.close()

    # ------------------------------------------------------------------ events
    def event(self, level: str, message: str) -> None:
        e = {"id": next(self._event_ids), "t": time.time(), "level": level, "message": message}
        self._events.append(e)
        getattr(log, "warning" if level == "warn" else ("error" if level == "alert" else "info"))(message)

    def events(self, since: int = 0) -> list:
        return [e for e in list(self._events) if e["id"] > since]

    # ------------------------------------------------------------------ safety
    def safe(self) -> bool:
        return not self.estop and not self.flame_latched

    def _check(self) -> None:
        if not self.safe():
            raise SafetyStop()

    def _halt(self) -> None:
        self.drive.stop()
        self.arm.abort()

    def set_estop(self, engaged: bool) -> None:
        with self._lock:
            if engaged and not self.estop:
                self.estop = True
                self.mode = "manual"
                self._halt()
                self.state = "e-stop"
                self.event("alert", "Emergency stop engaged")
            elif not engaged and self.estop:
                self.estop = False
                self.arm.clear_abort()
                self.state = "idle" if not self.flame_latched else "fire alarm"
                self.event("info", "Emergency stop released")

    def reset_alarm(self) -> bool:
        with self._lock:
            if self.env["flame"]:
                self.event("warn", "Flame is still detected, so the alarm can't be cleared yet")
                return False
            if self.flame_latched:
                self.flame_latched = False
                self.arm.clear_abort()
                self.state = "idle" if not self.estop else "e-stop"
                self.event("info", "Fire alarm cleared")
            return True

    def _safety_loop(self) -> None:
        period = 1.0 / max(1, int(self.cfg["sensors"].get("poll_hz", 10)))
        while not self._stop.is_set():
            try:
                readings = self.sensors.read()
            except Exception as exc:
                log.warning("sensor read failed: %s", exc)
                readings = self.env
            prev = self.env
            self.env = readings
            if readings["flame"] and not self.flame_latched:
                self.flame_latched = True
                self.mode = "manual"
                self._halt()
                self.state = "fire alarm"
                self.event("alert", "Flame detected: robot stopped. Clear the alarm when it's safe.")
            if readings["rain"] != prev.get("rain"):
                self.event("warn" if readings["rain"] else "info",
                           "Rain detected" if readings["rain"] else "Rain stopped")
            if readings["dark"] != prev.get("dark"):
                self.event("warn" if readings["dark"] else "info",
                           "Light is low: detection accuracy drops below 400 lux" if readings["dark"]
                           else "Light level is good again")
            # Manual drive dead-man: stop if the dashboard stops sending commands.
            if self.mode == "manual" and self.drive.action != "stop" and time.time() > self._drive_deadline:
                self.drive.stop()
            time.sleep(period)

    # ------------------------------------------------------------------ drive
    def _forward_motion(self) -> float:
        d = self.drive
        return (d.left + d.right) / 2.0 if d.left * d.right > 0 else 0.0

    def manual_drive(self, action: str, speed: float | None = None) -> None:
        if self.mode != "manual":
            raise PermissionError("Switch to manual mode to drive")
        if not self.safe() and action != "stop":
            raise PermissionError("Robot is stopped by a safety alarm")
        if self.busy and action != "stop":
            raise PermissionError("Arm is busy")
        self.drive.drive(action, speed)
        self._drive_deadline = time.time() + float(self.cfg["motors"].get("deadman_seconds", 0.7))
        if action != "stop":
            self.state = f"driving {action}"
        elif self.state.startswith("driving"):
            self.state = "idle"

    # ------------------------------------------------------------------ arm
    def request_arm(self, targets: dict) -> None:
        if self.mode != "manual":
            raise PermissionError("Switch to manual mode to move the arm")
        if not self.safe():
            raise PermissionError("Robot is stopped by a safety alarm")
        if self.busy:
            raise PermissionError("Arm is busy")
        for j in targets:
            if j not in JOINTS:
                raise ValueError(f"unknown joint: {j}")
        self._arm_pending.update({j: float(a) for j, a in targets.items()})
        self._arm_event.set()

    def request_pose(self, name: str) -> None:
        poses = self.cfg["arm"].get("poses", {})
        if name not in poses:
            raise ValueError(f"unknown pose: {name}")
        self.request_arm(poses[name])

    def request_cutter(self, action: str) -> None:
        a = self.cfg["arm"]
        self.request_arm({"cutter": a["cutter_open"] if action == "open" else a["cutter_closed"]})

    def _arm_loop(self) -> None:
        while not self._stop.is_set():
            if not self._arm_event.wait(0.2):
                continue
            self._arm_event.clear()
            targets, self._arm_pending = self._arm_pending, {}
            if targets and self.safe():
                try:
                    self.arm.move(targets)
                except Exception as exc:
                    self.event("warn", f"Arm move failed: {exc}")

    # ------------------------------------------------------------------ vision
    def _vision_loop(self) -> None:
        max_fps = float(self.cfg["vision"].get("max_fps", 8))
        last_id = 0
        t_last = time.perf_counter()
        while not self._stop.is_set():
            if not self.detection_enabled:
                if self.detections:
                    self.detections = []
                time.sleep(0.1)
                continue
            frame, fid = self.camera.read()
            if frame is None or fid == last_id:
                time.sleep(0.01)
                continue
            last_id = fid
            t0 = time.perf_counter()
            try:
                dets = self.detector.detect(frame)
            except Exception as exc:
                self.event("warn", f"AI inference failed: {exc}")
                time.sleep(1)
                continue
            self.detections = dets
            self.detections_at = time.time()
            self.detections_frame = fid
            ms = self.detector.last_ms
            self._inf_hist.append(ms)
            s = self.stats
            s["inference_ms"] = round(ms, 1)
            s["inference_avg_ms"] = round(sum(self._inf_hist) / len(self._inf_hist), 1)
            s["frames"] += 1
            now = time.perf_counter()
            dt, t_last = now - t_last, now
            if dt > 0:
                s["vision_fps"] = round(0.8 * s["vision_fps"] + 0.2 * (1 / dt), 1)
            spare = 1.0 / max_fps - (time.perf_counter() - t0)
            if spare > 0:
                time.sleep(spare)

    def fresh_detections(self, timeout: float = 3.0):
        """Wait for a detection result computed on a frame newer than now."""
        start_frame = self.camera.read()[1]
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._check()
            if self.detections_frame > start_frame:
                return list(self.detections)
            time.sleep(0.02)
        return list(self.detections)

    def infected(self, dets, in_reach: bool = False) -> list:
        """Infected detections, best first. in_reach keeps only leaves in the
        central window the arm can reach (auto mode keeps driving until then)."""
        w, h = self.camera.width, self.camera.height
        min_area = float(self.cfg["auto"].get("min_box_area", 0.0)) * w * h
        half = float(self.cfg["auto"].get("reach_window", 0.6)) * w / 2.0
        hits = [d for d in dets if d.status == "infected"
                and (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]) >= min_area
                and (not in_reach or (abs(d.center[0] - w / 2.0) <= half
                                      and solve_target(d.center[0], d.center[1], w, h,
                                                       self.cfg["kinematics"]).reachable))]
        return sorted(hits, key=lambda d: d.confidence, reverse=True)

    # ------------------------------------------------------------------ cutting
    def cut(self, det) -> bool:
        """Aim at a detection and remove the leaf (poster: bbox centre -> IK -> servos)."""
        a = self.cfg["arm"]
        t_start = time.perf_counter()
        cx, cy = det.center
        sol = solve_target(cx, cy, self.camera.width, self.camera.height, self.cfg["kinematics"])
        self.target = {"center": [round(cx, 1), round(cy, 1)], "label": det.label,
                       "angles": {"base": round(sol.base, 1), "shoulder": round(sol.shoulder, 1),
                                  "elbow": round(sol.elbow, 1)},
                       "reachable": sol.reachable}
        if not sol.reachable:
            self.event("warn", f"{det.label} at ({cx:.0f}, {cy:.0f}) is out of reach, so the arm will aim at the nearest point")
        self.busy = True
        prev_state = self.state
        self.state = "cutting"
        self.stats["cut_attempts"] += 1
        try:
            self._check()
            self.drive.stop()
            self.arm.move({"cutter": a["cutter_open"]})
            self._check()
            self.arm.move({"base": sol.base})                       # rotate toward the leaf
            self._check()
            self.arm.move({"shoulder": sol.shoulder, "elbow": sol.elbow})  # reach the petiole
            self._check()
            self.arm.move({"cutter": a["cutter_closed"]})           # cut
            time.sleep(float(a.get("cut_hold_seconds", 0.4)))
            self._check()
            self.arm.move({"cutter": a["cutter_open"]})
            self.arm.pose("scan")
            self.arm.move({"cutter": a["cutter_closed"]})
            removed = True
            if self.sim and hasattr(self.camera, "remove_near"):
                removed = self.camera.remove_near(cx, cy)
            overall = (time.perf_counter() - t_start) * 1000.0 + self.detector.last_ms
            self._overall_hist.append(overall)
            s = self.stats
            s["overall_ms"] = round(overall, 0)
            s["overall_avg_ms"] = round(sum(self._overall_hist) / len(self._overall_hist), 0)
            if removed:
                s["leaves_removed"] += 1
                s["by_disease"][det.label] = s["by_disease"].get(det.label, 0) + 1
            self.event("cut", f"Removed {det.label} leaf ({det.confidence:.0%}) in {overall:.0f} ms")
            return True
        except SafetyStop:
            self.event("warn", "Cut cancelled by a safety stop")
            return False
        finally:
            self.busy = False
            self.target = None
            if self.state == "cutting":
                self.state = prev_state if prev_state != "cutting" else "idle"

    def cut_now(self, index: int | None = None) -> None:
        """Manual 'remove this leaf' from the dashboard. Runs in the background."""
        if self.mode != "manual":
            raise PermissionError("Switch to manual mode first")
        if not self.safe():
            raise PermissionError("Robot is stopped by a safety alarm")
        if self.busy:
            raise PermissionError("Arm is busy")
        dets = list(self.detections)
        if index is not None:
            if not 0 <= index < len(dets):
                raise ValueError("No detection with that number")
            det = dets[index]
        else:
            hits = self.infected(dets)
            if not hits:
                raise ValueError("No infected leaf in view")
            det = hits[0]
        self.busy = True  # claim before the thread starts
        def run():
            self.busy = False
            self.arm.clear_abort()
            self.cut(det)
        threading.Thread(target=run, name="cut", daemon=True).start()

    # ------------------------------------------------------------------ auto mode
    def set_mode(self, mode: str) -> None:
        if mode not in ("manual", "auto"):
            raise ValueError("mode must be manual or auto")
        with self._lock:
            if mode == self.mode:
                return
            if mode == "auto":
                if not self.safe():
                    raise PermissionError("Clear the safety alarm before starting auto mode")
                if self.busy:
                    raise PermissionError("Arm is busy")
                self.detection_enabled = True
                self.mode = "auto"
                self.arm.clear_abort()
                self._auto_thread = threading.Thread(target=self._auto_loop, name="auto", daemon=True)
                self._auto_thread.start()
                self.event("info", "Auto mode started: patrolling the row")
            else:
                self.mode = "manual"
                self.drive.stop()
                self.state = "idle" if self.safe() else self.state
                self.event("info", "Manual mode")

    def _sleep_checked(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            if self.mode != "auto":
                raise SafetyStop()
            self._check()
            time.sleep(0.03)

    def _auto_loop(self) -> None:
        c = self.cfg["auto"]
        s = self.cfg["sensors"]
        try:
            self.arm.pose("scan")
        except Exception:
            pass
        while self.mode == "auto" and not self._stop.is_set():
            try:
                self._check()
                if self.env["rain"] and s.get("rain_pauses_auto", True):
                    self.drive.stop()
                    self.state = "paused: rain"
                    self._sleep_checked(0.5)
                    continue
                if self.env["dark"] and s.get("dark_pauses_auto", False):
                    self.drive.stop()
                    self.state = "paused: low light"
                    self._sleep_checked(0.5)
                    continue

                self.state = "patrolling"
                self.drive.drive("forward", c["patrol_speed"])
                self._sleep_checked(float(c["step_seconds"]))
                self.drive.stop()
                self._sleep_checked(float(c["settle_seconds"]))

                self.state = "scanning"
                cuts = 0
                for _ in range(int(c["scan_frames"])):
                    if cuts >= int(c["max_cuts_per_stop"]):
                        break
                    hits = self.infected(self.fresh_detections(), in_reach=True)
                    if self.mode != "auto":
                        raise SafetyStop()
                    if hits:
                        if self.cut(hits[0]):
                            cuts += 1
                        self.state = "scanning"
            except SafetyStop:
                self.drive.stop()
                if self.mode == "auto" and not self.safe():
                    time.sleep(0.2)
                    continue
                break
            except Exception as exc:
                self.event("alert", f"Auto mode error: {exc}")
                self.drive.stop()
                self.mode = "manual"
                break
        self.drive.stop()
        if self.safe():
            self.state = "idle"

    # ------------------------------------------------------------------ status
    @staticmethod
    def _cpu_temp():
        p = Path("/sys/class/thermal/thermal_zone0/temp")
        try:
            return round(int(p.read_text().strip()) / 1000.0, 1)
        except Exception:
            return None

    def status(self, since: int = 0) -> dict:
        dets = [d.to_dict() for d in self.detections]
        infected = sum(1 for d in dets if d["status"] == "infected")
        return {
            "t": time.time(),
            "sim": self.sim,
            "uptime": round(time.time() - self.started),
            "mode": self.mode,
            "state": self.state,
            "estop": self.estop,
            "fire_alarm": self.flame_latched,
            "safe": self.safe(),
            "busy": self.busy,
            "env": self.env,
            "drive": self.drive.status(),
            "arm": self.arm.status(),
            "camera": self.camera.status(),
            "ai": {**self.detector.status(), "enabled": self.detection_enabled},
            "detections": dets,
            "infected_in_view": infected,
            "target": self.target,
            "stats": self.stats,
            "cpu_temp": self._cpu_temp(),
            "events": self.events(since),
        }
