"""MCP server exposing Cubase control tools over stdio."""

from __future__ import annotations

import json
import time

from mcp.server.mcpserver import MCPServer

from . import mediabay
from .bridge import BridgeError
from .cubase import TRANSPORT, TRANSPORT_COMMANDS, Cubase
from .mediabay import MediaBayError

INSTRUCTIONS = """Controls a running Cubase through a MIDI Remote bridge script.

The mixer is a tree of objects with numeric ids: channels contain sections
(Inserts, Sends, Strip, Panner, ...), sections contain slots, slots contain
plug-ins. Ids are only valid for the current Cubase session, so look them up
with list_channels / get_channel / browse before using them.

Parameters take either display text exactly as Cubase shows it ("-6.0", "On",
"L20") or a normalized number from 0 to 1. Anything Cubase can bind to a key
can be triggered with run_command; use search_commands to find the exact name.

Limits: timeline content (notes, audio events, parts) cannot be read or edited.
The one way to add notes is record_midi, which plays them into a track in real
time while Cubase records. Commands that open a dialog stop at the dialog for
the user to complete.
Changes go to the user's real project; they are undoable in Cubase.

search_media finds samples, loops and presets in the user's MediaBay. It can
not put them into the project: give the user the exact name to find in
MediaBay, or the file path for loose files."""

server = MCPServer("cubase", instructions=INSTRUCTIONS)
cubase = Cubase()


def reply(build) -> str:
    try:
        return json.dumps(build(), ensure_ascii=False, indent=1)
    except (BridgeError, MediaBayError) as error:
        return f"Error: {error}"


@server.tool()
def cubase_status() -> str:
    """Check the link to Cubase and summarize the open project: app version,
    transport state and position, and the number of mixer channels."""
    return reply(cubase.status)


@server.tool()
def list_channels() -> str:
    """List every mixer channel with id, name, type, volume (dB), pan, mute,
    solo, record-enable, monitor, selection and output routing."""
    return reply(lambda: [{k: v for k, v in row.items() if not k.startswith("_")}
                          for row in cubase.channels()])


@server.tool()
def get_channel(channel: str) -> str:
    """Show one channel in detail: its settings plus its sections with insert
    slots (plug-in names, on/bypass) and sends (target, level).

    channel: channel name (case-insensitive, unique part is enough) or id.
    """
    return reply(lambda: cubase.channel_detail(channel))


@server.tool()
def set_channel(
    channel: str,
    volume: str | None = None,
    pan: str | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    record_enable: bool | None = None,
    monitor: bool | None = None,
    selected: bool | None = None,
) -> str:
    """Change settings on one mixer channel. Only the given fields change.

    channel: channel name or id.
    volume: fader level in dB as text, e.g. "-6.0" or "0".
    pan: position as Cubase displays it, e.g. "C", "L50", "R100".
    """
    return reply(lambda: cubase.set_channel(
        channel, volume=volume, pan=pan, mute=mute, solo=solo,
        record_enable=record_enable, monitor=monitor, selected=selected))


@server.tool()
def move_track(
    channel: str,
    to: str | None = None,
    before: str | None = None,
    after: str | None = None,
) -> str:
    """Change a track's place in the track list (and mixer). Give exactly one
    destination. Returns the resulting order; call it once per track to build
    a full new order. Input and output channels keep their own zone.

    channel: name or id of the track to move.
    to: "up" or "down" (one place), "top" or "bottom".
    before / after: name or id of another track to place it next to.
    """
    return reply(lambda: cubase.move_channel(channel, to=to, before=before, after=after))


@server.tool()
def browse(object_id: int | None = None, depth: int = 1) -> str:
    """Walk the mixer object tree: returns the object and its children down to
    `depth`, each with id, title, type and parameter count. Omit object_id to
    start at the mixer root. Use it to find sections, slots and plug-ins."""
    def build():
        fields = {"root": "mix", "depth": max(0, min(depth, 4)), "max": 400}
        if object_id is not None:
            fields["id"] = object_id
        return cubase.call("tree", timeout=15.0, **fields)
    return reply(build)


@server.tool()
def list_parameters(object_id: int, search: str = "", offset: int = 0, limit: int = 40) -> str:
    """List parameters of any mixer object (channel, section, slot, plug-in)
    with tag, title, displayed value, units and normalized value.

    search: optional text to filter parameter titles.
    """
    return reply(lambda: cubase.parameters(object_id, search, offset, limit))


@server.tool()
def set_parameter(object_id: int, parameter: str, value: str | float) -> str:
    """Set one parameter on any mixer object, including plug-in parameters.

    parameter: the parameter's tag number or its title.
    value: display text as Cubase shows it, or a normalized number 0..1.
    Returns the value Cubase displays afterwards.
    """
    def build():
        tag = cubase.resolve_tag(object_id, parameter)
        return {"tag": tag, "now": cubase.set_value(object_id, tag, value)}
    return reply(build)


@server.tool()
def get_transport() -> str:
    """Read transport state: playing, recording, cycle, position (bars and
    time), locators, time signature, metronome."""
    return reply(cubase.transport)


@server.tool()
def transport(action: str) -> str:
    """Run a transport action: play, stop, record, return_to_zero, goto_end,
    rewind, forward, to_left_locator, to_right_locator."""
    def build():
        if action not in TRANSPORT_COMMANDS:
            raise BridgeError(f"unknown action '{action}'. Use one of {sorted(TRANSPORT_COMMANDS)}")
        category, name = TRANSPORT_COMMANDS[action]
        cubase.run_command(category, name)
        time.sleep(0.2)  # Cubase updates the transport state shortly after the command
        return cubase.transport()
    return reply(build)


@server.tool()
def set_transport(
    position: str | None = None,
    left_locator: str | None = None,
    right_locator: str | None = None,
    cycle: bool | None = None,
    metronome: bool | None = None,
) -> str:
    """Move the project cursor or locators and toggle cycle or metronome.

    position, left_locator, right_locator: bars-and-beats text in Cubase's
    display format, e.g. "5.1.1.0".
    """
    def build():
        base = cubase.call("node", root="transport")["id"]
        changes = {"position": position, "left_locator": left_locator,
                   "right_locator": right_locator, "cycle": cycle, "metronome": metronome}
        for name, value in changes.items():
            if value is not None:
                cubase.set_value(base, TRANSPORT[name], value, root="transport")
        return cubase.transport()
    return reply(build)


@server.tool()
def record_midi(channel: str, notes: list[dict], start_bar: int = 1) -> str:
    """Write notes onto an instrument or MIDI track by playing them into
    Cubase while it records. Runs in real time: 8 bars take as long as 8 bars
    play, up to 120 seconds per call. The transport must be stopped. Cubase
    creates a new part; existing parts are not edited. Timing is close but
    not sample-exact, so suggest quantizing the part afterwards. The part
    covers whole bars: recording stops just before the bar line after the
    last note, and a note that reaches that line is cut slightly short.
    From bar 2 on, Cubase plays one bar of run-up and punches in at start_bar
    (the left locator and punch-in are set for the take and put back after).

    channel: name or id of the track to record on. Its MIDI input must be
        "All MIDI Inputs" (the Cubase default).
    notes: list of {"pitch": 0-127 (60 = middle C), "start": beats,
        "length": beats, "velocity": 1-127 (optional, default 100)}. Beats are
        quarter notes counted from the downbeat of start_bar, so 0 is the
        downbeat and 0.5 is an eighth note later.
    start_bar: bar where beat 0 falls. Use 2 or later when possible: at bar 1
        there is no run-up and the first notes can land late.
    """
    return reply(lambda: cubase.record_midi(channel, notes, start_bar))


@server.tool()
def search_media(text: str = "", media_type: str = "", category: str = "", style: str = "",
                 key: str = "", tempo_min: float | None = None, tempo_max: float | None = None,
                 limit: int = 25) -> str:
    """Search the user's MediaBay (samples, loops, MIDI loops, presets) by
    name and tags. Reads MediaBay's index file directly; Cubase need not be
    running. Results are sorted by rating, then name.

    text: words that must all appear in the name, category, style, character
        or library (e.g. "dark kick").
    media_type: audio, midi_loop, midi, preset, track_preset, fx_chain,
        strip_preset, pattern, chord_pads or groove_agent.
    category: e.g. "Bass", "Drum&Perc", "Kick Drum", "Synth Lead".
    style: e.g. "Electronica/Dance", "Techno".
    key: root note such as "G#" or "Bb". The key holds no major/minor; many
        items carry "Major" or "Minor" in their character, so add the word
        to text (e.g. key="G#", text="minor").
    tempo_min, tempo_max: BPM range.
    limit: results to return, up to 100.

    Each result has a location: a file path for loose files on disk, or
    "library" for content inside Steinberg sound libraries, which only
    MediaBay can open. Nothing is inserted into the project: tell the user the
    exact name to search for in MediaBay. The index can list items that are
    no longer installed.
    """
    return reply(lambda: mediabay.search(text or None, media_type or None, category or None,
                                         style or None, key or None, tempo_min, tempo_max, limit))


@server.tool()
def search_commands(query: str, limit: int = 40) -> str:
    """Find Cubase key commands by words in their category or name, e.g.
    "render in place", "add track audio", "quantize". Returns exact
    category and name pairs for run_command."""
    return reply(lambda: cubase.search_commands(query, limit))


@server.tool()
def run_command(category: str, name: str, confirm: bool = False) -> str:
    """Trigger a Cubase key command by its exact category and name (from
    search_commands). It acts on the current selection and focus, like
    pressing the shortcut. Commands that open a dialog wait for the user.

    confirm: required for commands that can close the project or discard
    work; ask the user before setting it.
    """
    return reply(lambda: cubase.run_command(category, name, confirm))


@server.tool()
def search_plugins(slot_id: int, query: str = "", limit: int = 25) -> str:
    """Search the plug-ins that can be loaded into an insert or instrument
    slot, by name, vendor or category. Returns each plug-in's uid for
    load_plugin.

    slot_id: id of a slot object (see get_channel).
    """
    return reply(lambda: cubase.call("plugins", root="mix", id=slot_id, q=query,
                                     count=limit, timeout=20.0))


@server.tool()
def load_plugin(slot_id: int, plugin_uid: str, replace: bool = False) -> str:
    """Load a plug-in into a slot. An occupied slot is only overwritten when
    replace is true, which discards that plug-in's settings.

    slot_id: id of the slot (see get_channel). plugin_uid: from search_plugins.
    """
    def build():
        slot = cubase.call("node", root="mix", id=slot_id)
        if slot["children"] and not replace:
            raise BridgeError("slot is occupied; confirm with the user, then pass replace=true")
        result = cubase.call("setplugin", root="mix", id=slot_id, uid=plugin_uid,
                             discard=replace, timeout=30.0)
        after = cubase.call("tree", root="mix", id=slot_id, depth=1)
        return {"loaded": result["ok"], "slot": after}
    return reply(build)


@server.tool()
def remove_plugin(slot_id: int) -> str:
    """Empty a slot, discarding the plug-in in it and its settings. Confirm
    with the user first."""
    return reply(lambda: cubase.call("setplugin", root="mix", id=slot_id, timeout=30.0))


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
