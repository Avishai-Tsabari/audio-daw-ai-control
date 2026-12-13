"""Probe the live bridge: link, payload sizes, object roots and commands.

Run with Cubase open and a project loaded:  uv run python scripts/spike.py
Read-only except for the optional --command flag.
"""

from __future__ import annotations

import argparse
import json
import sys

from daw_ai_control.bridge import Bridge, BridgeError


def show(title: str, value) -> None:
    print(f"\n== {title}")
    print(json.dumps(value, indent=2, ensure_ascii=False)[:6000])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--command", type=int, help="trigger command table index (changes the project)")
    args = parser.parse_args()

    try:
        bridge = Bridge()
    except BridgeError as error:
        print(error)
        return 1

    try:
        for now in (True, False):
            try:
                result, ms = bridge.timed("ping", now=now)
                show(f"ping now={now} ({ms:.0f} ms)", result)
            except BridgeError as error:
                print(f"ping now={now} failed: {error}")

        # Single messages over ~1 KB stall the Windows MIDI output, so stay below.
        for size in (64, 1000, 4000, 16000):
            for chunk in (200, 500, 900):
                bridge.chunk = chunk
                try:
                    result, ms = bridge.timed("echo", n=size, pad="p" * size)
                    ok = len(result["filler"]) == size and result["got"] == size
                    print(f"echo {size:>6} bytes, chunk {chunk:>5}: {'ok' if ok else 'MISMATCH'} {ms:.0f} ms")
                except BridgeError as error:
                    print(f"echo {size:>6} bytes, chunk {chunk:>5}: FAILED {error}")
        bridge.chunk = 200

        for root in ("mix", "sel", "transport"):
            try:
                show(f"tree root={root}", bridge.request("tree", root=root, depth=2, max=60))
                show(f"params root={root}", bridge.request("params", root=root, count=12))
            except BridgeError as error:
                print(f"root {root} failed: {error}")

        if args.command is not None:
            show("command", bridge.request("cmd", i=args.command))
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
