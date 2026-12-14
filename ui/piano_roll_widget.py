"""
Read-only piano roll for a PhraseDocument.

Right hand = blue, left hand = orange, opacity follows velocity, notes with
theory findings get a red outline.  The bottom strip shows the sustain pedal.
Octave labels use Logic's numbering (C3 = middle C).
"""
from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QPainter, QColor, QPen, QFont

from core.phrase_model import PhraseDocument
from core.pitch import midi_to_logic_name

RH_COLOR = QColor(79, 195, 247)
LH_COLOR = QColor(255, 183, 77)
GUTTER = 44
PEDAL_H = 14
BLACK_KEYS = {1, 3, 6, 8, 10}


class PianoRollWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._doc: PhraseDocument | None = None
        self._flagged: set[int] = set()
        self.setMinimumHeight(260)

    def set_phrase(self, doc: PhraseDocument | None, flagged: set[int] | None = None):
        self._doc = doc
        self._flagged = flagged or set()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(24, 24, 24))
        doc = self._doc
        if doc is None or not doc.notes:
            p.setPen(QColor(120, 120, 120))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "フレーズがありません")
            return

        meta = doc.meta
        lo = min(n.pitch for n in doc.notes) - 2
        hi = max(n.pitch for n in doc.notes) + 2
        rows = hi - lo + 1
        total_steps = meta.bars * meta.steps_per_bar
        roll_h = self.height() - PEDAL_H - 4
        row_h = roll_h / rows
        step_w = (self.width() - GUTTER - 4) / total_steps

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
            else:
                continue
            p.drawLine(int(x), 0, int(x), int(roll_h))

        # notes
        for i, n in enumerate(doc.notes):
            start = (n.bar - 1) * meta.steps_per_bar + n.step
            rect = QRectF(GUTTER + start * step_w, y_of(n.pitch) + 1,
                          max(n.length * step_w - 1, 2), max(row_h - 2, 2))
            color = QColor(RH_COLOR if n.hand == "R" else LH_COLOR)
            color.setAlpha(90 + int(165 * n.velocity / 127))
            p.setPen(QPen(QColor(255, 82, 82), 2) if i in self._flagged else Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(rect, 2, 2)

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
