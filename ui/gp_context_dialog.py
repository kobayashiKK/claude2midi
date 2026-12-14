"""
Guitar Pro excerpt picker: choose bars (or a section) and tracks, preview what
Claude will read, and hand the selection to Claude Desktop.

"Claude に渡す" saves the selection where the MCP server's
get_selected_song_context tool reads it, and copies a request template to the
clipboard for the user to paste into Claude Desktop.
"""
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                             QSpinBox, QPlainTextEdit, QPushButton, QDialogButtonBox, QGroupBox, QApplication)
from PyQt6.QtCore import Qt, QTimer

from core.gp_import import GPSong, GPImportError, build_context, MAX_CONTEXT_BARS
from core.phrase_library import save_gp_selection


class GPContextDialog(QDialog):
    def __init__(self, song: GPSong, selection: dict | None = None, parent=None):
        super().__init__(parent)
        self.song = song
        self.setWindowTitle(f"Guitar Pro — {song.title}")
        self.resize(980, 720)

        root = QVBoxLayout(self)
        tempo = ", ".join(f"{bpm:g} BPM（{b}小節〜）" for b, bpm in song.tempo_changes)
        info = QLabel(f"<b>{song.title}</b>　{len(song.bars)}小節 · {song.key_name} · {tempo}")
        root.addWidget(info)

        top = QHBoxLayout()
        # sections
        sec_box = QGroupBox("セクション（クリックで範囲を選択）")
        sl = QVBoxLayout(sec_box)
        self.sections = QListWidget()
        for name, first, last in song.sections():
            item = QListWidgetItem(f"{name}　{first}〜{last}小節")
            item.setData(Qt.ItemDataRole.UserRole, (first, last))
            self.sections.addItem(item)
        self.sections.itemClicked.connect(self._pick_section)
        sl.addWidget(self.sections)
        top.addWidget(sec_box, 1)

        # tracks
        tr_box = QGroupBox("Claude に聴かせるトラック")
        tl = QVBoxLayout(tr_box)
        self.tracks = QListWidget()
        chosen = set(selection.get("tracks") or []) if selection else None
        for t in song.tracks:
            item = QListWidgetItem(f"[{t.index}] {t.name}（{t.instrument or '?'}）")
            item.setData(Qt.ItemDataRole.UserRole, t.index)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            on = (t.index in chosen) if chosen else bool(t.events)
            item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            self.tracks.addItem(item)
        self.tracks.itemChanged.connect(self._schedule)
        tl.addWidget(self.tracks)
        top.addWidget(tr_box, 1)
        root.addLayout(top, 2)

        # bar range
        rng = QHBoxLayout()
        self.first = QSpinBox()
        self.last = QSpinBox()
        for s in (self.first, self.last):
            s.setRange(1, len(song.bars))
        first, last = (selection["first_bar"], selection["last_bar"]) if selection else (1, min(8, len(song.bars)))
        self.first.setValue(first)
        self.last.setValue(last)
        self.first.valueChanged.connect(self._schedule)
        self.last.valueChanged.connect(self._schedule)
        rng.addWidget(QLabel("小節"))
        rng.addWidget(self.first)
        rng.addWidget(QLabel("〜"))
        rng.addWidget(self.last)
        rng.addWidget(QLabel(f"（最大 {MAX_CONTEXT_BARS} 小節）"))
        rng.addStretch()
        root.addLayout(rng)

        # preview
        root.addWidget(QLabel("Claude に渡す内容（プレビュー）"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        f = self.preview.font()
        f.setFamily("Menlo")
        self.preview.setFont(f)
        root.addWidget(self.preview, 3)
        self.warn = QLabel()
        self.warn.setStyleSheet("color: #ffb74d;")
        self.warn.setWordWrap(True)
        root.addWidget(self.warn)

        buttons = QDialogButtonBox()
        self.send_btn = QPushButton("Claude に渡す（選択を保存＋依頼文をコピー）")
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self._send)
        buttons.addButton(self.send_btn, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close).clicked.connect(self.reject)
        root.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._update_preview)
        self.request_text = ""
        self._update_preview()

    # ── state ─────────────────────────────────────────────────────────

    def selected_tracks(self) -> list[int]:
        out = []
        for i in range(self.tracks.count()):
            item = self.tracks.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def _pick_section(self, item: QListWidgetItem):
        first, last = item.data(Qt.ItemDataRole.UserRole)
        self.first.blockSignals(True)
        self.first.setValue(first)
        self.first.blockSignals(False)
        self.last.setValue(min(last, first + MAX_CONTEXT_BARS - 1))
        self._schedule()

    def _schedule(self, *_):
        self._timer.start()

    def _update_preview(self):
        if self.last.value() < self.first.value():
            self.last.setValue(self.first.value())
        try:
            ctx = build_context(self.song, self.first.value(), self.last.value(), self.selected_tracks())
        except GPImportError as e:
            self.preview.setPlainText("")
            self.warn.setText(str(e))
            self.send_btn.setEnabled(False)
            return
        self.preview.setPlainText(ctx.text)
        self.warn.setText("\n".join(ctx.warnings))
        self.send_btn.setEnabled(True)

    def _send(self):
        first, last = self.first.value(), self.last.value()
        save_gp_selection(self.song.path, first, last, self.selected_tracks())
        section = self.song.section_of(first)
        where = f"{self.song.title} の {first}〜{last}小節" + (f"（{section}）" if section else "")
        self.request_text = (f"claude2midi で選択した Guitar Pro の範囲（{where}）に合わせて、"
                             f"ピアノのフレーズを作って。\nイメージ: ")
        QApplication.clipboard().setText(self.request_text)
        self.accept()
