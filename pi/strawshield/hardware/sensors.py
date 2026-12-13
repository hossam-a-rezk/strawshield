"""Environmental sensors (digital outputs of the LM393 comparator boards).

flame : KY-026 infrared flame sensor  -> emergency stop
rain  : YL-83 plate + FC-37 module    -> pause, protect electronics
dark  : LDR + LM393 module            -> low light warning (AI accuracy drops < 400 lux)
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

NAMES = ("flame", "rain", "dark")


class BaseSensors:
    def read(self) -> dict:
        raise NotImplementedError

    def close(self) -> None:
        pass


class GpioSensors(BaseSensors):
    def __init__(self, cfg: dict):
        from gpiozero import DigitalInputDevice

        self.devices = {}
        for name in NAMES:
            c = cfg[name]
            # pull_up=None: the modules drive the line themselves.
            self.devices[name] = DigitalInputDevice(c["pin"], pull_up=None,
                                                    active_state=bool(c.get("active_high", True)))
        log.info("sensors ready: %s", {n: cfg[n]["pin"] for n in NAMES})

    def read(self) -> dict:
        return {name: bool(dev.is_active) for name, dev in self.devices.items()}

    def close(self) -> None:
        for dev in self.devices.values():
            dev.close()


class SimSensors(BaseSensors):
    """Values are changed from the dashboard (simulation panel) or tests."""

    def __init__(self, cfg: dict | None = None):
        self.values = {n: False for n in NAMES}

    def set(self, **values) -> None:
        for k, v in values.items():
            if k in self.values:
                self.values[k] = bool(v)

    def read(self) -> dict:
        return dict(self.values)


def create_sensors(cfg: dict, sim: bool) -> BaseSensors:
    return SimSensors(cfg) if sim else GpioSensors(cfg)
