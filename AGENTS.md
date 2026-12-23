# Agent notes

Read [README.md](README.md) first. Code is in `src/p1s/`: `cli.py`, `slicing.py` (Bambu Studio), `stability.py` (tip-over estimate), `stl.py` (rotation), `printer.py` (LAN protocols and pre-print checks), `config.py`.

- Keep it general: nothing about one project's parts. Those belong in that project's profiles and scripts.
- This repository is public. Never commit a serial number, access code, address or camera frame.
- Other projects call the `p1s` command, so keep its options, JSON keys and exit codes compatible.
- Only add printer commands that are safe unattended. No raw G-code, temperatures, axis moves or firmware.

Checks: `uv run python -m unittest discover -s tests`, `uv run mypy src tests`, `uv run ruff check .`. Tests use a fake printer. After changing `printer.py`, also run `p1s status` and `p1s print <file> --dry-run`; never start a real print as a test.
