"""Offscreen GUI smoke test (skipped where Qt can't load, e.g. missing libEGL)."""
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())


def test_main_window_shows_and_picks_up_new_phrase(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE2MIDI_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))   # isolate Claude Desktop config lookup
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    from mcp_server.server import render
    from ui.main_window import MainWindow

    render("first", FIXTURE)
    w = MainWindow()
    w.show()
    app.processEvents()
    assert w._list.count() == 1 and w._title.text() == "first"
    assert "未登録" in w._status.text()

    render("second", FIXTURE)
    w.reload(select_new=True)
    assert w._list.count() == 2 and w._title.text() == "second"

    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    w._register()
    assert "登録済み" in w._status.text()
    w.close()
