#!/usr/bin/env python3
"""Start StrawShield.

  python run.py            # on the Raspberry Pi 5 with real hardware
  python run.py --sim      # anywhere: simulated motors, arm, sensors and camera
  python run.py --sim --yolo   # simulation, but run the real YOLO model on the frames
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys

from strawshield.config import load_config
from strawshield.controller import Robot
from strawshield.server import create_app


def main() -> int:
    p = argparse.ArgumentParser(description="StrawShield robot server")
    p.add_argument("--sim", action="store_true", help="simulate all hardware")
    p.add_argument("--yolo", action="store_true", help="with --sim: use the real YOLO model")
    p.add_argument("--config", help="path to config.yaml")
    p.add_argument("--port", type=int)
    p.add_argument("--host")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    overrides = {"vision": {"backend": "yolo"}} if a.yolo else None
    cfg = load_config(a.config, overrides)
    robot = Robot(cfg, sim=a.sim)
    robot.start()

    def stop(*_):
        robot.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)

    host = a.host or cfg["server"].get("host", "0.0.0.0")
    port = a.port or int(cfg["server"].get("port", 8000))
    logging.info("Dashboard: http://%s:%d", "localhost" if host == "0.0.0.0" else host, port)
    try:
        create_app(robot).run(host=host, port=port, threaded=True, use_reloader=False)
    finally:
        robot.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
