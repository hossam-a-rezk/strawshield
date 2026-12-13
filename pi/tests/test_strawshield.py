"""Tests that run anywhere (simulated hardware).  python -m unittest discover -s tests -v"""
import importlib.util
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from strawshield.config import load_config  # noqa: E402
from strawshield.controller import Robot  # noqa: E402
from strawshield.kinematics import (box_center, forward_kinematics, inverse_kinematics,  # noqa: E402
                                    solve_target)
from strawshield.server import create_app  # noqa: E402
from strawshield.vision.detector import BaseDetector, norm  # noqa: E402

HAS_YOLO = importlib.util.find_spec("ultralytics") is not None


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class KinematicsTest(unittest.TestCase):
    def test_box_center(self):
        self.assertEqual(box_center((10, 20, 30, 60)), (20, 40))

    def test_ik_roundtrip(self):
        l1, l2 = 0.105, 0.098
        for x, y in [(0.15, 0.05), (0.12, -0.03), (0.18, 0.0), (0.08, 0.10)]:
            t1, t2 = inverse_kinematics(x, y, l1, l2)
            fx, fy = forward_kinematics(t1, t2, l1, l2)
            self.assertAlmostEqual(fx, x, places=6)
            self.assertAlmostEqual(fy, y, places=6)

    def test_ik_out_of_reach(self):
        self.assertIsNone(inverse_kinematics(0.5, 0.0, 0.105, 0.098))

    def test_solve_target_direction(self):
        k = load_config()["kinematics"]
        mid = solve_target(320, 240, 640, 480, k)
        right = solve_target(600, 240, 640, 480, k)
        left = solve_target(40, 240, 640, 480, k)
        self.assertAlmostEqual(mid.base, 90.0, places=6)
        self.assertLess(right.base, 90.0)
        self.assertGreater(left.base, 90.0)
        self.assertTrue(mid.reachable)


class DetectorTest(unittest.TestCase):
    def test_class_matching(self):
        d = BaseDetector({"target_classes": ["Angular Leafspot", "Leaf Spot"], "healthy_classes": ["healthy"]})
        self.assertEqual(norm("Angular-Leaf spot"), "angularleafspot")
        self.assertEqual(d.classify("angular leafspot"), "infected")
        self.assertEqual(d.classify("LEAF_SPOT"), "infected")
        self.assertEqual(d.classify("Healthy"), "healthy")
        self.assertEqual(d.classify("person"), "other")

    @unittest.skipUnless(HAS_YOLO, "ultralytics not installed")
    def test_yolo_model_loads_and_runs(self):
        import numpy as np
        from strawshield.vision.detector import YoloDetector

        cfg = load_config()["vision"]
        det = YoloDetector(cfg)
        frame = np.full((480, 640, 3), 120, np.uint8)
        out = det.detect(frame)
        self.assertIsInstance(out, list)
        self.assertGreater(det.last_ms, 0)
        st = det.status()
        print(f"\n    model={st['model']} classes={len(st['classes'])} "
              f"disease classes in model={st['targets_in_model']} inference={det.last_ms:.0f} ms")


class RobotSimTest(unittest.TestCase):
    def setUp(self):
        cfg = load_config(overrides={"vision": {"backend": "mock"}, "auto": {"step_seconds": 0.3, "settle_seconds": 0.1}})
        self.robot = Robot(cfg, sim=True)
        self.robot.start()
        self.assertTrue(wait_for(lambda: self.robot.stats["frames"] > 2), "vision loop did not start")

    def tearDown(self):
        self.robot.shutdown()

    def test_manual_drive_and_deadman(self):
        r = self.robot
        r.manual_drive("forward", 0.5)
        self.assertEqual(r.drive.action, "forward")
        self.assertTrue(wait_for(lambda: r.drive.action == "stop", 3), "dead-man did not stop the robot")

    def test_estop_blocks_everything(self):
        r = self.robot
        r.manual_drive("forward", 0.5)
        r.set_estop(True)
        self.assertEqual(r.drive.action, "stop")
        with self.assertRaises(PermissionError):
            r.manual_drive("forward")
        with self.assertRaises(PermissionError):
            r.request_arm({"base": 30})
        r.set_estop(False)
        r.manual_drive("left")
        self.assertEqual(r.drive.action, "left")

    def test_flame_latches_until_reset(self):
        r = self.robot
        r.set_mode("auto")
        r.sensors.set(flame=True)
        self.assertTrue(wait_for(lambda: r.flame_latched))
        self.assertEqual(r.mode, "manual")
        self.assertEqual(r.drive.action, "stop")
        self.assertFalse(r.reset_alarm())         # flame still present
        r.sensors.set(flame=False)
        self.assertTrue(wait_for(lambda: not r.env["flame"]))
        self.assertTrue(r.reset_alarm())
        self.assertTrue(r.safe())

    def test_rain_pauses_auto(self):
        r = self.robot
        r.sensors.set(rain=True)
        wait_for(lambda: r.env["rain"])
        r.set_mode("auto")
        self.assertTrue(wait_for(lambda: r.state == "paused: rain", 3))
        self.assertEqual(r.drive.action, "stop")
        r.set_mode("manual")

    def test_manual_cut_removes_leaf(self):
        r = self.robot
        # drive until an infected leaf is in view
        def infected_visible():
            return bool(r.infected(r.detections))
        for _ in range(40):
            if infected_visible():
                break
            r.camera.offset += 60
            time.sleep(0.2)
        self.assertTrue(infected_visible(), "no infected leaf appeared in the simulator")
        r.cut_now()
        self.assertTrue(wait_for(lambda: r.stats["leaves_removed"] == 1, 15), r.events())
        self.assertGreater(r.stats["overall_ms"], 0)
        self.assertFalse(r.busy)

    def test_auto_mode_finds_and_cuts(self):
        r = self.robot
        r.cfg["auto"]["patrol_speed"] = 1.0
        r.set_mode("auto")
        self.assertTrue(wait_for(lambda: r.stats["leaves_removed"] >= 2, 60), [e["message"] for e in r.events()])
        self.assertFalse(any("out of reach" in e["message"] for e in r.events()),
                         "auto mode should only cut leaves inside the reach window")
        r.set_mode("manual")
        self.assertTrue(wait_for(lambda: r.state in ("idle", "cutting"), 5))
        self.assertGreater(r.camera.offset, 0, "robot never drove forward")


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = load_config(overrides={"vision": {"backend": "mock"}, "server": {"api_token": "secret"}})
        cls.robot = Robot(cfg, sim=True)
        cls.robot.start()
        wait_for(lambda: cls.robot.camera.read()[0] is not None)
        cls.client = create_app(cls.robot).test_client()
        cls.h = {"X-API-Token": "secret"}

    @classmethod
    def tearDownClass(cls):
        cls.robot.shutdown()

    def test_status_and_dashboard(self):
        s = self.client.get("/api/status").get_json()
        for key in ("mode", "env", "arm", "drive", "detections", "stats", "events"):
            self.assertIn(key, s)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/app.js").status_code, 200)
        self.assertEqual(self.client.get("/api/health").get_json()["name"], "StrawShield")

    def test_token_required(self):
        self.assertEqual(self.client.post("/api/drive", json={"action": "stop"}).status_code, 401)
        self.assertEqual(self.client.post("/api/drive", json={"action": "stop"}, headers=self.h).status_code, 200)

    def test_controls(self):
        c, h = self.client, self.h
        self.assertEqual(c.post("/api/drive", json={"action": "forward", "speed": 0.4}, headers=h).status_code, 200)
        self.assertEqual(c.post("/api/drive", json={"action": "fly"}, headers=h).status_code, 400)
        self.assertEqual(c.post("/api/arm/servo", json={"joint": "base", "angle": 60}, headers=h).status_code, 200)
        self.assertTrue(wait_for(lambda: abs(self.robot.arm.angles["base"] - 60) < 0.1, 5))
        self.assertEqual(c.post("/api/arm/servo", json={"joint": "wrist", "angle": 60}, headers=h).status_code, 400)
        self.assertEqual(c.post("/api/arm/pose", json={"name": "home"}, headers=h).status_code, 200)
        self.assertEqual(c.post("/api/estop", json={"engaged": True}, headers=h).status_code, 200)
        self.assertEqual(c.post("/api/drive", json={"action": "forward"}, headers=h).status_code, 409)
        self.assertEqual(c.post("/api/estop", json={"engaged": False}, headers=h).status_code, 200)
        self.assertEqual(c.post("/api/ai", json={"confidence": 0.6}, headers=h).get_json()["result"]["confidence"], 0.6)
        self.assertEqual(c.post("/api/sim/sensors", json={"rain": True}, headers=h).status_code, 200)
        c.post("/api/sim/sensors", json={"rain": False}, headers=h)

    def test_snapshot_is_jpeg(self):
        r = self.client.get("/api/snapshot.jpg")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data[:2], b"\xff\xd8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
