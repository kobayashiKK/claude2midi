"""
Claude Desktop 用の MCP サーバー起動スクリプト（このファイルの場所がプロジェクトルートになる）。

    .venv/bin/python claude2midi_mcp.py                 # Claude Desktop から起動される
    .venv/bin/python claude2midi_mcp.py --print-config  # Claude Desktop 設定の JSON を表示
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def desktop_config() -> dict:
    return {"mcpServers": {"claude2midi": {
        "command": str(ROOT / ".venv" / "bin" / "python"),
        "args": [str(ROOT / "claude2midi_mcp.py")],
    }}}


if __name__ == "__main__":
    if "--print-config" in sys.argv:
        print(json.dumps(desktop_config(), indent=2, ensure_ascii=False))
    else:
        sys.path.insert(0, str(ROOT))
        from mcp_server.server import main
        main()
