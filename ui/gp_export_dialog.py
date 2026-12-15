"""
Dialog: write the current phrase into a piano track of a Guitar Pro file.

Pick the .gp, the piano track and the first bar (defaults to the bar the
phrase was written for).  The result is saved as a new file next to the
original (``<name>_claude2midi.gp``); the original is never modified.
"""
from pathlib import Path

from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit, QPushButton,
                             QComboBox, QSpinBox, QFileDialog, QMessageBox, QDialogButtonBox)
from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices

from core.gp_export import GPExportError, ExportResult, list_tracks, write_phrase
from core.phrase_model import PhraseDocument


class GPExportDialog(QDialog):
    def __init__(self, doc: PhraseDocument, title: str, gp_path: str = "", first_bar: int = 1, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Guitar Pro に書き込む")
        self.setMinimumWidth(560)
        self.doc = doc
        self.result: ExportResult | None = None
        self._tracks = []

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"「{title}」（{doc.meta.bars}小節・{len(doc.notes)}ノート）を Guitar Pro のピアノトラックに書き込みます。\n"
                             "元のファイルは変更せず、「<ファイル名>_claude2midi.gp」として保存します。"))
        form = QFormLayout()
        row = QHBoxLayout()
        self.path = QLineEdit(gp_path)
        self.path.setReadOnly(True)
        pick = QPushButton("選ぶ…")
        pick.clicked.connect(self._pick)
        row.addWidget(self.path, 1)
        row.addWidget(pick)
        form.addRow("GP ファイル", row)
        self.track = QComboBox()
        form.addRow("書き込むトラック", self.track)
        self.first = QSpinBox()
        self.first.setRange(1, 9999)
        self.first.setValue(max(1, first_bar))
        self.first.valueChanged.connect(self._update)
        form.addRow("書き込み開始小節", self.first)
        lay.addLayout(form)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: #9aa;")
        lay.addWidget(self.info)

        buttons = QDialogButtonBox()
        self.ok = buttons.addButton("書き込む", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QDialogButtonBox.ButtonRole.RejectRole)
        self.ok.clicked.connect(self._write)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.track.currentIndexChanged.connect(self._update)
        self._load_tracks()

    def _pick(self):
        start = self.path.text() or str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "Guitar Pro ファイル（.gp）", start, "Guitar Pro 7/8 (*.gp)")
        if path:
            self.path.setText(path)
            self._load_tracks()

    def _load_tracks(self):
        self.track.blockSignals(True)
        self.track.clear()
        self._tracks = []
        path = self.path.text()
        if path:
            try:
                self._tracks = list_tracks(path)
            except GPExportError as e:
                self.info.setText(f"⚠️ {e}")
        for t in self._tracks:
            label = f"[{t.index}] {t.name}（{t.instrument_type or '?'}・{t.staff_count}段）"
            self.track.addItem(label if t.is_keyboard else label + " — ピアノではないため不可", t.index)
            if not t.is_keyboard:
                item = self.track.model().item(self.track.count() - 1)
                item.setEnabled(False)
        keyboard = [i for i, t in enumerate(self._tracks) if t.is_keyboard]
        if keyboard:
            self.track.setCurrentIndex(keyboard[0])
        self.track.blockSignals(False)
        self._update()

    def _update(self):
        last = self.first.value() + self.doc.meta.bars - 1
        if not self.path.text():
            self.info.setText("書き込む .gp ファイルを選んでください。")
        elif not any(t.is_keyboard for t in self._tracks):
            if self._tracks:
                self.info.setText("⚠️ ピアノ（鍵盤）トラックがありません。Guitar Pro でピアノトラックを追加して保存してから選んでください。")
        else:
            self.info.setText(f"GP の {self.first.value()}〜{last} 小節のこのトラックの内容を置き換えます。"
                              "右手は上の段、左手は下の段に書きます。")
        self.ok.setEnabled(bool(self._tracks) and any(t.is_keyboard for t in self._tracks))

    def _write(self):
        index = self.track.currentData()
        if index is None:
            return
        try:
            self.result = write_phrase(self.doc, self.path.text(), int(index), self.first.value())
        except (GPExportError, OSError) as e:
            QMessageBox.warning(self, "書き込めませんでした", str(e))
            return
        r = self.result
        msg = f"{r.first_bar}〜{r.last_bar}小節に {r.notes_written} ノートを書き込みました。\n\n{r.path}"
        if r.warnings:
            msg += "\n\n" + "\n".join(f"・{w}" for w in r.warnings)
        box = QMessageBox(QMessageBox.Icon.Information, "書き込みました", msg, parent=self)
        open_btn = box.addButton("Guitar Pro で開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(r.path)))
        self.accept()
