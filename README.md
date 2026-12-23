# p1s

Slice models and run prints on a Bambu Lab P1S from the command line, over the local network. Any project can use it: the project keeps its models and slicer profiles, and calls `p1s`.

```sh
p1s slice part.stl --profile pla.toml              # slices/part/part.gcode.3mf, with time and grams
p1s slice part.stl --profile pla.toml --rotate=-60,0,0 --set brim_width=8
p1s status                                         # state, progress, temperatures, loaded spools, errors
p1s snapshot                                       # camera frame
p1s print slices/part/part.gcode.3mf --spool A2 --dry-run   # every check, nothing sent
p1s print slices/part/part.gcode.3mf --spool A2
p1s watch                                          # follow the print, saving a camera frame every 2 min
p1s pause | resume | stop
```

`slice`, `print` and `status` take `--json` for scripts; warnings go to stderr.

## Setup

```sh
uv tool install --editable .     # puts p1s on the PATH; edits here take effect at once
```

- Slicing needs [Bambu Studio](https://flathub.org/apps/com.bambulab.BambuStudio), by default the Flathub package. That one can only read files in your home folder, so not `/tmp`.
- Printing needs the printer in **LAN-only Developer Mode** (Settings > Network on the printer). Without it, current firmware ignores start, pause and stop commands. Status, camera and uploads work in any mode.
- The printer is found by its LAN broadcast, and the access code is read from Bambu Studio's saved settings, so there is usually nothing to configure.

Everything can be overridden in `~/.config/p1s/config.toml` (see `DEFAULTS` in `src/p1s/config.py`), or with `BAMBU_HOST`, `BAMBU_SERIAL` and `BAMBU_ACCESS_CODE`:

```toml
[connection]
host = "192.168.1.50"
[printer]
timelapse = true
```

Camera frames and the printer's last address are kept in `~/.local/state/p1s/`.

## Slicer profiles

A profile names Bambu Studio presets and overrides them with Bambu's own setting keys. Misspelled keys fail the slice.

```toml
description = "PLA Basic, supports from the plate only"
printer = "Bambu Lab P1S 0.4 nozzle"
process = "0.20mm Standard @BBL X1C"      # the P1S uses the X1C process presets
filament = "Bambu PLA Basic @BBL P1S 0.4 nozzle"

[process_overrides]
curr_bed_type = "Textured PEI Plate"
wall_loops = 4
enable_support = 1

[filament_overrides]
```

## Checks

- **Tipping:** each slice estimates how far the part can lean before it falls over, and warns below 20 degrees. It is optimistic when supports make up most of the base, since parts break away from supports.
- **Before printing:** the printer is idle without errors, the nozzle matches, and the spool holds the sliced filament type. It cannot tell whether the plate is empty, or which color you meant, so pass `--spool` and check the plate. A snapshot can show that something is there, but not that nothing is: after a print the bed drops, and a part in the middle can be below the camera's view.
