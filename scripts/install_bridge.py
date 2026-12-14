"""Build the bridge script with this machine's command table and install it.

Reads every command from Cubase's Key Commands.xml, embeds the list in
cubase/Claude_Bridge.js and copies the result into the MIDI Remote 'Local'
scripts folder. Cubase picks it up on 'Reload Scripts' or at startup.
"""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "cubase" / "Claude_Bridge.js"
SCRIPTS = Path.home() / "Documents" / "Steinberg" / "Cubase" / "MIDI Remote" / "Driver Scripts"
MARKER = "// @COMMANDS@"


def find_key_commands() -> Path | None:
    """The newest installed Cubase version's file, or the path given as the first argument."""
    if len(sys.argv) > 1:
        return Path(sys.argv[1])
    root = Path(os.environ.get("APPDATA", "")) / "Steinberg"

    def version(path: Path) -> int:
        digits = "".join(c for c in path.parent.name if c.isdigit())
        return int(digits[:-2] or 0)  # "Cubase 16_64" -> 16

    candidates = sorted(root.glob("Cubase *_64/Key Commands.xml"), key=version)
    return candidates[-1] if candidates else None


def read_commands(path: Path) -> list[list[str]]:
    commands: list[list[str]] = []
    categories = ET.parse(path).getroot().find("list[@name='Categories']")
    for category in categories if categories is not None else []:
        name = category.find("string[@name='Name']")
        entries = category.find("list[@name='Commands']")
        if name is None or entries is None:
            continue
        for entry in entries:
            command = entry.find("string[@name='Name']")
            if command is not None:
                commands.append([name.get("value"), command.get("value")])
    return commands


def main() -> int:
    if not SCRIPTS.is_dir():
        print(f"Cubase scripts folder not found: {SCRIPTS}")
        return 1
    key_commands = find_key_commands()
    if key_commands is None:
        print("Key Commands.xml not found; start Cubase once and retry.")
        return 1
    commands = read_commands(key_commands)
    lines = SOURCE.read_text(encoding="utf-8").split("\n")
    marked = [i for i, line in enumerate(lines) if line.rstrip().endswith(MARKER)]
    if len(marked) != 1:
        print(f"Expected exactly one '{MARKER}' line in {SOURCE}")
        return 1
    lines[marked[0]] = "var COMMANDS = " + json.dumps(commands, ensure_ascii=True, separators=(",", ":"))
    target = SCRIPTS / "Local" / "Claude" / "Bridge" / "Claude_Bridge.js"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Installed {target} with {len(commands)} commands from {key_commands}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
