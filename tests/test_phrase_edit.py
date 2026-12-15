"""Undoable note editing (core) and the editable piano roll (GUI, offscreen)."""
import json
import os
from pathlib import Path

import pytest

from core.phrase_edit import EditSession, abs_step
from core.phrase_parser import parse_phrase

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())


@pytest.fixture
def doc():
    d, _ = parse_phrase(FIXTURE)
    return d


def test_session_copies_document(doc):
    s = EditSession(doc)
    s.delete([0])
    assert len(doc.notes) == 72 and len(s.doc.notes) == 71
    assert s.dirty and s.can_undo and not s.can_redo


def test_move_across_bar_line_and_undo(doc):
    s = EditSession(doc)
    n = s.doc.notes[0]
    before = (n.bar, n.step, n.pitch)
    spb = s.doc.meta.steps_per_bar
    assert s.move([0], d_steps=spb + 2, d_pitch=-12)
    assert (n.bar, n.step, n.pitch) == (before[0] + 1, before[1] + 2, before[2] - 12)
    assert s.undo()
    m = s.doc.notes[0]
    assert (m.bar, m.step, m.pitch) == before
    assert s.redo() and s.doc.notes[0].bar == before[0] + 1


def test_move_is_clamped_as_a_block(doc):
    s = EditSession(doc)
    idx = [0, 1]
    starts = [abs_step(s.doc, s.doc.notes[i]) for i in idx]
    s.move(idx, d_steps=-1000)
    assert [abs_step(s.doc, s.doc.notes[i]) for i in idx] == [x - min(starts) for x in starts]
    s.move([0], d_pitch=200)
    assert s.doc.notes[0].pitch == 108
    last = len(s.doc.notes) - 1
    s.move([last], d_steps=10_000)
    n = s.doc.notes[last]
    assert abs_step(s.doc, n) + n.length == s.total_steps


def test_gesture_recomputes_from_snapshot_and_keeps_one_undo_step(doc):
    s = EditSession(doc)
    p0 = s.doc.notes[3].pitch
    s.begin_gesture()
    for d in (1, 2, 3, 2):          # mouse wiggles: no drift
        s.gesture_move([3], 0, d)
    assert s.end_gesture() and s.doc.notes[3].pitch == p0 + 2
    assert s.undo() and s.doc.notes[3].pitch == p0 and not s.can_undo
    s.begin_gesture()
    s.gesture_move([3], 0, 0)
    assert not s.end_gesture() and not s.can_undo   # no-op drag leaves no undo step


def test_resize_add_velocity_hand_duplicate(doc):
    s = EditSession(doc)
    s.resize([0], 3)
    assert s.doc.notes[0].length == doc.notes[0].length + 3
    s.resize([0], -100)
    assert s.doc.notes[0].length == 1

    i = s.add(pitch=48, start=s.total_steps - 2, length=8)
    n = s.doc.notes[i]
    assert n.hand == "L" and abs_step(s.doc, n) + n.length == s.total_steps   # clamped into the phrase

    assert s.set_velocity([0, 1], 30) and {s.doc.notes[0].velocity, s.doc.notes[1].velocity} == {30}
    assert not s.set_velocity([0, 1], 30)          # unchanged → no undo step
    hand = s.doc.notes[0].hand
    assert s.toggle_hand([0]) and s.doc.notes[0].hand != hand

    first_bar = [i for i, n in enumerate(s.doc.notes) if n.bar == 1 and abs_step(s.doc, n) + n.length <= 16]
    new = s.duplicate(first_bar)
    assert len(new) == len(first_bar)
    offsets = {abs_step(s.doc, s.doc.notes[j]) - abs_step(s.doc, s.doc.notes[i]) for i, j in zip(first_bar, new)}
    assert len(offsets) == 1 and next(iter(offsets)) % 4 == 0      # same shift for all, on a beat
    assert s.duplicate(list(range(len(s.doc.notes)))) == []   # would not fit


def test_edited_doc_renders(doc):
    from core.export_options import ExportOptions
    s = EditSession(doc)
    s.delete(range(10))
    s.move([0], 1, 1)
    assert ExportOptions().render(s.doc)[:4] == b"MThd"


# ── GUI ───────────────────────────────────────────────────────────────

def test_main_window_edit_and_save(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    from PyQt6.QtCore import Qt, QPointF
    from PyQt6.QtGui import QKeyEvent, QMouseEvent
    from PyQt6.QtCore import QEvent

    monkeypatch.setenv("CLAUDE2MIDI_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from mcp_server.server import render
    from ui.main_window import MainWindow

    render("arp", FIXTURE)
    w = MainWindow()
    w.resize(1100, 800)
    w.show()
    app.processEvents()
    roll = w._roll
    assert roll.editable and not w._save_btn.isEnabled()
    original = Path(w._drag._midi_path).read_bytes()

    # click the first note and drag it up a few rows
    r = roll._note_rect(0)
    start = r.center()
    def mouse(kind, pos, buttons=Qt.MouseButton.LeftButton):
        ev = QMouseEvent(kind, QPointF(pos), QPointF(roll.mapToGlobal(pos.toPoint())),
                         Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(roll, ev)
    p0 = w._session.doc.notes[0].pitch
    _, _, _, _, row_h, _ = roll._geom()
    mouse(QEvent.Type.MouseButtonPress, start)
    mouse(QEvent.Type.MouseMove, start - QPointF(0, row_h * 2))
    mouse(QEvent.Type.MouseButtonRelease, start - QPointF(0, row_h * 2), Qt.MouseButton.NoButton)
    assert roll.selected == {0}
    assert w._session.doc.notes[0].pitch == p0 + 2
    assert w._save_btn.isEnabled() and "未保存" in w._meta.text()
    assert Path(w._drag._midi_path).read_bytes() != original      # drag/preview use the edit at once

    # keyboard: delete, then undo
    n_notes = len(w._session.doc.notes)
    QtWidgets.QApplication.sendEvent(roll, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete,
                                                     Qt.KeyboardModifier.NoModifier))
    assert len(w._session.doc.notes) == n_notes - 1
    w._history(undo=True)
    assert len(w._session.doc.notes) == n_notes

    # velocity box applies to the selection
    roll.selected = {0, 1}
    w._selection_changed()
    w._vel.setValue(20)
    w._apply_velocity()
    assert {w._session.doc.notes[0].velocity, w._session.doc.notes[1].velocity} == {20}

    # save as a new phrase; the original stays
    assert w._save_edits()
    titles = sorted(p.title for p in w._phrases)
    assert titles == ["arp", "arp 編集"]
    assert w._current.title == "arp 編集" and not w._session.dirty
    assert w._current.source["edited_from"].endswith("_arp")
    assert w._current.doc.notes[0].pitch == p0 + 2
    w.close()
