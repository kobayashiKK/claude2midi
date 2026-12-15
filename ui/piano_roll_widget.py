"""
Piano roll for a PhraseDocument — view and (optionally) edit.

Right hand = blue, left hand = orange, opacity follows velocity, notes with
theory findings get a red outline, selected notes a white outline.  The bottom
strip shows the sustain pedal.  Octave labels use Logic's numbering (C3 = middle C).

Editing (when an EditSession is attached):
  click            select (⇧ adds/removes)      drag empty area  rubber-band select
  drag a note      move (time snaps to the grid, pitch by semitone; ⌥ = time only)
  drag right edge  change length                double-click empty  add a note
  ⌫ / Delete       delete                       ↑↓ semitone (⇧ octave)   ←→ one step (⇧ one beat)
  H                swap hand R/L                ⌘D duplicate   ⌘A select all   ⌘Z / ⇧⌘Z undo / redo
  Esc              cancel drag / clear selection
"""
from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore import Qt, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QFont, QKeySequence, QCursor

from core.phrase_edit import EditSession, abs_step
from core.phrase_model import PhraseDocument
from core.pitch import midi_to_logic_name, PIANO_LOWEST, PIANO_HIGHEST

RH_COLOR = QColor(79, 195, 247)
LH_COLOR = QColor(255, 183, 77)
GUTTER = 44
PEDAL_H = 14
BLACK_KEYS = {1, 3, 6, 8, 10}
EDGE_PX = 6          # grab zone for resizing at a note's right edge
MIN_ROWS = 25        # keep at least two octaves visible so rows stay a sane height


class PianoRollWidget(QWidget):
    edited = pyqtSignal()             # notes changed (gesture finished / key command)
    selection_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._doc: PhraseDocument | None = None
        self._session: EditSession | None = None
        self._flagged: set[int] = set()
        self.selected: set[int] = set()
        self._range: tuple[int, int] | None = None   # frozen (lo, hi) while dragging
        self._drag: dict | None = None
        self.last_length: int | None = None
        self.last_velocity = 80
        self.setMinimumHeight(260)
        self.setMouseTracking(True)

    # ── data ──────────────────────────────────────────────────────────

    def set_phrase(self, doc: PhraseDocument | None, flagged: set[int] | None = None):
        """Show a phrase read-only (detaches any edit session)."""
        self._session = None
        self._doc = doc
        self._flagged = flagged or set()
        self._reset_view()

    def set_session(self, session: EditSession | None, flagged: set[int] | None = None):
        """Attach an edit session: the roll then shows and edits ``session.doc``."""
        self._session = session
        self._doc = session.doc if session else None
        self._flagged = flagged or set()
        self._reset_view()
        if session:
            self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        else:
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_flagged(self, flagged: set[int]):
        self._flagged = flagged
        self.update()

    def _reset_view(self):
        self.selected = set()
        self._drag = None
        self._range = None
        self.last_length = None
        self.selection_changed.emit()
        self.update()

    @property
    def editable(self) -> bool:
        return self._session is not None

    # ── geometry ──────────────────────────────────────────────────────

    def _pitch_range(self) -> tuple[int, int]:
        if self._range:
            return self._range
        notes = self._doc.notes if self._doc else []
        if notes:
            lo, hi = min(n.pitch for n in notes) - 3, max(n.pitch for n in notes) + 3
        else:
            lo, hi = 48, 84
        if hi - lo + 1 < MIN_ROWS:
            pad = MIN_ROWS - (hi - lo + 1)
            lo -= pad // 2
            hi += pad - pad // 2
        return max(PIANO_LOWEST, lo), min(PIANO_HIGHEST, hi)

    def _geom(self):
        lo, hi = self._pitch_range()
        meta = self._doc.meta
        total = meta.bars * meta.steps_per_bar
        roll_h = self.height() - PEDAL_H - 4
        row_h = roll_h / (hi - lo + 1)
        step_w = (self.width() - GUTTER - 4) / total
        return lo, hi, total, roll_h, row_h, step_w

    def _note_rect(self, i: int, g=None) -> QRectF:
        lo, hi, total, roll_h, row_h, step_w = g or self._geom()
        n = self._doc.notes[i]
        start = abs_step(self._doc, n)
        return QRectF(GUTTER + start * step_w, (hi - n.pitch) * row_h + 1,
                      max(n.length * step_w - 1, 2), max(row_h - 2, 2))

    def _hit(self, pos: QPointF) -> tuple[int | None, bool]:
        """(note index under pos, is on its right edge). Topmost = last drawn."""
        if not self._doc:
            return None, False
        g = self._geom()
        for i in range(len(self._doc.notes) - 1, -1, -1):
            r = self._note_rect(i, g)
            if r.adjusted(0, 0, 2, 0).contains(pos):
                return i, pos.x() >= r.right() - min(EDGE_PX, r.width() / 3)
        return None, False

    def _pos_to_grid(self, pos: QPointF) -> tuple[int, int]:
        lo, hi, total, roll_h, row_h, step_w = self._geom()
        step = int((pos.x() - GUTTER) // step_w)
        pitch = hi - int(pos.y() // row_h)
        return max(0, min(total - 1, step)), max(lo, min(hi, pitch))

    # ── mouse ─────────────────────────────────────────────────────────

    def mousePressEvent(self, e):
        if not self.editable or e.button() != Qt.MouseButton.LeftButton or not self._doc:
            return super().mousePressEvent(e)
        pos = e.position()
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        i, edge = self._hit(pos)
        if i is None:
            if not shift:
                self.selected = set()
            self._drag = {"kind": "band", "origin": pos, "now": pos, "keep": set(self.selected)}
        else:
            if shift:
                self.selected ^= {i}
                self.selection_changed.emit()
                self.update()
                return
            if i not in self.selected:
                self.selected = {i}
            self._range = self._pitch_range()
            self._session.begin_gesture()
            self._drag = {"kind": "resize" if edge else "move", "origin": pos, "grid": self._pos_to_grid(pos)}
            n = self._doc.notes[i]
            self.last_length, self.last_velocity = n.length, n.velocity
        self.selection_changed.emit()
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            if self.editable:
                i, edge = self._hit(pos)
                self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor if i is not None and edge
                                       else Qt.CursorShape.PointingHandCursor if i is not None
                                       else Qt.CursorShape.ArrowCursor))
            return
        kind = self._drag["kind"]
        if kind == "band":
            self._drag["now"] = pos
            band = QRectF(self._drag["origin"], pos).normalized()
            g = self._geom()
            hits = {i for i in range(len(self._doc.notes)) if band.intersects(self._note_rect(i, g))}
            self.selected = self._drag["keep"] | hits
            self.selection_changed.emit()
        else:
            lo, hi, total, roll_h, row_h, step_w = self._geom()
            d_steps = round((pos.x() - self._drag["origin"].x()) / step_w)
            if kind == "move":
                d_pitch = 0 if e.modifiers() & Qt.KeyboardModifier.AltModifier else \
                    -round((pos.y() - self._drag["origin"].y()) / row_h)
                self._session.gesture_move(self.selected, d_steps, d_pitch)
            else:
                self._session.gesture_resize(self.selected, d_steps)
        self.update()

    def mouseReleaseEvent(self, e):
        if not self._drag:
            return super().mouseReleaseEvent(e)
        kind, self._drag = self._drag["kind"], None
        if kind in ("move", "resize"):
            changed = self._session.end_gesture()
            self._range = None
            if changed:
                if len(self.selected) == 1:
                    self.last_length = self._doc.notes[next(iter(self.selected))].length
                self.edited.emit()
        self.update()

    def mouseDoubleClickEvent(self, e):
        if not self.editable or e.button() != Qt.MouseButton.LeftButton:
            return super().mouseDoubleClickEvent(e)
        i, _ = self._hit(e.position())
        if i is not None:
            return
        step, pitch = self._pos_to_grid(e.position())
        length = self.last_length or self._doc.meta.steps_per_beat
        self._drag = None
        idx = self._session.add(pitch, step, length, self.last_velocity)
        self.selected = {idx}
        self.selection_changed.emit()
        self.edited.emit()
        self.update()

    # ── keyboard ──────────────────────────────────────────────────────

    def keyPressEvent(self, e):
        if not self.editable:
            return super().keyPressEvent(e)
        s, sel = self._session, self.selected
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        key = e.key()
        changed = False
        if e.matches(QKeySequence.StandardKey.Undo):
            changed = s.undo()
            self.selected = set()
        elif e.matches(QKeySequence.StandardKey.Redo):
            changed = s.redo()
            self.selected = set()
        elif e.matches(QKeySequence.StandardKey.SelectAll):
            self.selected = set(range(len(self._doc.notes)))
        elif key == Qt.Key.Key_Escape:
            if self._drag and self._drag["kind"] in ("move", "resize"):
                s.cancel_gesture()
                self._range = None
            self._drag = None
            self.selected = set()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            changed = s.delete(sel)
            self.selected = set()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            d = (12 if shift else 1) * (1 if key == Qt.Key.Key_Up else -1)
            changed = s.move(sel, 0, d)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            d = (self._doc.meta.steps_per_beat if shift else 1) * (1 if key == Qt.Key.Key_Right else -1)
            changed = s.move(sel, d, 0)
        elif key == Qt.Key.Key_H:
            changed = s.toggle_hand(sel)
        elif key == Qt.Key.Key_D and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            new = s.duplicate(sel)
            if new:
                self.selected, changed = set(new), True
        else:
            return super().keyPressEvent(e)
        self.selection_changed.emit()
        if changed:
            self.edited.emit()
        self.update()

    # ── painting ──────────────────────────────────────────────────────

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(24, 24, 24))
        doc = self._doc
        if doc is None or (not doc.notes and not self.editable):
            p.setPen(QColor(120, 120, 120))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "フレーズがありません")
            return

        meta = doc.meta
        g = self._geom()
        lo, hi, total_steps, roll_h, row_h, step_w = g

        def y_of(pitch: int) -> float:
            return (hi - pitch) * row_h

        # rows: black keys darker, C rows labelled
        small = QFont()
        small.setPointSize(8)
        p.setFont(small)
        for pitch in range(lo, hi + 1):
            y = y_of(pitch)
            if pitch % 12 in BLACK_KEYS:
                p.fillRect(QRectF(GUTTER, y, self.width() - GUTTER, row_h), QColor(30, 30, 30))
            if pitch % 12 == 0:
                p.setPen(QColor(60, 60, 60))
                p.drawLine(int(GUTTER), int(y + row_h), self.width(), int(y + row_h))
                p.setPen(QColor(150, 150, 150))
                p.drawText(QRectF(2, y - 2, GUTTER - 6, max(row_h, 12) + 4),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                           midi_to_logic_name(pitch))

        # bar / beat lines
        beat_steps = meta.steps_per_beat * 4 // meta.time_sig_den
        for s in range(total_steps + 1):
            x = GUTTER + s * step_w
            if s % meta.steps_per_bar == 0:
                p.setPen(QPen(QColor(110, 110, 110), 1))
                if s < total_steps:
                    p.drawText(int(x + 3), 11, str(s // meta.steps_per_bar + 1))
            elif beat_steps and s % beat_steps == 0:
                p.setPen(QPen(QColor(52, 52, 52), 1))
            elif self.editable and step_w >= 6:
                p.setPen(QPen(QColor(36, 36, 36), 1))
            else:
                continue
            p.drawLine(int(x), 0, int(x), int(roll_h))

        # notes
        for i, n in enumerate(doc.notes):
            rect = self._note_rect(i, g)
            color = QColor(RH_COLOR if n.hand == "R" else LH_COLOR)
            color.setAlpha(90 + int(165 * n.velocity / 127))
            if i in self.selected:
                p.setPen(QPen(QColor(255, 255, 255), 2))
            elif i in self._flagged:
                p.setPen(QPen(QColor(255, 82, 82), 2))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(rect, 2, 2)

        # rubber band
        if self._drag and self._drag["kind"] == "band":
            p.setPen(QPen(QColor(200, 200, 200), 1, Qt.PenStyle.DashLine))
            p.setBrush(QColor(255, 255, 255, 25))
            p.drawRect(QRectF(self._drag["origin"], self._drag["now"]).normalized())

        # pedal strip
        y0 = roll_h + 4
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(102, 187, 106))
        down_at = None
        for ev in doc.pedal:
            s = (ev.bar - 1) * meta.steps_per_bar + ev.step
            if ev.down and down_at is None:
                down_at = s
            elif not ev.down and down_at is not None:
                p.drawRect(QRectF(GUTTER + down_at * step_w, y0, max((s - down_at) * step_w - 2, 1), PEDAL_H - 4))
                down_at = None
            elif ev.down and down_at is not None:   # re-pedal
                p.drawRect(QRectF(GUTTER + down_at * step_w, y0, max((s - down_at) * step_w - 2, 1), PEDAL_H - 4))
                down_at = s
        if down_at is not None:
            p.drawRect(QRectF(GUTTER + down_at * step_w, y0, (total_steps - down_at) * step_w, PEDAL_H - 4))
        p.setPen(QColor(150, 150, 150))
        p.drawText(QRectF(2, y0 - 2, GUTTER - 6, PEDAL_H), Qt.AlignmentFlag.AlignRight, "Ped")
