"""Bounding box -> arm coordinates -> servo angles.

Follows the poster:
  * centre of the box: Xc = (Xmin + Xmax) / 2, Yc = (Ymin + Ymax) / 2
  * coordinate transformation from image pixels to the arm frame
  * 2-link inverse kinematics:
        X = L1 cos(t1) + L2 cos(t1 + t2)
        Y = L1 sin(t1) + L2 sin(t1 + t2)
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def box_center(box) -> tuple[float, float]:
    x1, y1, x2, y2 = box
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


@dataclass
class ArmTarget:
    base: float
    shoulder: float
    elbow: float
    reach: float        # horizontal distance from shoulder axis (m)
    height: float       # height relative to the shoulder axis (m)
    reachable: bool
    joint_deg: tuple[float, float]


def inverse_kinematics(x: float, y: float, l1: float, l2: float, elbow_up: bool = True):
    """Return (theta1, theta2) in degrees for the 2-link arm, or None if out of reach."""
    d2 = x * x + y * y
    c2 = (d2 - l1 * l1 - l2 * l2) / (2 * l1 * l2)
    if c2 < -1.0 or c2 > 1.0:
        return None
    s2 = math.sqrt(max(0.0, 1 - c2 * c2))
    if elbow_up:
        s2 = -s2
    t2 = math.atan2(s2, c2)
    t1 = math.atan2(y, x) - math.atan2(l2 * math.sin(t2), l1 + l2 * math.cos(t2))
    return math.degrees(t1), math.degrees(t2)


def forward_kinematics(t1_deg: float, t2_deg: float, l1: float, l2: float):
    t1, t2 = math.radians(t1_deg), math.radians(t2_deg)
    return (l1 * math.cos(t1) + l2 * math.cos(t1 + t2),
            l1 * math.sin(t1) + l2 * math.sin(t1 + t2))


def pixel_to_arm(cx: float, cy: float, width: int, height: int, k: dict) -> tuple[float, float, float]:
    """Image point -> (yaw_deg, reach_m, height_m) in the arm frame.

    The camera sits above the arm and looks forward, so a horizontal pixel offset
    becomes a base rotation and a vertical offset becomes a target height at the
    calibrated working distance.
    """
    hfov = math.radians(k["camera_hfov_deg"])
    vfov = math.radians(k["camera_vfov_deg"])
    nx = (cx - width / 2.0) / (width / 2.0)    # -1..1, right positive
    ny = (cy - height / 2.0) / (height / 2.0)  # -1..1, down positive
    yaw = math.degrees(math.atan(nx * math.tan(hfov / 2)))
    d = float(k["target_distance"])
    drop = d * ny * math.tan(vfov / 2)          # metres below the optical axis
    target_z = float(k["camera_height"]) - drop
    reach = d / max(0.2, math.cos(math.radians(yaw))) + float(k.get("camera_forward_offset", 0.0))
    return yaw, reach, target_z - float(k["shoulder_height"])


def solve_target(cx: float, cy: float, width: int, height: int, k: dict) -> ArmTarget:
    l1, l2 = float(k["link1"]), float(k["link2"])
    yaw, reach, z = pixel_to_arm(cx, cy, width, height, k)
    reachable = True
    sol = inverse_kinematics(reach, z, l1, l2)
    if sol is None:
        # Clamp to 98 % of max reach along the same direction.
        reachable = False
        scale = 0.98 * (l1 + l2) / max(1e-6, math.hypot(reach, z))
        sol = inverse_kinematics(reach * scale, z * scale, l1, l2) or (0.0, 0.0)
    t1, t2 = sol
    base = 90.0 + float(k.get("base_direction", -1)) * yaw
    shoulder = float(k.get("shoulder_offset", 0)) + float(k.get("shoulder_direction", 1)) * t1
    elbow = float(k.get("elbow_offset", 180)) + float(k.get("elbow_direction", -1)) * (-t2)
    return ArmTarget(base=base, shoulder=shoulder, elbow=elbow, reach=reach, height=z,
                     reachable=reachable, joint_deg=(t1, t2))
