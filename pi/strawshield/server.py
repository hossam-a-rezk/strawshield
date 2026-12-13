"""HTTP API + MJPEG video + dashboard hosting (Flask)."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import cv2
from flask import Flask, Response, jsonify, request, send_from_directory

from .controller import Robot

log = logging.getLogger(__name__)

COLORS = {"infected": (58, 33, 200), "healthy": (76, 122, 46), "other": (140, 140, 140)}  # BGR


def find_web_dir() -> Path | None:
    here = Path(__file__).resolve()
    for cand in (here.parent.parent / "web", here.parent.parent.parent / "web"):
        if (cand / "index.html").exists():
            return cand
    return None


def annotate(frame, robot: Robot):
    for d in robot.detections:
        x1, y1, x2, y2 = (int(v) for v in d.box)
        color = COLORS.get(d.status, COLORS["other"])
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        text = f"{d.label} {d.confidence:.0%}"
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.rectangle(frame, (x1, max(0, y1 - th - 8)), (x1 + tw + 8, y1), color, -1)
        cv2.putText(frame, text, (x1 + 4, y1 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        if d.status == "infected":
            cx, cy = (int(v) for v in d.center)
            cv2.drawMarker(frame, (cx, cy), color, cv2.MARKER_CROSS, 14, 2)
    if robot.target:
        cx, cy = (int(v) for v in robot.target["center"])
        cv2.circle(frame, (cx, cy), 22, (0, 200, 255), 2)
        cv2.circle(frame, (cx, cy), 4, (0, 200, 255), -1)
    return frame


def create_app(robot: Robot) -> Flask:
    app = Flask(__name__, static_folder=None)
    web_dir = find_web_dir()
    token = str(robot.cfg.get("server", {}).get("api_token") or "")
    quality = int(robot.cfg["camera"].get("jpeg_quality", 75))

    @app.after_request
    def cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-API-Token"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Private-Network"] = "true"
        return resp

    @app.before_request
    def guard():
        if request.method == "OPTIONS":
            return Response(status=204)
        if token and request.method == "POST" and request.headers.get("X-API-Token") != token:
            return jsonify(ok=False, error="Wrong or missing API token"), 401
        return None

    def body() -> dict:
        return request.get_json(silent=True) or {}

    def run(fn, *args):
        try:
            result = fn(*args)
        except PermissionError as exc:
            return jsonify(ok=False, error=str(exc)), 409
        except (ValueError, KeyError, TypeError) as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(ok=True, result=result)

    # ---------------------------------------------------------- dashboard
    @app.get("/")
    def index():
        if not web_dir:
            return "Dashboard files not found. API is at /api/status", 200
        return send_from_directory(web_dir, "index.html")

    @app.get("/<path:name>")
    def static_files(name):
        if not web_dir or name.startswith("api/"):
            return jsonify(ok=False, error="not found"), 404
        return send_from_directory(web_dir, name)

    # ---------------------------------------------------------- telemetry
    @app.get("/api/health")
    def health():
        return jsonify(ok=True, name="StrawShield", sim=robot.sim, auth=bool(token))

    @app.get("/api/status")
    def status():
        return jsonify(robot.status(int(request.args.get("since", 0) or 0)))

    @app.get("/api/config")
    def config():
        c = robot.cfg
        return jsonify(arm=c["arm"], motors={k: c["motors"][k] for k in ("default_speed", "turn_speed")},
                       auto=c["auto"], kinematics=c["kinematics"], vision={"confidence": robot.detector.confidence,
                                                                           "target_classes": c["vision"]["target_classes"]})

    def jpeg(annotated: bool = True):
        frame, _ = robot.camera.read()
        if frame is None:
            return None
        if annotated:
            frame = annotate(frame, robot)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes() if ok else None

    @app.get("/api/snapshot.jpg")
    def snapshot():
        data = jpeg(request.args.get("raw") is None)
        if data is None:
            return jsonify(ok=False, error="No camera frame yet"), 503
        return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/video.mjpg")
    def video():
        fps = max(1, int(robot.cfg["camera"].get("fps", 20)))

        def gen():
            while True:
                data = jpeg()
                if data:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode() \
                        + b"\r\n\r\n" + data + b"\r\n"
                time.sleep(1.0 / fps)

        return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame",
                        headers={"Cache-Control": "no-store"})

    # ---------------------------------------------------------- control
    @app.post("/api/drive")
    def drive():
        b = body()
        return run(robot.manual_drive, str(b.get("action", "stop")), b.get("speed"))

    @app.post("/api/arm/servo")
    def arm_servo():
        b = body()
        return run(robot.request_arm, {str(b["joint"]): float(b["angle"])})

    @app.post("/api/arm/pose")
    def arm_pose():
        return run(robot.request_pose, str(body().get("name", "home")))

    @app.post("/api/arm/cutter")
    def arm_cutter():
        action = str(body().get("action", "open"))
        if action not in ("open", "close"):
            return jsonify(ok=False, error="action must be open or close"), 400
        return run(robot.request_cutter, action)

    @app.post("/api/arm/cut")
    def arm_cut():
        idx = body().get("index")
        return run(robot.cut_now, None if idx is None else int(idx))

    @app.post("/api/mode")
    def mode():
        return run(robot.set_mode, str(body().get("mode", "manual")))

    @app.post("/api/estop")
    def estop():
        return run(robot.set_estop, bool(body().get("engaged", True)))

    @app.post("/api/alarm/reset")
    def alarm_reset():
        return run(robot.reset_alarm)

    @app.post("/api/ai")
    def ai():
        b = body()
        if "enabled" in b:
            if not b["enabled"] and robot.mode == "auto":
                return jsonify(ok=False, error="Auto mode needs detection on"), 409
            robot.detection_enabled = bool(b["enabled"])
        if "confidence" in b:
            robot.detector.confidence = max(0.05, min(0.95, float(b["confidence"])))
        return jsonify(ok=True, result={"enabled": robot.detection_enabled, "confidence": robot.detector.confidence})

    @app.post("/api/sim/sensors")
    def sim_sensors():
        if not robot.sim:
            return jsonify(ok=False, error="Only available in simulation mode"), 409
        robot.sensors.set(**{k: v for k, v in body().items() if k in ("flame", "rain", "dark")})
        return jsonify(ok=True, result=robot.sensors.read())

    return app
