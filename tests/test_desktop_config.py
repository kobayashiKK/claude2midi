import json

import pytest

from core import desktop_config as dc

ENTRY = {"command": "/Applications/claude2midi.app/Contents/MacOS/claude2midi", "args": ["--mcp"]}


def test_register_into_missing_file(tmp_path):
    path = tmp_path / "Claude" / "claude_desktop_config.json"
    assert dc.registration_status(ENTRY, path) == "missing"
    assert dc.register(ENTRY, path) is None
    assert json.loads(path.read_text())["mcpServers"]["claude2midi"] == ENTRY
    assert dc.registration_status(ENTRY, path) == "registered"


def test_register_preserves_other_servers_and_env_and_backs_up(tmp_path):
    path = tmp_path / "claude_desktop_config.json"
    path.write_text(json.dumps({
        "globalShortcut": "x",
        "mcpServers": {
            "other": {"command": "node", "args": ["a.js"]},
            "claude2midi": {"command": "/old/path", "args": [], "env": {"CLAUDE2MIDI_DIR": "/d"}},
        },
    }))
    assert dc.registration_status(ENTRY, path) == "outdated"
    backup = dc.register(ENTRY, path)
    assert backup is not None and backup.exists()
    data = json.loads(path.read_text())
    assert data["globalShortcut"] == "x"
    assert data["mcpServers"]["other"]["command"] == "node"
    assert data["mcpServers"]["claude2midi"] == dict(ENTRY, env={"CLAUDE2MIDI_DIR": "/d"})


def test_broken_config_is_never_overwritten(tmp_path):
    path = tmp_path / "claude_desktop_config.json"
    path.write_text("{ broken")
    assert dc.registration_status(ENTRY, path) == "unreadable"
    with pytest.raises(ValueError):
        dc.register(ENTRY, path)
    assert path.read_text() == "{ broken"


def test_source_checkout_entry_points_at_launcher():
    entry = dc.server_entry()
    assert entry["args"][0].endswith("claude2midi_mcp.py")
