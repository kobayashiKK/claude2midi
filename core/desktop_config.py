"""
Register the claude2midi MCP server in Claude Desktop's config file.

~/Library/Application Support/Claude/claude_desktop_config.json
    {"mcpServers": {"claude2midi": {"command": "...", "args": [...]}}}

Other servers and settings in the file are preserved; the previous file is
backed up next to it before every write.
"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

SERVER_NAME = "claude2midi"


def config_path() -> Path:
    return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def server_entry(project_root: Path | None = None) -> dict:
    """The command Claude Desktop should run.

    Frozen .app → the app's own executable with --mcp (no Python needed).
    Source checkout → the venv's Python running claude2midi_mcp.py.
    """
    if getattr(sys, "frozen", False):
        return {"command": sys.executable, "args": ["--mcp"]}
    root = project_root or Path(__file__).resolve().parent.parent
    return {"command": sys.executable, "args": [str(root / "claude2midi_mcp.py")]}


def read_config(path: Path | None = None) -> dict:
    path = path or config_path()
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    data = json.loads(text)   # let JSONDecodeError surface: never overwrite a file we can't read
    if not isinstance(data, dict):
        raise ValueError("claude_desktop_config.json のトップレベルがオブジェクトではありません")
    return data


def registration_status(entry: dict, path: Path | None = None) -> str:
    """'registered' | 'outdated' (different command, e.g. app moved) | 'missing' | 'unreadable'."""
    try:
        current = read_config(path).get("mcpServers", {}).get(SERVER_NAME)
    except (ValueError, OSError):
        return "unreadable"
    if current is None:
        return "missing"
    same = current.get("command") == entry["command"] and current.get("args", []) == entry["args"]
    return "registered" if same else "outdated"


def register(entry: dict, path: Path | None = None) -> Path | None:
    """Write/replace our entry. Returns the backup path (None if there was no file)."""
    path = path or config_path()
    data = read_config(path)
    backup = None
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(path, backup)
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("mcpServers がオブジェクトではありません")
    keep_env = (servers.get(SERVER_NAME) or {}).get("env")
    servers[SERVER_NAME] = dict(entry, **({"env": keep_env} if keep_env else {}))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return backup
