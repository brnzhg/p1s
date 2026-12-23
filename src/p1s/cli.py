"""``p1s``: slice models and run prints on a Bambu Lab P1S. Run ``p1s --help``."""

import argparse
import datetime
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import config, printer, slicing


def _angles(text: str) -> tuple[float, float, float]:
    values = [float(v) for v in text.split(",")]
    if len(values) != 3:
        raise argparse.ArgumentTypeError("expected x,y,z degrees")
    return values[0], values[1], values[2]


def _setting(text: str) -> tuple[str, str]:
    key, sep, value = text.partition("=")
    if not sep:
        raise argparse.ArgumentTypeError("expected KEY=VALUE")
    return key, value


def _spool(text: str) -> int:
    try:
        return printer.parse_spool(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _warn(lines: list[str]) -> None:
    for line in lines:
        print(f"warning: {line}", file=sys.stderr)


def cmd_slice(args: argparse.Namespace) -> int:
    profile = slicing.SlicerProfile.load(args.profile).with_process(dict(args.set))
    name = args.name or args.models[0].stem
    work = args.output or Path("slices") / name
    summary = slicing.slice_models(args.models, profile, work, name, args.rotate)
    _warn(summary["warnings"])
    if args.json:
        print(json.dumps(summary, indent=1))
    else:
        print(f"{summary['print_minutes']} min, {summary['filament_g']} g -> {work / summary['gcode_3mf']}")
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    slicing.open_in_gui(args.file)
    return 0


def cmd_print(args: argparse.Namespace) -> int:
    if not args.file.name.endswith(slicing.SUFFIX):
        raise ValueError(f"{args.file} is not a sliced {slicing.SUFFIX} file; run p1s slice first")
    job = printer.JobSettings.load()
    facts = printer.slice_facts(args.file)
    with printer.session() as session:
        checked = printer.plan(session.report, facts, args.spool or job.spools)
        _warn(checked.warnings)
        if checked.problems:
            raise RuntimeError("not printing: " + "; ".join(checked.problems))
        report: dict[str, Any] = {}
        if not args.dry_run:
            print(f"Uploading {args.file.name}", file=sys.stderr, flush=True)
            report = printer.start_print(session, args.file, args.file.name, job, checked.mapping)
    result = {
        "job": args.file.name.removesuffix(slicing.SUFFIX),
        "spool": checked.material,
        "started": not args.dry_run,
        "state": report.get("gcode_state"),
    }
    if args.json:
        print(json.dumps(result, indent=1))
    elif args.dry_run:
        print(f"Dry run: checks passed for {result['job']} in {result['spool']}; nothing sent")
    else:
        print(f"Started {result['job']} in {result['spool']}; printer is {result['state']}")
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    found = printer.discover(args.timeout)
    for p in found:
        print(f"{p.name} {p.model} serial {p.serial} at {p.host}, firmware {p.firmware}, mode {p.mode}")
    if not found:
        print("No printer announced itself")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    with printer.session() as session:
        summary = printer.summarize(session.report)
    print(json.dumps(summary, indent=1) if args.json else "\n".join(printer.status_lines(summary)))
    return 0


def _save_frame(session: printer.Printer, output: Path) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(printer.snapshot(session.conn))
    return output.resolve()


def cmd_snapshot(args: argparse.Namespace) -> int:
    with printer.session() as session:
        if args.light and printer.summarize(session.report)["lights"].get("chamber_light") != "on":
            session.set_light(True)
            time.sleep(3)
        output = args.output or config.state_dir() / f"snapshot-{datetime.datetime.now():%Y%m%d-%H%M%S}.jpg"
        print(_save_frame(session, output))
    return 0


REACHED = {"pause": {"PAUSE"}, "resume": {"RUNNING", "PREPARE"}, "stop": {"FAILED", "IDLE", "FINISH"}}


def cmd_control(args: argparse.Namespace) -> int:
    with printer.session() as session:
        session.command(args.action)
        report = session.wait_for(lambda r: r.get("gcode_state") in REACHED[args.action], 30)
    if report is None:
        raise RuntimeError(f"printer did not {args.action} within 30 s; is it in LAN-only Developer Mode?")
    print(f"Printer is {report['gcode_state']}")
    return 0


def cmd_light(args: argparse.Namespace) -> int:
    with printer.session() as session:
        session.set_light(args.state == "on")
    print(f"Chamber light {args.state}")
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    with printer.session() as session:
        return watch(session, args.output, args.every, args.timeout)


def watch(session: printer.Printer, folder: Path | None, every: float, timeout: float) -> int:
    """Follow the job, saving a frame each ``every`` minutes, until it ends or ``timeout`` hours pass."""
    report = session.report
    if report.get("gcode_state") not in printer.ACTIVE_STATES:
        print("\n".join(printer.status_lines(printer.summarize(report))))
        print("Nothing is printing")
        return 4
    job = str(report.get("subtask_name") or "job")
    folder = folder or config.state_dir() / job
    deadline = time.monotonic() + timeout * 3600
    while True:
        state = report.get("gcode_state")
        summary = printer.summarize(report)
        now = datetime.datetime.now()
        layer, total = summary["layer"]
        line = f"{now:%H:%M} {state} {summary['stage'] or ''}, layer {layer}/{total}, {summary['remaining_minutes']} min left"
        try:
            frame = _save_frame(session, folder / f"{now:%Y%m%d-%H%M%S}.jpg")
            (folder / "latest.jpg").write_bytes(frame.read_bytes())
            line += f", {frame}"
        except RuntimeError as error:
            line += f", no camera frame: {error}"
        print(line, flush=True)
        if state in printer.READY_STATES:
            print(f"{job} {'finished' if state == 'FINISH' else 'failed'}")
            return 0 if state == "FINISH" else 1
        if state == "PAUSE":
            print(f"{job} paused: {summary['stage']}, error {summary['error']}; needs attention")
            return 3
        if time.monotonic() > deadline:
            print("Stopped watching (timeout); the print continues")
            return 5
        report = session.wait_for(
            lambda r, before=state: r.get("gcode_state") != before, every * 60,  # type: ignore[misc]
        ) or session.report


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="p1s", description=__doc__)
    commands = root.add_subparsers(dest="action", required=True, metavar="command")

    def command(name: str, handler: Any, text: str) -> argparse.ArgumentParser:
        sub: argparse.ArgumentParser = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(handler=handler)
        return sub

    sub = command("slice", cmd_slice, "slice models onto one plate with Bambu Studio")
    sub.add_argument("models", nargs="+", type=Path, help="STL, 3MF or STEP; repeat one for more copies")
    sub.add_argument("--profile", type=Path, required=True, help="slicer profile TOML")
    sub.add_argument("--rotate", type=_angles, default=(0.0, 0.0, 0.0), metavar="X,Y,Z",
                     help="turn models first, degrees about X, then Y, then Z (binary STL only); "
                          "write --rotate=-60,0,0 when it starts with a minus")
    sub.add_argument("--set", type=_setting, action="append", default=[], metavar="KEY=VALUE",
                     help="override one process setting for this slice")
    sub.add_argument("--name", help="job name (default: the first model's)")
    sub.add_argument("-o", "--output", type=Path, help="folder for the slice (default: slices/<name>)")
    sub.add_argument("--json", action="store_true")

    sub = command("open", cmd_open, "open a file in Bambu Studio")
    sub.add_argument("file", type=Path)

    sub = command("print", cmd_print, "check the printer, upload a sliced file and start it")
    sub.add_argument("file", type=Path)
    sub.add_argument("--spool", type=_spool, action="append",
                     help="slot such as A2, or external; repeat per filament (default: match the type)")
    sub.add_argument("--dry-run", action="store_true", help="run the checks, send nothing")
    sub.add_argument("--json", action="store_true")

    sub = command("status", cmd_status, "state, progress, temperatures, spools, errors")
    sub.add_argument("--json", action="store_true")

    sub = command("snapshot", cmd_snapshot, "save a camera frame and print its path")
    sub.add_argument("-o", "--output", type=Path)
    sub.add_argument("--no-light", dest="light", action="store_false",
                     help="do not turn on the chamber light first")

    sub = command("watch", cmd_watch, "follow the print, saving camera frames, until it ends; "
                                      "exits 0 finished, 1 failed, 3 paused, 4 nothing printing, 5 timed out")
    sub.add_argument("--every", type=float, default=2, help="minutes between status lines and frames")
    sub.add_argument("--timeout", type=float, default=24, help="hours before giving up")
    sub.add_argument("-o", "--output", type=Path, help="folder for frames")

    command("pause", cmd_control, "pause the print")
    command("resume", cmd_control, "resume a paused print")
    command("stop", cmd_control, "cancel the print")
    sub = command("light", cmd_light, "turn the chamber light on or off")
    sub.add_argument("state", choices=["on", "off"])
    sub = command("discover", cmd_discover, "list printers announcing themselves on the LAN")
    sub.add_argument("--timeout", type=float, default=15)
    return root


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    try:
        sys.exit(args.handler(args))
    except (ValueError, RuntimeError, OSError) as error:
        sys.exit(f"error: {error}")


if __name__ == "__main__":
    main()
