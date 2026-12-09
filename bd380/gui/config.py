"""Configuration persistence for the GUI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _config_path() -> Path:
    """Get the config file path."""
    config_dir = Path.home() / ".config" / "bd380"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir / "gui_config.json"


def load_config() -> dict[str, Any]:
    """Load configuration from disk."""
    path = _config_path()
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_config(config: dict[str, Any]) -> None:
    """Save configuration to disk."""
    path = _config_path()
    try:
        path.write_text(json.dumps(config, indent=2))
    except OSError:
        pass


def get_last_device() -> tuple[str, str] | None:
    """Get the last used device (address, name) or None."""
    config = load_config()
    addr = config.get("last_device_address")
    name = config.get("last_device_name", "Last Device")
    if addr:
        return (addr, name)
    return None


def save_last_device(address: str, name: str) -> None:
    """Save the last used device."""
    config = load_config()
    config["last_device_address"] = address
    config["last_device_name"] = name
    save_config(config)


def get_discharge_settings() -> tuple[float, float, int]:
    """Get saved discharge settings (current_A, cutoff_V, timeout_s)."""
    config = load_config()
    current = config.get("discharge_current_A", 1.5)
    cutoff = config.get("discharge_cutoff_V", 10.5)
    timeout = config.get("discharge_timeout_s", 14400)
    return (current, cutoff, timeout)


def save_discharge_settings(current_A: float, cutoff_V: float, timeout_s: int) -> None:
    """Save discharge settings."""
    config = load_config()
    config["discharge_current_A"] = current_A
    config["discharge_cutoff_V"] = cutoff_V
    config["discharge_timeout_s"] = timeout_s
    save_config(config)


def get_setting(key: str, default: Any = None) -> Any:
    """Read a single GUI setting."""
    return load_config().get(key, default)


def set_setting(key: str, value: Any) -> None:
    """Persist a single GUI setting."""
    config = load_config()
    config[key] = value
    save_config(config)
