"""
Call the MCP server through stdio exactly like Claude Desktop does (CI smoke test).

    python -m tools.smoke_mcp dist/claude2midi.app/Contents/MacOS/claude2midi --mcp
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "dm_arpeggio_4bars.json"


async def run(cmd: list[str], lib: str) -> int:
    params = StdioServerParameters(command=cmd[0], args=cmd[1:], cwd="/",
                                   env={**os.environ, "CLAUDE2MIDI_DIR": lib})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = [t.name for t in (await session.list_tools()).tools]
            print("tools:", tools)
            res = await session.call_tool("render_piano_phrase",
                                          {"title": "smoke", "phrase": json.loads(FIXTURE.read_text())})
            text = "".join(c.text for c in res.content if c.type == "text")
            print(text)
            ok = "No problems found." in text and list(Path(lib).glob("*.mid"))
            return 0 if ok else 1


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        sys.exit(asyncio.run(run(sys.argv[1:], d)))
