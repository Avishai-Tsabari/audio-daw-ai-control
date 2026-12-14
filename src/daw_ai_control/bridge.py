"""Client for the Claude Bridge MIDI Remote script running inside Cubase.

Requests and replies are JSON objects carried in chunked SysEx messages:

    F0 7D 43 42 <id> <chunkIndex> <isLast> <7-bit ASCII JSON> F7
"""

from __future__ import annotations

import json
import queue
import threading
import time

import rtmidi

HEADER = [0xF0, 0x7D, 0x43, 0x42]
TO_CUBASE = "ClaudeToCubase"
FROM_CUBASE = "CubaseToClaude"


class BridgeError(RuntimeError):
    pass


def _find_port(midi, wanted: str) -> int:
    names = midi.get_ports()
    for index, name in enumerate(names):
        if name.startswith(wanted):
            return index
    raise BridgeError(f"MIDI port '{wanted}' not found. Available: {names or 'none'}")


class Bridge:
    def __init__(self, chunk: int = 200):
        self.chunk = chunk
        self._out = rtmidi.MidiOut()
        self._in = rtmidi.MidiIn()
        self._in.ignore_types(sysex=False, timing=True, active_sense=True)
        self._out.open_port(_find_port(self._out, TO_CUBASE))
        self._in.open_port(_find_port(self._in, FROM_CUBASE))
        self._in.set_callback(self._on_midi)
        self._partial: dict[int, str] = {}
        self._replies: dict[int, queue.Queue] = {}
        self._lock = threading.Lock()
        self._next_id = 0

    def close(self) -> None:
        self._in.close_port()
        self._out.close_port()

    def _on_midi(self, event, _data=None) -> None:
        message = event[0]
        if len(message) < 8 or message[:4] != HEADER:
            return
        msg_id, index, last = message[4], message[5], message[6]
        text = bytes(message[7:-1]).decode("ascii", errors="replace")
        self._partial[msg_id] = ("" if index == 0 else self._partial.get(msg_id, "")) + text
        if last != 1:
            return
        body = self._partial.pop(msg_id)
        waiter = self._replies.get(msg_id)
        if waiter is not None:
            waiter.put(body)

    def send_midi(self, message: list[int]) -> None:
        """Send one plain MIDI message (a note, not a bridge request)."""
        self._out.send_message(message)

    def request(self, op: str, timeout: float = 3.0, **fields):
        """Send one request and return its result, raising on error or timeout."""
        with self._lock:
            msg_id = self._next_id
            self._next_id = (self._next_id + 1) % 128
            waiter: queue.Queue = queue.Queue()
            self._replies[msg_id] = waiter
            text = json.dumps({"op": op, "chunk": self.chunk, **fields}, ensure_ascii=True)
            parts = [text[i : i + self.chunk] for i in range(0, len(text), self.chunk)] or [""]
            for index, part in enumerate(parts):
                last = 1 if index == len(parts) - 1 else 0
                self._out.send_message(
                    HEADER + [msg_id, index & 0x7F, last] + list(part.encode("ascii")) + [0xF7]
                )
            try:
                body = waiter.get(timeout=timeout)
            except queue.Empty:
                raise BridgeError(f"no reply to '{op}' within {timeout}s") from None
            finally:
                del self._replies[msg_id]
        reply = json.loads(body)
        if not reply.get("ok"):
            raise BridgeError(reply.get("error", "unknown bridge error"))
        return reply["result"]

    def timed(self, op: str, **fields):
        start = time.perf_counter()
        result = self.request(op, **fields)
        return result, (time.perf_counter() - start) * 1000
