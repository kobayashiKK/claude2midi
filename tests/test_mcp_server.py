"""MCP server tests: tool logic in-process, plus one real stdio round-trip."""
import asyncio
import io
import json
import os
import sys
from pathlib import Path

import mido
import pytest

from core.phrase_library import list_phrases, slugify, ENV_DIR

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())
ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def lib_dir(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_DIR, str(tmp_path))
    return tmp_path


def text_of(result) -> str:
    return "".join(c.text for c in result.content if getattr(c, "type", None) == "text")


def call(name: str, args: dict) -> str:
    from mcp_server.server import server
    return text_of(asyncio.run(server.call_tool(name, args)))


def test_tools_listed():
    from mcp_server.server import server
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"get_piano_writing_guide", "render_piano_phrase", "list_recent_phrases", "load_phrase",
                     "read_guitar_pro", "get_selected_song_context",
                     "write_phrase_to_guitar_pro"}


def test_guide():
    assert "Phrase format" in call("get_piano_writing_guide", {})


def test_render_saves_midi_and_json(lib_dir):
    out = call("render_piano_phrase", {"title": "冷たい アルペジオ", "phrase": FIXTURE})
    assert "No problems found." in out
    mids = list(lib_dir.glob("*.mid"))
    jsons = list(lib_dir.glob("*.json"))
    assert len(mids) == 1 and len(jsons) == 1
    assert "冷たい-アルペジオ" in mids[0].name
    mid = mido.MidiFile(file=io.BytesIO(mids[0].read_bytes()))
    assert sum(m.type == "note_on" for m in mid.tracks[1]) == 72
    payload = json.loads(jsons[0].read_text())
    assert payload["title"] == "冷たい アルペジオ" and len(payload["phrase"]["notes"]) == 72


def test_render_reports_problems_for_claude_to_fix():
    bad = json.loads(json.dumps(FIXTURE))
    bad["notes"].append({"hand": "L", "pitch": "C1", "bar": 1, "step": 0, "len": 4, "vel": 80})
    bad["notes"].append({"hand": "L", "pitch": "E2", "bar": 1, "step": 0, "len": 4, "vel": 80})   # LH span > 10th
    bad["notes"].append({"hand": "R", "pitch": "C4", "bar": 9, "step": 0, "len": 4, "vel": 80})   # bar out of range
    out = call("render_piano_phrase", {"title": "bad", "phrase": bad})
    assert "Problems" in out and "削除" in out and "届きません" in out


def test_render_rejects_schema_violations():
    from mcp.server.mcpserver.exceptions import ToolError
    bad = dict(FIXTURE, meta=dict(FIXTURE["meta"], steps_per_beat=5))
    with pytest.raises(ToolError):
        call("render_piano_phrase", {"title": "x", "phrase": bad})


def test_render_unreadable_time_signature():
    bad = dict(FIXTURE, meta=dict(FIXTURE["meta"], time_signature="4/3"))
    assert call("render_piano_phrase", {"title": "x", "phrase": bad}).startswith("ERROR")


def test_list_and_load_roundtrip():
    call("render_piano_phrase", {"title": "first", "phrase": FIXTURE})
    call("render_piano_phrase", {"title": "first", "phrase": FIXTURE})   # same second → unique name
    assert len(list_phrases()) == 2
    listing = call("list_recent_phrases", {})
    name = listing.splitlines()[0].split(":")[0].lstrip("- ")
    loaded = json.loads(call("load_phrase", {"name": name}))
    assert loaded["title"] == "first" and len(loaded["phrase"]["notes"]) == 72
    assert call("load_phrase", {"name": "../etc/passwd"}).startswith("ERROR")


def test_slugify():
    assert slugify("  a/b:c  d ") == "a-b-c-d"
    assert slugify("///") == "phrase"


def test_stdio_roundtrip(lib_dir):
    """Start the server the way Claude Desktop does and call a tool over stdio."""
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server"], cwd=str(ROOT),
                                   env={**os.environ, ENV_DIR: str(lib_dir)})

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                tools = await session.list_tools()
                res = await session.call_tool("render_piano_phrase", {"title": "stdio", "phrase": FIXTURE})
                return init, tools, res

    init, tools, res = asyncio.run(run())
    assert "get_piano_writing_guide" in (init.instructions or "")
    assert len(tools.tools) == 7
    assert "No problems found." in text_of(res)
    assert len(list(lib_dir.glob("*.mid"))) == 1
