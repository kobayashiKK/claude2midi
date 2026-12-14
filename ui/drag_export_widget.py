"""
Drop-zone widget: drag the selected phrase's .mid into Logic Pro.

Adapted from gp2logic's DragExportWidget — here the MIDI already exists as a
file in the phrase library, so the drag hands Logic that file directly.
"""
import shutil

from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget, QPushButton, QHBoxLayout, QFileDialog
from PyQt6.QtCore import Qt, QMimeData, QUrl
from PyQt6.QtGui import QDrag, QFont


class DragExportWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._midi_path: str | None = None

        self.setMinimumHeight(80)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = QFont()
        font.setPointSize(13)
        font.setBold(True)
        self._label.setFont(font)
        layout.addWidget(self._label)

        btn_layout = QHBoxLayout()
        self._save_btn = QPushButton("MIDIファイルとして保存…")
        self._save_btn.clicked.connect(self._save_file)
        btn_layout.addStretch()
        btn_layout.addWidget(self._save_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        self.set_midi_file(None)

    def set_midi_file(self, path: str | None):
        self._midi_path = path
        ready = path is not None
        self._save_btn.setEnabled(ready)
        self._label.setText("ここから Logic のトラック領域へドラッグ  ▶▶▶" if ready
                            else "フレーズを選択してください")
        color = "#1e4a7b" if ready else "#2a2a2a"
        border = "#4fc3f7" if ready else "#555"
        self.setStyleSheet(
            f"DragExportWidget {{ background: {color}; border: 2px dashed {border}; border-radius: 8px; }}")

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._midi_path is None:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self._midi_path)])
        drag.setMimeData(mime)
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        drag.exec(Qt.DropAction.CopyAction)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def _save_file(self):
        if self._midi_path is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "MIDIファイルを保存", "", "MIDI Files (*.mid)")
        if path:
            shutil.copyfile(self._midi_path, path)
