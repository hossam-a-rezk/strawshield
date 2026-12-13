"""Configuration loading."""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

PI_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PI_DIR / "config.yaml"


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    with open(cfg_path, "r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    if overrides:
        cfg = _merge(cfg, overrides)
    # Resolve the model path relative to the pi/ folder.
    model = cfg.get("vision", {}).get("model")
    if model and not Path(model).is_absolute():
        cfg["vision"]["model"] = str(PI_DIR / model)
    return cfg
