"""
claude2midi — entry point.

    main.py                 → GUI
    main.py --mcp           → MCP server over stdio (Claude Desktop runs this; no Qt import)
    main.py --print-config  → Claude Desktop config snippet
    main.py --smoke-test    → build the GUI and exit 0 (CI)
"""
import json
import sys
from pathlib import Path


def _resource_base() -> Path:
    """Bundled-resource root: PyInstaller extraction dir when frozen."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).parent


def run_mcp():
    from mcp_server.server import main as mcp_main
    mcp_main()


def run_gui(smoke_test: bool = False) -> int:
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QPalette, QColor, QIcon
    from PyQt6.QtCore import QTimer

    from ui.main_window import MainWindow

    def dark_palette() -> QPalette:
        p = QPalette()
        p.setColor(QPalette.ColorRole.Window,          QColor(30, 30, 30))
        p.setColor(QPalette.ColorRole.WindowText,      QColor(220, 220, 220))
        p.setColor(QPalette.ColorRole.Base,            QColor(20, 20, 20))
        p.setColor(QPalette.ColorRole.AlternateBase,   QColor(40, 40, 40))
        p.setColor(QPalette.ColorRole.ToolTipBase,     QColor(30, 30, 30))
        p.setColor(QPalette.ColorRole.ToolTipText,     QColor(220, 220, 220))
        p.setColor(QPalette.ColorRole.Text,            QColor(220, 220, 220))
        p.setColor(QPalette.ColorRole.Button,          QColor(50, 50, 50))
        p.setColor(QPalette.ColorRole.ButtonText,      QColor(220, 220, 220))
        p.setColor(QPalette.ColorRole.BrightText,      QColor(255, 255, 255))
        p.setColor(QPalette.ColorRole.Link,            QColor(79, 195, 247))
        p.setColor(QPalette.ColorRole.Highlight,       QColor(42, 130, 218))
        p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
        return p

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setApplicationName("claude2midi")

    icon_path = _resource_base() / "assets" / "icon_512.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow()
    window.show()
    if smoke_test:
        QTimer.singleShot(500, app.quit)
    return app.exec()


def main():
    args = sys.argv[1:]
    if "--mcp" in args:
        run_mcp()
    elif "--print-config" in args:
        from core.desktop_config import server_entry
        print(json.dumps({"mcpServers": {"claude2midi": server_entry()}}, indent=2, ensure_ascii=False))
    else:
        sys.exit(run_gui(smoke_test="--smoke-test" in args))


if __name__ == "__main__":
    main()
