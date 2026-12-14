# Cubase behaviour notes

Things learned while building and testing the bridge against Cubase Pro 16.0.5
on Windows 10. They explain choices in the code and will save you a few
experiments.

## Recording notes (`record_midi`)

- **A part starts where recording starts.** When recording starts at the
  cursor, the new part begins there, not at the first note. `record_midi`
  therefore plays one bar of run-up with punch-in on and the left locator at
  `start_bar`, so the part starts exactly on `start_bar`. The locator and
  punch-in are put back after the take.
- **A part ends on the next bar line after the stop.** If recording stops even
  a few milliseconds past a bar line, the part gains a whole bar. Cubase acts
  on `Transport / Stop` roughly 10-20 ms after the command is sent, so
  `record_midi` stops 80 ms before the line (`STOP_GUARD_SECONDS`). In tests at
  145 BPM it stopped 39-70 ms before the line. A note that runs into those
  last 80 ms is cut short, and one that starts inside them is not played.
- **Bar 1 has no run-up.** Cubase cannot play before bar 1, so the clock sync
  has no time to settle and the first notes can land late. Start at bar 2 or
  later when you can; otherwise quantize the part.
- **Timing is close, not exact.** The notes travel as live MIDI. Sync
  uncertainty was 0.2-1.5 ms in tests, plus whatever jitter the MIDI port
  adds. Quantize when it matters.

## Plug-in parameters

- **Parameter ids are per session.** Plug-ins appear under a channel's
  `Slot` section with a numeric id that changes every time Cubase starts.
  Look them up again; never store them.
- **Some plug-ins ignore text values.** Serum 2's filter cutoff, for example,
  did not move when sent `"300"`. Send a normalized number from 0 to 1 instead
  and read the display text back. Cutoff scales are usually logarithmic.
- **Modulation routings are often not parameters.** In Serum 2 only each
  matrix slot's amount and output level are exposed; the source and
  destination of a routing are not. Set routings in the plug-in's own window.
- **`Edit / Edit VST Instrument`** opens the selected track's instrument
  window, which is useful when a routing has to be set by hand.

## Exporting audio

`File / Export Audio Mixdown` opens Cubase's export window. The bridge cannot
change the settings inside it (format such as MP3, file name, folder, range).
Choose them once in the window; Cubase remembers them. With the window open,
`Audio Export / Perform Audio Export` starts the export. The range defaults to
the left and right locators.

## Developing the bridge

- A running MCP server keeps the Python code it started with. After changing
  `src/`, reconnect the server in your client (in Claude Code: `/mcp`).
- A separate Python process can open the loopMIDI ports while the server is
  connected, which is handy for testing new code against Cubase without
  reconnecting. Once, early in such a test, the bridge stopped answering for a
  few minutes and then recovered on its own; the cause was not found.
- `Edit / Undo` removes a test take; check the project afterwards.
