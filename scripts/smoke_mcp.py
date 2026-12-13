"""End-to-end check: start the MCP server over stdio and call its tools.

Run with Cubase open:  uv run python scripts/smoke_mcp.py
Plays for a second and stops, and changes then restores one fader, one
plug-in parameter, the position of the Bass track and the cursor position.
"""

import asyncio
import json
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> int:
    # Launch exactly as .mcp.json registers it.
    config = json.loads((Path(__file__).resolve().parent.parent / ".mcp.json").read_text())["mcpServers"]["cubase"]
    params = StdioServerParameters(command=config["command"], args=config["args"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print(len(tools.tools), "tools")

            async def call(name, limit=500, **arguments):
                start = time.perf_counter()
                result = await session.call_tool(name, arguments)
                text = result.content[0].text
                print(f"\n== {name} {arguments} ({(time.perf_counter() - start) * 1000:.0f} ms)")
                print(text[:limit])
                return text

            await call("cubase_status")
            await call("list_channels")
            detail = json.loads(await call("get_channel", limit=4000, channel="bass"))
            inserts = next(s for s in detail["sections"] if s["type"] == "Inserts")
            slot = inserts["slots"][0]["id"]
            plugin = json.loads(await call("browse", object_id=slot, depth=1))["kids"][0]["id"]
            first = json.loads(await call("list_parameters", object_id=plugin, limit=3))["parameters"][0]
            await call("set_parameter", object_id=plugin, parameter=first["title"], value=0.25)
            await call("set_parameter", object_id=plugin, parameter=str(first["tag"]), value=first["value"])
            await call("search_plugins", slot_id=inserts["first_free_slot_id"], query="reverb", limit=3)
            volume = detail["volume"]
            await call("set_channel", channel="bass", volume="-20", pan="R30", mute=True)
            await call("set_channel", channel="bass", volume=volume, pan=detail["pan"], mute=False)
            names = [c["name"] for c in json.loads(await call("list_channels", limit=0))]
            below = names[names.index("Bass") + 1] if names.index("Bass") + 1 < len(names) else None
            await call("move_track", channel="bass", before=names[1])
            await call("move_track", channel="bass", to="bottom")
            if below:
                restored = json.loads(await call("move_track", channel="bass", before=below))["order"]
                print("order restored:", restored == names)
            position = json.loads(await call("get_transport"))["position"]
            await call("set_transport", position="2.1.1.0", cycle=True)
            await call("set_transport", position=position, cycle=False)
            await call("search_commands", query="render in place")
            await call("transport", action="play")
            await asyncio.sleep(1.0)
            await call("transport", action="stop")
            await call("set_transport", position=position)
            await call("get_channel", channel="no such channel")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
