"""Slice models with the Bambu Studio command line into printer-ready .gcode.3mf files.

A slicer profile is a TOML file, kept with the project whose parts it slices. It
names Bambu Studio system presets, plus overrides in Bambu's own setting keys::

    printer = "Bambu Lab P1S 0.4 nozzle"
    process = "0.20mm Standard @BBL X1C"
    filament = "Bambu PETG Basic @BBL X1C"

    [process_overrides]
    wall_loops = 4
    sparse_infill_density = "25%"

The command line does not follow a preset's ``inherits`` and ``include``
chain, so presets are flattened from Bambu Studio's system profile directory
first. Overrides are checked against the sliced project's settings. Each slice
keeps the exact preset files it used next to its output.
"""

import fcntl
import hashlib
import json
import re
import subprocess
import tomllib
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from difflib import get_close_matches
from functools import cache
from io import TextIOWrapper
from pathlib import Path
from typing import Any

from . import config, stability, stl

CATEGORIES = {"printer": "machine", "process": "process", "filament": "filament"}
SUFFIX = ".gcode.3mf"


@dataclass(frozen=True)
class SlicerProfile:
    name: str
    presets: dict[str, str]
    """printer, process and filament preset names."""
    overrides: dict[str, dict[str, Any]]
    """Per preset kind, Bambu setting key -> value."""
    description: str = ""

    @classmethod
    def load(cls, path: Path) -> "SlicerProfile":
        data = tomllib.loads(path.read_text())
        allowed = {"description", *CATEGORIES, *(f"{kind}_overrides" for kind in CATEGORIES)}
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"{path.name}: unknown keys {sorted(unknown)}")
        missing = [kind for kind in CATEGORIES if kind not in data]
        if missing:
            raise ValueError(f"{path.name}: missing presets {missing}")
        return cls(
            name=path.stem,
            presets={kind: data[kind] for kind in CATEGORIES},
            overrides={kind: dict(data.get(f"{kind}_overrides", {})) for kind in CATEGORIES},
            description=str(data.get("description", "")),
        )

    def with_process(self, extra: dict[str, Any]) -> "SlicerProfile":
        process = {**self.overrides["process"], **extra}
        return replace(self, overrides={**self.overrides, "process": process})


@cache
def _preset_index(category: str, root: Path) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for file in (root / category).glob("*.json"):
        try:
            name = json.loads(file.read_text()).get("name", file.stem)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        index[name] = file
    return index


def flatten_preset(category: str, name: str, root: Path) -> dict[str, Any]:
    """A system preset with its ``inherits`` parents and ``include`` templates merged in."""
    index = _preset_index(category, root)
    if name not in index:
        close = get_close_matches(name, index, n=3)
        raise ValueError(f"No {category} preset {name!r} in {root}; close: {close}")
    preset = json.loads(index[name].read_text())
    merged: dict[str, Any] = {}
    if preset.get("inherits"):
        merged.update(flatten_preset(category, preset["inherits"], root))
    for template in preset.get("include", []):
        included = flatten_preset(category, template, root)
        merged.update({k: v for k, v in included.items() if k not in ("name", "type")})
    merged.update(preset)
    for key in ("inherits", "include", "instantiation"):
        merged.pop(key, None)
    merged["name"] = name
    return merged


def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def apply_overrides(preset: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Overrides in Bambu's string encoding; list settings repeat a scalar per entry.

    Presets only list settings that differ from Bambu Studio's built-in
    defaults, so a key may be valid without appearing here; ``slice_models``
    checks every override against the sliced project's settings instead.
    """
    result = dict(preset)
    for key, value in overrides.items():
        current = preset.get(key)
        if isinstance(current, list):
            values = value if isinstance(value, list) else [value] * max(len(current), 1)
            result[key] = [_encode(v) for v in values]
        else:
            result[key] = [_encode(v) for v in value] if isinstance(value, list) else _encode(value)
    return result


def check_applied(applied: dict[str, Any], overrides: dict[str, dict[str, Any]]) -> None:
    """Fail if the sliced project does not carry every override, e.g. a misspelled key."""
    problems = []
    for key, value in (item for kind in overrides.values() for item in kind.items()):
        expected = [_encode(v) for v in value] if isinstance(value, list) else [_encode(value)]
        actual = applied.get(key)
        actual = actual if isinstance(actual, list) else [actual]
        if key not in applied:
            close = get_close_matches(key, applied, n=3)
            problems.append(f"{key!r} is not a Bambu Studio setting (close: {close})")
        elif actual[: len(expected)] != expected:
            problems.append(f"{key!r} sliced as {actual} instead of {expected}")
    if problems:
        raise RuntimeError("Slicer overrides not applied: " + "; ".join(problems))


def failure(log: str) -> str:
    """The line of Bambu Studio's output that says what went wrong."""
    lines = [line.strip() for line in log.splitlines() if line.strip()]
    for line in lines:
        if line.startswith("No such file"):
            return f"{line}. The Flathub Bambu Studio can only read files in your home folder"
    return lines[-1] if lines else "no output"


@contextmanager
def _one_at_a_time() -> Iterator[None]:
    """Bambu Studio fails to export when several copies start together, so they queue."""
    path = config.state_dir() / "slicer.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def slice_models(
    models: list[Path], profile: SlicerProfile, work: Path, name: str,
    rotate: tuple[float, float, float] = (0, 0, 0),
) -> dict[str, Any]:
    """Slice ``models`` onto one plate as ``work/<name>.gcode.3mf``; returns ``work/slice.json``.

    A model listed twice is printed twice. ``work`` is created if needed, and
    files from an earlier slice there are overwritten.
    """
    for model in models:
        if not model.is_file():
            raise FileNotFoundError(f"No model {model}")
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = work / f"{name}{SUFFIX}"
    for stale in (output, work / "result.json", work / "slice.json"):
        stale.unlink(missing_ok=True)

    sources = [m.resolve() for m in models]
    if any(rotate):
        turned = {m: work / f"rotated-{i}-{m.stem}.stl" for i, m in enumerate(dict.fromkeys(sources))}
        for source, target in turned.items():
            stl.rotate(source, target, rotate)
        sources = [turned[m] for m in sources]

    slicer = config.load()["slicer"]
    root = Path(slicer["profiles"]).expanduser()
    files: dict[str, Path] = {}
    for kind, category in CATEGORIES.items():
        preset = flatten_preset(category, profile.presets[kind], root)
        files[kind] = work / f"{kind}.json"
        files[kind].write_text(json.dumps(apply_overrides(preset, profile.overrides[kind]), indent=1))

    command = [
        *slicer["command"],
        "--slice", "0", "--arrange", "1", "--orient", "0", "--allow-rotations",
        "--load-settings", f"{files['printer']};{files['process']}",
        "--load-filaments", str(files["filament"]),
        "--outputdir", str(work), "--export-3mf", output.name,
        *map(str, sources),
    ]
    with _one_at_a_time():
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    log = work / "slicer.log"
    log.write_text(done.stdout + done.stderr)
    result_file = work / "result.json"
    result = json.loads(result_file.read_text()) if result_file.is_file() else {}
    if done.returncode != 0 or result.get("return_code", -1) != 0 or not output.is_file():
        message = result.get("error_string") or failure(done.stdout + done.stderr)
        raise RuntimeError(f"Slicing {name} failed: {message} (see {log})")

    with zipfile.ZipFile(output) as archive:
        check_applied(json.loads(archive.read("Metadata/project_settings.config")), profile.overrides)
        application = re.search(
            r'name="Application">([^<]+)<', archive.read("3D/3dmodel.model").decode(errors="replace"),
        )
        with archive.open("Metadata/plate_1.gcode") as gcode:
            balance = stability.measure(TextIOWrapper(gcode, errors="replace"))
    plates = result.get("sliced_plates", [])
    warnings = [" ".join(p["warning_message"].split()) for p in plates if p.get("warning_message")]
    if len(plates) > 1:
        warnings.append(f"the models need {len(plates)} plates; only the first is printed")
    if balance and not balance.steady:
        warnings.append(
            f"may tip over: {balance.height_mm:g} mm tall on a {balance.base_mm[0]:g} x "
            f"{balance.base_mm[1]:g} mm base, tips at {balance.tip_angle:g} degrees"
        )
    summary = {
        "name": name,
        "models": [m.name for m in models],
        "rotate": list(rotate),
        "profile": profile.name,
        "slicer_version": application.group(1) if application else "unknown",
        "presets": profile.presets,
        "overrides": profile.overrides,
        "print_minutes": round(sum(p.get("main_predication", 0) for p in plates) / 60, 1),
        "filament_g": round(sum(
            f.get("total_used_g", 0) for p in plates for f in p.get("filaments", [])
        ), 2),
        "stability": balance.summary() if balance else None,
        "warnings": warnings,
        "gcode_3mf": output.name,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    (work / "slice.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def open_in_gui(file: Path) -> None:
    """Open a file in Bambu Studio."""
    subprocess.Popen(
        [*config.load()["slicer"]["gui"], str(file.resolve())],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
