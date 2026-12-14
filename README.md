# audio-daw-ai-control

Control a running Cubase from an AI assistant. A small MIDI Remote script runs
inside Cubase and talks to an [MCP](https://modelcontextprotocol.io) server on
your machine, so any MCP-capable client (Claude Code, Codex, and others) can
read and change the mixer, drive the transport, load plug-ins and trigger any
Cubase key command.

The server makes no calls to any AI model; it only exposes tools. Which model
drives it is up to your client.

**Status:** early. Tested only with Cubase Pro 16.0.5 on Windows 10, driven
from Claude Code.

## What you can ask for

Once connected, talk in plain language:

- "Check the Cubase connection"
- "What's in my project?"
- "Pull the bass down 3 dB and pan the bongos a bit left"
- "Mute everything except drums and bass"
- "Put a compressor on the vocal chops"
- "Set the locators to bars 5-9 and turn on cycle"
- "Render the selected part in place"
- "Record a four-bar house stab pattern in A minor on the stabs track, from bar 5"
- "Find bass loops in MediaBay around 140 BPM in G# minor"

## Limits

- **No timeline access.** Notes, parts and audio events cannot be read or
  edited. Cubase's MIDI Remote API does not expose them.
- **Notes are written by recording.** The one way to add notes is
  `record_midi`, which plays them into a track while Cubase records. It runs
  in real time (8 bars take as long as 8 bars play), needs the transport
  stopped, assumes a constant tempo across the recorded bars, and its timing
  is close but not exact, so quantize the new part if it matters. The track's
  MIDI input must be "All MIDI Inputs", and the transport's time displays must
  be Bars+Beats (primary) and Seconds (secondary).
- **MediaBay is search-only.** `search_media` finds samples, loops and
  presets by name and tags, but cannot put them into the project; you drag
  in the one it names.
- **Dialogs stop it.** A command that opens a dialog waits for you to finish
  it in Cubase.
- **It acts on your real project.** Changes are live. They are undoable in
  Cubase with Ctrl+Z.

More detail on how Cubase behaves, and why the code works the way it does, is
in [docs/cubase-notes.md](docs/cubase-notes.md).

## Requirements

- Windows (the installer and the virtual MIDI ports are Windows-only for now)
- Cubase with MIDI Remote scripting (version 12 or later)
- [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html)
- [uv](https://docs.astral.sh/uv/) and Python 3.11+

## Setup

1. In loopMIDI, create two ports named exactly `ClaudeToCubase` and
   `CubaseToClaude`. Do this before starting Cubase.
2. Clone this repo and install the bridge script into Cubase:

   ```
   uv run python scripts/install_bridge.py
   ```

   This reads your own `Key Commands.xml` so the bridge knows every command
   your Cubase has, and copies the script into
   `Documents\Steinberg\Cubase\MIDI Remote\Driver Scripts\Local\Claude\Bridge`.
3. Start Cubase (or reload MIDI Remote scripts) and open a project. A
   "Claude Bridge" device should show in the MIDI Remote tab.
4. Register the server with your AI client. You do not start it yourself; the
   client launches it each session.

   Claude Code:

   ```
   claude mcp add cubase -- uv run --directory /path/to/audio-daw-ai-control python -m daw_ai_control.server
   ```

   Other clients: use the same command in their MCP config. See
   `.mcp.example.json` for the JSON form.

## Using other names

The bridge is named after Claude, but nothing in it depends on a particular
model. To use your own names, change them in these places and rerun the
installer:

- Port names: `TO_CUBASE` and `FROM_CUBASE` in `src/daw_ai_control/bridge.py`,
  and the two `expect...NameStartsWith` lines in `cubase/Claude_Bridge.js`.
  Name your loopMIDI ports to match.
- Device name: the `makeDeviceDriver('Claude', 'Bridge', ...)` line in
  `cubase/Claude_Bridge.js`. Cubase expects the script at
  `Local\<vendor>\<model>\<vendor>_<model>.js`, so also rename the file and
  the target path in `scripts/install_bridge.py`.

## Tools

| Tool | What it does |
| --- | --- |
| `cubase_status` | Check the link and summarize the open project |
| `list_channels`, `get_channel`, `set_channel` | Read and change volume, pan, mute, solo, record-enable, monitor, selection |
| `move_track` | Reorder tracks |
| `browse`, `list_parameters`, `set_parameter` | Walk the mixer tree and set any parameter, including plug-in parameters |
| `search_plugins`, `load_plugin`, `remove_plugin` | Manage insert slots |
| `get_transport`, `set_transport`, `transport` | Position, locators, cycle, metronome, play/stop/record |
| `record_midi` | Write notes onto a track by playing them in while Cubase records |
| `search_commands`, `run_command` | Find and trigger any Cubase key command |

## How it works

`cubase/Claude_Bridge.js` is a MIDI Remote driver script. It exchanges JSON
requests and replies with `src/daw_ai_control` as chunked SysEx messages over
the two loopMIDI ports. The Python side wraps that link as an MCP server over
stdio.

## Development

- After editing the bridge script, rerun `scripts/install_bridge.py` and
  reload scripts in Cubase.
- The Cubase script sandbox is ES5 only.
- `uv run python scripts/smoke_mcp.py` runs the tools end to end against a
  live Cubase and restores what it changes.

## Contributing

Changes to `main` go through a pull request and need the maintainer's
approval.

## License

MIT. See [LICENSE](LICENSE).
