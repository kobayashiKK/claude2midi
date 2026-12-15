"""
Undoable note editing on a PhraseDocument (used by the piano roll editor).

Positions are handled as absolute grid steps from the start of the phrase
(``abs = (bar - 1) * steps_per_bar + step``) and converted back to bar/step,
so notes can be moved across bar lines.  Every operation clamps to the
phrase length and the piano range, and is undoable.

Mouse drags use a *gesture*: ``begin_gesture`` snapshots the notes once,
``gesture_move`` / ``gesture_resize`` recompute from that snapshot on every
mouse move (no drift), and ``end_gesture`` keeps one undo step only if
something changed.
"""
from __future__ import annotations

import copy
from dataclasses import replace

from .phrase_model import PhraseDocument, PhraseNote
from .pitch import PIANO_HIGHEST, PIANO_LOWEST

UNDO_LIMIT = 200


def abs_step(doc: PhraseDocument, note: PhraseNote) -> int:
    return (note.bar - 1) * doc.meta.steps_per_bar + note.step


def place(doc: PhraseDocument, note: PhraseNote, start: int) -> None:
    """Set the note's bar/step from an absolute step."""
    spb = doc.meta.steps_per_bar
    note.bar, note.step = start // spb + 1, start % spb


class EditSession:
    def __init__(self, doc: PhraseDocument):
        self.doc = copy.deepcopy(doc)
        self._undo: list[list[PhraseNote]] = []
        self._redo: list[list[PhraseNote]] = []
        self._base: list[PhraseNote] | None = None   # gesture snapshot
        self.dirty = False

    # ── helpers ──
    @property
    def total_steps(self) -> int:
        return self.doc.meta.bars * self.doc.meta.steps_per_bar

    def _snapshot(self) -> list[PhraseNote]:
        return [replace(n) for n in self.doc.notes]

    def _push(self) -> None:
        self._undo.append(self._snapshot())
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self.dirty = True

    def _valid(self, indexes) -> list[int]:
        return sorted({i for i in indexes if 0 <= i < len(self.doc.notes)})

    def _clamp_note(self, n: PhraseNote, start: int) -> None:
        total = self.total_steps
        n.length = max(1, min(n.length, total))
        start = max(0, min(start, total - n.length))
        place(self.doc, n, start)
        n.pitch = max(PIANO_LOWEST, min(PIANO_HIGHEST, n.pitch))
        n.velocity = max(1, min(127, n.velocity))

    # ── undo / redo ──
    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self.doc.notes = self._undo.pop()
        self.dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self.doc.notes = self._redo.pop()
        self.dirty = True
        return True

    # ── gestures (mouse drags) ──
    def begin_gesture(self) -> None:
        self._base = self._snapshot()

    def gesture_move(self, indexes, d_steps: int, d_pitch: int) -> None:
        """Move the selection by (d_steps, d_pitch) relative to the gesture start.
        The whole selection moves as a block: offsets are limited so no note leaves the phrase."""
        base, idx = self._base, self._valid(indexes)
        if base is None or not idx:
            return
        starts = [abs_step(self.doc, base[i]) for i in idx]
        ends = [s + base[i].length for s, i in zip(starts, idx)]
        d_steps = max(-min(starts), min(d_steps, self.total_steps - max(ends)))
        pitches = [base[i].pitch for i in idx]
        d_pitch = max(PIANO_LOWEST - min(pitches), min(d_pitch, PIANO_HIGHEST - max(pitches)))
        for i, s in zip(idx, starts):
            n = self.doc.notes[i]
            n.pitch = base[i].pitch + d_pitch
            place(self.doc, n, s + d_steps)

    def gesture_resize(self, indexes, d_len: int) -> None:
        base = self._base
        if base is None:
            return
        for i in self._valid(indexes):
            n = self.doc.notes[i]
            start = abs_step(self.doc, base[i])
            n.length = max(1, min(base[i].length + d_len, self.total_steps - start))

    def end_gesture(self) -> bool:
        """Commit the gesture as one undo step. Returns True if anything changed."""
        base, self._base = self._base, None
        if base is None or base == self.doc.notes:
            return False
        self._undo.append(base)
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self.dirty = True
        return True

    def cancel_gesture(self) -> None:
        if self._base is not None:
            self.doc.notes = self._base
            self._base = None

    # ── discrete operations ──
    def move(self, indexes, d_steps: int = 0, d_pitch: int = 0) -> bool:
        self.begin_gesture()
        self.gesture_move(indexes, d_steps, d_pitch)
        return self.end_gesture()

    def resize(self, indexes, d_len: int) -> bool:
        self.begin_gesture()
        self.gesture_resize(indexes, d_len)
        return self.end_gesture()

    def add(self, pitch: int, start: int, length: int, velocity: int = 80, hand: str | None = None) -> int:
        """Add a note at an absolute step; returns its index."""
        self._push()
        n = PhraseNote(hand or ("L" if pitch < 60 else "R"), pitch, 1, 0, length, velocity)
        self._clamp_note(n, start)
        self.doc.notes.append(n)
        return len(self.doc.notes) - 1

    def delete(self, indexes) -> bool:
        idx = self._valid(indexes)
        if not idx:
            return False
        self._push()
        for i in reversed(idx):
            del self.doc.notes[i]
        return True

    def duplicate(self, indexes) -> list[int]:
        """Copy the selection right after itself (as far as the phrase allows); returns the new indexes."""
        idx = self._valid(indexes)
        if not idx:
            return []
        starts = [abs_step(self.doc, self.doc.notes[i]) for i in idx]
        span = max(s + self.doc.notes[i].length for s, i in zip(starts, idx)) - min(starts)
        beat = self.doc.meta.steps_per_beat * 4 // self.doc.meta.time_sig_den or 1
        span = -(-span // beat) * beat          # round up to whole beats so the copy stays on the beat
        if min(starts) + span + span > self.total_steps:
            return []
        self._push()
        new = []
        for i, s in zip(idx, starts):
            n = replace(self.doc.notes[i])
            place(self.doc, n, s + span)
            self.doc.notes.append(n)
            new.append(len(self.doc.notes) - 1)
        return new

    def set_velocity(self, indexes, velocity: int) -> bool:
        idx = [i for i in self._valid(indexes) if self.doc.notes[i].velocity != velocity]
        if not idx:
            return False
        self._push()
        for i in idx:
            self.doc.notes[i].velocity = max(1, min(127, velocity))
        return True

    def set_hand(self, indexes, hand: str) -> bool:
        idx = [i for i in self._valid(indexes) if self.doc.notes[i].hand != hand]
        if not idx:
            return False
        self._push()
        for i in idx:
            self.doc.notes[i].hand = hand
        return True

    def toggle_hand(self, indexes) -> bool:
        idx = self._valid(indexes)
        if not idx:
            return False
        self._push()
        for i in idx:
            n = self.doc.notes[i]
            n.hand = "L" if n.hand == "R" else "R"
        return True
