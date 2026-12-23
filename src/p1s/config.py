"""Machine-local settings: ``~/.config/p1s/config.toml``, all optional, over the defaults here."""

import os
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, dict[str, Any]] = {
    "slicer": {
        "command": ["flatpak", "run", "--command=bambu-studio", "com.bambulab.BambuStudio"],
        "gui": ["flatpak", "run", "com.bambulab.BambuStudio"],
        "profiles": "~/.var/app/com.bambulab.BambuStudio/config/BambuStudio/system/BBL",
    },
    "printer": {
        "spools": "auto",
        "file_url": "file:///sdcard/{file}",
        "bed_leveling": True,
        "flow_calibration": True,
        "vibration_calibration": True,
        "timelapse": False,
    },
    "connection": {"host": "", "serial": "", "access_code": ""},
}


def _xdg(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / default) / "p1s"


def config_file() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "config.toml"


def state_dir() -> Path:
    """Camera frames and the printer's last known address."""
    return _xdg("XDG_STATE_HOME", ".local/state")


@cache
def load() -> dict[str, dict[str, Any]]:
    path = config_file()
    data = tomllib.loads(path.read_text()) if path.is_file() else {}
    merged = {name: dict(table) for name, table in DEFAULTS.items()}
    for name, table in data.items():
        unknown = set(table) - set(DEFAULTS.get(name, {})) if isinstance(table, dict) else {name}
        if name not in DEFAULTS or unknown:
            raise ValueError(f"{path}: unknown settings {sorted(unknown) or [name]} in [{name}]")
        merged[name].update(table)
    return merged
