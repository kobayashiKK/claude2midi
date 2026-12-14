"""
Export settings panel: humanisation, chord roll, hand split, velocity tweaks.

Emits ``changed`` with a fresh ExportOptions whenever any control moves.
"""
import random

from PyQt6.QtWidgets import (QGroupBox, QGridLayout, QCheckBox, QSpinBox, QDoubleSpinBox, QLabel,
                             QPushButton, QHBoxLayout, QWidget)
from PyQt6.QtCore import pyqtSignal

from core.export_options import ExportOptions


class ExportOptionsWidget(QGroupBox):
    changed = pyqtSignal(object)   # ExportOptions

    def __init__(self, options: ExportOptions, parent=None):
        super().__init__("書き出し設定", parent)
        self._building = True
        g = QGridLayout(self)
        g.setHorizontalSpacing(14)

        # row 0: humanize
        self.humanize = QCheckBox("ヒューマナイズ")
        self.humanize.setToolTip("OFF にするとグリッドぴったり（クオンタイズ済み）で書き出します")
        self.timing = self._dspin(0, 40, 1, " ms", "発音タイミングの揺れ（±）")
        self.vel_range = self._spin(0, 30, "", "ベロシティの揺れ（±）")
        self.accent = QCheckBox("拍頭アクセント")
        self.accent_amount = self._spin(0, 30, "", "小節頭に加えるベロシティ（拍頭はその半分）")
        g.addWidget(self.humanize, 0, 0)
        g.addWidget(self._pair("タイミング ±", self.timing), 0, 1)
        g.addWidget(self._pair("ベロシティ ±", self.vel_range), 0, 2)
        g.addWidget(self._pair(self.accent, self.accent_amount), 0, 3)

        # row 1: seed, chord roll, split
        self.seed = self._spin(0, 99999, "", "同じシードなら毎回同じ揺れになります")
        reroll = QPushButton("🎲 振り直し")
        reroll.setToolTip("別の揺れ方を試す")
        reroll.clicked.connect(lambda: self.seed.setValue(random.randint(1, 99999)))
        self.chord_roll = QCheckBox("和音ロール")
        self.chord_roll.setToolTip("同時に弾く和音を低音→高音へわずかにずらします")
        self.chord_roll_ms = self._dspin(1, 80, 1, " ms", "1音ごとの遅れ")
        self.split = QCheckBox("右手/左手を別トラック")
        self.split.setToolTip("Logic にドロップすると右手・左手が別リージョン（別トラック）になります")
        g.addWidget(self._pair("シード", self.seed, reroll), 1, 0, 1, 2)
        g.addWidget(self._pair(self.chord_roll, self.chord_roll_ms), 1, 2)
        g.addWidget(self.split, 1, 3)

        # row 2: velocity adjust
        self.vel_offset = self._spin(-40, 40, "", "全体のベロシティを上下させます")
        self.dynamics = self._spin(50, 150, " %", "強弱の幅（100% = そのまま、小さいほど均一）")
        self.dynamics.setSingleStep(5)
        reset = QPushButton("初期値に戻す")
        reset.clicked.connect(lambda: self.set_options(ExportOptions()))
        g.addWidget(self._pair("ベロシティ補正", self.vel_offset), 2, 0, 1, 2)
        g.addWidget(self._pair("強弱の幅", self.dynamics), 2, 2)
        g.addWidget(reset, 2, 3)

        for w in (self.humanize, self.accent, self.chord_roll, self.split):
            w.toggled.connect(self._emit)
        for w in (self.timing, self.vel_range, self.accent_amount, self.seed, self.chord_roll_ms,
                  self.vel_offset, self.dynamics):
            w.valueChanged.connect(self._emit)
        self.humanize.toggled.connect(self._update_enabled)
        self.accent.toggled.connect(self._update_enabled)
        self.chord_roll.toggled.connect(self._update_enabled)

        self.set_options(options)
        self._building = False

    # ── helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _spin(lo, hi, suffix, tip) -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setSuffix(suffix)
        s.setToolTip(tip)
        return s

    @staticmethod
    def _dspin(lo, hi, decimals, suffix, tip) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setSuffix(suffix)
        s.setToolTip(tip)
        return s

    @staticmethod
    def _pair(label, *widgets) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(QLabel(label) if isinstance(label, str) else label)
        for x in widgets:
            h.addWidget(x)
        h.addStretch()
        return w

    def _update_enabled(self):
        on = self.humanize.isChecked()
        for w in (self.timing, self.vel_range, self.accent, self.seed, self.chord_roll):
            w.setEnabled(on)
        self.accent_amount.setEnabled(on and self.accent.isChecked())
        self.chord_roll_ms.setEnabled(on and self.chord_roll.isChecked())

    # ── state ─────────────────────────────────────────────────────────

    def options(self) -> ExportOptions:
        return ExportOptions(
            humanize=self.humanize.isChecked(),
            timing_ms=self.timing.value(),
            velocity_range=self.vel_range.value(),
            downbeat_accent=self.accent.isChecked(),
            accent_amount=self.accent_amount.value(),
            chord_roll=self.chord_roll.isChecked(),
            chord_roll_ms=self.chord_roll_ms.value(),
            seed=self.seed.value(),
            split_hands=self.split.isChecked(),
            velocity_offset=self.vel_offset.value(),
            dynamics_percent=self.dynamics.value(),
        )

    def set_options(self, o: ExportOptions):
        was = self._building
        self._building = True
        self.humanize.setChecked(o.humanize)
        self.timing.setValue(o.timing_ms)
        self.vel_range.setValue(o.velocity_range)
        self.accent.setChecked(o.downbeat_accent)
        self.accent_amount.setValue(o.accent_amount)
        self.chord_roll.setChecked(o.chord_roll)
        self.chord_roll_ms.setValue(o.chord_roll_ms)
        self.seed.setValue(o.seed)
        self.split.setChecked(o.split_hands)
        self.vel_offset.setValue(o.velocity_offset)
        self.dynamics.setValue(o.dynamics_percent)
        self._update_enabled()
        self._building = was
        if not was:
            self.changed.emit(self.options())

    def _emit(self, *_):
        if not self._building:
            self.changed.emit(self.options())
