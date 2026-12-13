"""Record a short test phrase onto a track through the live bridge.

Run with Cubase open and the transport stopped:
    uv run python scripts/try_record.py "Track name" --bar 5
Adds a one-bar part of four quarter notes. Undo it in Cubase with Ctrl+Z.
"""

from __future__ import annotations

import argparse
import json
import sys

from daw_ai_control.bridge import BridgeError
from daw_ai_control.cubase import Cubase


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("track")
    parser.add_argument("--bar", type=int, default=2)
    args = parser.parse_args()
    notes = [{"pitch": pitch, "start": beat, "length": 0.5, "velocity": 90}
             for beat, pitch in enumerate((60, 64, 67, 72))]
    try:
        print(json.dumps(Cubase().record_midi(args.track, notes, args.bar), indent=1))
    except BridgeError as error:
        print(f"Error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
