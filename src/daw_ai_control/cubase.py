"""High-level Cubase operations built on the bridge's generic object access."""

from __future__ import annotations

import re
import time

from .bridge import Bridge, BridgeError

# Parameter tags observed in Cubase 16. They identify a parameter within one
# object type, so the same number means different things on different objects.
CHANNEL = {"name": 1024, "volume": 1025, "mute": 1027, "solo": 1028, "selected": 4000,
           "monitor": 4001, "record_enable": 4002, "read": 4014, "write": 4013, "output": 4102}
PAN = 4201
SLOT = {"on": 4098, "bypass": 4102, "plugin": 4125}
SEND = {"on": 4096, "level": 4097, "pre": 4098, "target": 4099}
TRANSPORT = {"playing": 4015, "stopped": 4016, "recording": 4019, "cycle": 4022,
             "position": 4023, "time": 4101, "left_locator": 4030, "right_locator": 4031,
             "signature": 4027, "metronome": 4099, "precount": 4100}
TRANSPORT_COMMANDS = {
    "play": ("Transport", "Start"),
    "stop": ("Transport", "Stop"),
    "record": ("Transport", "Record"),
    "return_to_zero": ("Transport", "Return to Zero"),
    "goto_end": ("Transport", "Goto End"),
    "rewind": ("Transport", "Rewind"),
    "forward": ("Transport", "Forward"),
    "to_left_locator": ("Transport", "To Left Locator"),
    "to_right_locator": ("Transport", "To Right Locator"),
}
_MOVE = "Move Selected Tracks/Channels to {} Available Position"
MOVE_COMMANDS = {"up": _MOVE.format("Previous"), "down": _MOVE.format("Next"),
                 "top": _MOVE.format("First"), "bottom": _MOVE.format("Last")}
MUTATING_OPS ={"cmd", "set", "setplugin"}
SETUP_HINT = ("Check that loopMIDI is running with ports 'ClaudeToCubase' and 'CubaseToClaude', "
              "Cubase is open with a project loaded and no dialog is waiting, and the "
              "'Claude Bridge' device shows in the MIDI Remote tab.")
RISKY_COMMAND = re.compile(r"\b(quit|close|revert)\b", re.IGNORECASE)


class Cubase:
    def __init__(self) -> None:
        self._bridge: Bridge | None = None
        self._commands: list[list[str]] | None = None

    def call(self, op: str, timeout: float = 5.0, **fields):
        """Send a request. Reads are retried once on a fresh connection; a
        change that got no reply is never resent, because Cubase may still
        run it once it is free (for example after a dialog closes)."""
        for attempt in (0, 1):
            try:
                if self._bridge is None:
                    self._bridge = Bridge(chunk=500)
            except BridgeError as error:
                raise BridgeError(f"{error}. {SETUP_HINT}") from None
            try:
                return self._bridge.request(op, timeout=timeout, **fields)
            except BridgeError as error:
                if "no reply" not in str(error):
                    raise
                self.reset()
                if op in MUTATING_OPS:
                    raise BridgeError(
                        f"Cubase did not answer '{op}' within {timeout:.0f}s. It may be busy or showing "
                        "a dialog, and the change may still be applied when it is free. Check the "
                        "current state before sending it again."
                    ) from None
                if attempt == 1:
                    raise BridgeError(f"{error}. {SETUP_HINT}") from None
        raise AssertionError("unreachable")

    def reset(self) -> None:
        if self._bridge is not None:
            try:
                self._bridge.close()
            except Exception:
                pass
        self._bridge = None

    # -- status -------------------------------------------------------------

    def status(self) -> dict:
        info = self.call("ping")
        return {
            "app": f"{info['app']} {info['appVersion']}",
            "bridge": info["bridge"],
            "commands": info["commands"],
            "loadErrors": info["loadErrors"][:10],
            "transport": self.transport(),
            "channels": len(self.channels()),
        }

    def transport(self) -> dict:
        tree = self.call("tree", root="transport", depth=0, tags=list(TRANSPORT.values()))
        values = tree.get("p", {})
        state = {name: values.get(str(tag)) for name, tag in TRANSPORT.items()}
        # The "stopped" flag stays on during playback, so it is left out.
        del state["stopped"]
        return state

    # -- channels -----------------------------------------------------------

    def channels(self) -> list[dict]:
        rows = self.call("channels", root="mix", tags=list(CHANNEL.values()), timeout=15.0)
        out = []
        for row in rows:
            entry = {"id": row["id"], "name": row["title"], "type": row["type"], "pan": row.get("pan")}
            for name, tag in CHANNEL.items():
                if name != "name" and str(tag) in row["p"]:
                    entry[name] = row["p"][str(tag)]
            entry["_panner"] = row.get("panner")
            out.append(entry)
        return out

    def find_channel(self, channel: str | int) -> dict:
        rows = self.channels()
        text = str(channel).strip()
        if text.isdigit():
            for row in rows:
                if row["id"] == int(text):
                    return row
        lowered = text.lower()
        exact = [r for r in rows if r["name"].lower() == lowered]
        partial = [r for r in rows if lowered in r["name"].lower()]
        matches = exact or partial
        if len(matches) == 1:
            return matches[0]
        names = [f"{r['name']} (id {r['id']})" for r in (matches or rows)]
        problem = "matches several channels" if matches else "matches no channel"
        raise BridgeError(f"'{channel}' {problem}. Candidates: {names}")

    def channel_detail(self, channel: str | int) -> dict:
        row = self.find_channel(channel)
        tags = sorted(set(SLOT.values()) | set(SEND.values()))
        tree = self.call("tree", root="mix", id=row["id"], depth=2, max=400, tags=tags, timeout=10.0)
        detail = {k: v for k, v in row.items() if not k.startswith("_")}
        detail["sections"] = []
        for kid in tree.get("kids", []):
            section = {"id": kid["id"], "name": kid["title"], "type": kid["type"]}
            slots = kid.get("kids", [])
            if kid["type"] in ("Inserts", "Strips"):
                # Occupied slots only; empty ones are summarized by the first free id.
                section["slots"] = [
                    {"id": s["id"], "slot": s["title"], "plugin": s["p"].get(str(SLOT["plugin"])),
                     "on": s["p"].get(str(SLOT["on"])), "bypass": s["p"].get(str(SLOT["bypass"]))}
                    for s in slots
                    if s["children"]
                ]
                empty = [s["id"] for s in slots if not s["children"]]
                if kid["type"] == "Inserts":
                    section["free_slots"] = len(empty)
                    section["first_free_slot_id"] = empty[0] if empty else None
            elif kid["type"] == "Sends":
                section["slots"] = [
                    {"id": s["id"], "slot": s["title"], "target": s["p"].get(str(SEND["target"])),
                     "on": s["p"].get(str(SEND["on"])), "level": s["p"].get(str(SEND["level"]))}
                    for s in slots
                    if s["p"].get(str(SEND["target"])) not in (None, "", "No Bus")
                ]
            detail["sections"].append(section)
        return detail

    def set_channel(self, channel: str | int, **changes) -> dict:
        row = self.find_channel(channel)
        applied = {}
        for name, value in changes.items():
            if value is None:
                continue
            if name == "pan":
                if not row["_panner"]:
                    raise BridgeError(f"channel '{row['name']}' has no panner")
                applied[name] = self.set_value(row["_panner"], PAN, value)
            else:
                applied[name] = self.set_value(row["id"], CHANNEL[name], value)
        return {"channel": row["name"], "now": applied}

    # -- track order --------------------------------------------------------

    def move_channel(self, channel: str | int, to: str | None = None,
                     before: str | int | None = None, after: str | int | None = None) -> dict:
        """Move one track by selecting it and firing Cubase's move commands,
        checking the resulting order after every step."""
        if sum(x is not None for x in (to, before, after)) != 1:
            raise BridgeError("give exactly one of: to, before, after")
        if to is not None and to not in MOVE_COMMANDS:
            raise BridgeError(f"unknown destination '{to}'. Use one of {sorted(MOVE_COMMANDS)}")
        rows = self.channels()
        target = self.find_channel(channel)["id"]
        anchor = None if to is not None else self.find_channel(before if before is not None else after)["id"]
        if anchor == target:
            raise BridgeError("a track cannot be moved relative to itself")
        start = [r["id"] for r in rows]
        was_selected = [r["id"] for r in rows if r.get("selected") == "On"]

        def order() -> list[int]:
            return [r["id"] for r in self.channels()]

        def step(direction: str, current: list[int]) -> list[int]:
            result = self.run_command("Project", MOVE_COMMANDS[direction])
            if not result["triggered"]:
                raise BridgeError("Cubase cannot move this track here (the project window may not have focus)")
            deadline = time.monotonic() + 1.5  # the move lands shortly after the command
            while time.monotonic() < deadline:
                time.sleep(0.1)
                now = order()
                if now != current:
                    return now
            return current

        def gap(current: list[int]) -> int:
            """Steps the target is away from its place next to the anchor; negative means move up."""
            others = [i for i in current if i != target]
            want = others.index(anchor) + (0 if before is not None else 1)
            return want - current.index(target)

        # Selecting one channel deselects the others, so the command moves only this track.
        self.set_value(target, CHANNEL["selected"], True)
        try:
            current = start
            if to is not None:
                current = step(to, current)
            else:
                for _ in range(len(start) + 2):
                    distance = gap(current)
                    if distance == 0:
                        break
                    moved = step("up" if distance < 0 else "down", current)
                    # Stop at a boundary, or when a step jumps past the place asked for.
                    if moved == current or abs(gap(moved)) >= abs(distance):
                        current = moved
                        break
                    current = moved
        finally:
            if was_selected and was_selected[0] != target:
                self.set_value(was_selected[0], CHANNEL["selected"], True)
        names = {r["id"]: r["name"] for r in rows}
        reached = to is not None or gap(current) == 0
        out = {"moved": current != start, "order": [names[i] for i in current]}
        if to is None and not reached:
            out["note"] = "Cubase would not place the track exactly there; this is the closest position reached."
        return out

    # -- generic objects ----------------------------------------------------

    def set_value(self, object_id: int, tag: int, value, root: str = "mix") -> str:
        """Set by display text ("-6.0", "On") or by normalized number (0..1)."""
        if isinstance(value, bool):
            value = 1.0 if value else 0.0
        if isinstance(value, str):
            result = self.call("set", root=root, id=object_id, tag=tag, display=value)
        else:
            result = self.call("set", root=root, id=object_id, tag=tag, value=float(value))
        return result["display"]

    def parameters(self, object_id: int, search: str = "", offset: int = 0, limit: int = 40,
                   root: str = "mix") -> dict:
        found, total, start = [], None, 0
        needle = search.lower()
        while total is None or start < total:
            page = self.call("params", root=root, id=object_id, count=40, timeout=10.0, **{"from": start})
            total = page["total"]
            for p in page["params"]:
                if needle in str(p["title"]).lower():
                    found.append({"tag": p["tag"], "title": p["title"], "display": p["display"],
                                  "units": p["units"], "value": round(p["value"], 4)
                                  if isinstance(p["value"], (int, float)) else p["value"]})
            start += 40
            if not needle and len(found) >= offset + limit:
                break
        return {"total": total if not needle else len(found), "offset": offset,
                "parameters": found[offset:offset + limit]}

    def resolve_tag(self, object_id: int, parameter: str | int, root: str = "mix") -> int:
        text = str(parameter).strip()
        if text.lstrip("-").isdigit():
            return int(text)
        matches = self.parameters(object_id, search=text, limit=200, root=root)["parameters"]
        exact = [p for p in matches if p["title"].lower() == text.lower()]
        chosen = exact or matches
        if len(chosen) != 1:
            titles = [p["title"] for p in chosen][:30]
            raise BridgeError(f"parameter '{parameter}' is not unique on object {object_id}: {titles}")
        return chosen[0]["tag"]

    # -- commands -----------------------------------------------------------

    def commands(self) -> list[list[str]]:
        if self._commands is None:
            collected: list[list[str]] = []
            total = None
            while total is None or len(collected) < total:
                page = self.call("cmds", count=150, timeout=10.0, **{"from": len(collected)})
                total = page["total"]
                if not page["commands"]:
                    break
                collected.extend(page["commands"])
            self._commands = collected
        return self._commands

    def search_commands(self, query: str, limit: int = 40) -> dict:
        words = query.lower().split()
        hits = [c for c in self.commands() if all(w in f"{c[0]} {c[1]}".lower() for w in words)]
        return {"matched": len(hits), "commands": [{"category": c[0], "name": c[1]} for c in hits[:limit]]}

    def run_command(self, category: str, name: str, confirm: bool = False) -> dict:
        if category == "File" and RISKY_COMMAND.search(name) and not confirm:
            raise BridgeError(
                f"'{category} / {name}' can close the project or discard work. "
                "Ask the user, then call again with confirm=true."
            )
        result = self.call("cmd", category=category, name=name)
        if result["canPerform"] is False:
            result["note"] = "Cubase reports this command cannot run in the current context."
        return result
