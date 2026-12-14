"""
Main window: Claude Desktop registration, phrase library browser, piano roll,
preview and drag-to-Logic.

New phrases written by the MCP server appear automatically (folder watch) and
are selected, so the flow is: ask in Claude Desktop → phrase shows up here →
preview → drag into Logic.

The dragged / previewed MIDI is re-rendered from the phrase JSON with the
current export settings (humanisation, hand split, velocity tweaks), into a
per-session temp folder named after the phrase so Logic names the region.
"""
import json
import tempfile
from pathlib import Path

from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QListWidget,
                             QListWidgetItem, QLabel, QPushButton, QPlainTextEdit, QMessageBox, QFrame,
                             QFileDialog)
from PyQt6.QtCore import Qt, QFileSystemWatcher, QTimer, QUrl, QSettings
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut

from core import desktop_config
from core.export_options import ExportOptions
from core.gp_import import GPImportError, load_gp
from core.phrase_library import list_phrases, library_dir, SavedPhrase, slugify, load_gp_selection
from core.theory_check import check_phrase
from midi_io.preview_player import PreviewPlayer
from ui.drag_export_widget import DragExportWidget
from ui.export_options_widget import ExportOptionsWidget
from ui.floating_drag_chip import FloatingDragChip
from ui.gp_context_dialog import GPContextDialog
from ui.piano_roll_widget import PianoRollWidget

from core import __version__ as APP_VERSION
LEVEL_JP = {"error": "エラー", "warning": "注意", "info": "情報"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"claude2midi {APP_VERSION}")
        self.resize(1140, 860)

        self._lib = library_dir()
        self._phrases: list[SavedPhrase] = []
        self._current: SavedPhrase | None = None
        self._known_names: set[str] = set()
        self._player = PreviewPlayer()
        self._chip = FloatingDragChip()
        self._settings = QSettings("claude2midi", "claude2midi")
        self._options = self._load_options()
        self._export_dir = Path(tempfile.mkdtemp(prefix="claude2midi-"))
        self._rendered: bytes | None = None

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)

        # ── Claude Desktop registration bar ──
        bar = QFrame()
        bar.setStyleSheet("QFrame { background: #262626; border-radius: 6px; }")
        bar_l = QHBoxLayout(bar)
        self._status = QLabel()
        self._register_btn = QPushButton()
        self._register_btn.clicked.connect(self._register)
        open_btn = QPushButton("保存フォルダを開く")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._lib))))
        gp_btn = QPushButton("GPファイルを開く…")
        gp_btn.setToolTip("Guitar Pro の範囲とトラックを選び、それに合うピアノを Claude に頼めます")
        gp_btn.clicked.connect(self._open_gp)
        self._chip_btn = QPushButton("フローティングチップ")
        self._chip_btn.setCheckable(True)
        self._chip_btn.toggled.connect(lambda on: self._chip.show() if on else self._chip.hide())
        bar_l.addWidget(self._status, 1)
        bar_l.addWidget(self._register_btn)
        bar_l.addWidget(gp_btn)
        bar_l.addWidget(open_btn)
        bar_l.addWidget(self._chip_btn)
        outer.addWidget(bar)

        # ── list | detail ──
        split = QSplitter(Qt.Orientation.Horizontal)
        self._list = QListWidget()
        self._list.setMinimumWidth(260)
        self._list.currentRowChanged.connect(self._select_row)
        split.addWidget(self._list)

        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(6, 0, 0, 0)
        self._title = QLabel("—")
        tf = self._title.font()
        tf.setPointSize(15)
        tf.setBold(True)
        self._title.setFont(tf)
        self._meta = QLabel()
        self._meta.setStyleSheet("color: #9aa;")
        self._roll = PianoRollWidget()
        self._plan = QPlainTextEdit()
        self._plan.setReadOnly(True)
        self._plan.setMaximumHeight(100)
        self._options_w = ExportOptionsWidget(self._options)
        self._options_w.changed.connect(self._options_changed)

        play_row = QHBoxLayout()
        self._play_btn = QPushButton("▶ 試聴（内蔵音源）")
        self._play_btn.clicked.connect(self._toggle_play)
        self._play_btn.setShortcut(QKeySequence(Qt.Key.Key_Space))
        play_row.addWidget(self._play_btn)
        play_row.addStretch()

        self._drag = DragExportWidget()
        dl.addWidget(self._title)
        dl.addWidget(self._meta)
        dl.addWidget(self._roll, 1)
        dl.addLayout(play_row)
        dl.addWidget(self._options_w)
        dl.addWidget(self._plan)
        dl.addWidget(self._drag)
        split.addWidget(detail)
        split.setStretchFactor(1, 1)
        outer.addWidget(split, 1)

        self.statusBar().showMessage(f"保存フォルダ: {self._lib}")

        # ── folder watch (debounced: the server writes .mid then .json) ──
        self._watcher = QFileSystemWatcher([str(self._lib)])
        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(300)
        self._reload_timer.timeout.connect(lambda: self.reload(select_new=True))
        self._watcher.directoryChanged.connect(lambda _p: self._reload_timer.start())

        self._play_timer = QTimer(self)
        self._play_timer.setInterval(300)
        self._play_timer.timeout.connect(self._update_play_button)

        QShortcut(QKeySequence("Ctrl+R"), self, activated=lambda: self.reload(select_new=False))

        self._refresh_registration()
        self.reload(select_new=False)
        if self._list.count():
            self._list.setCurrentRow(0)

    # ── Claude Desktop ────────────────────────────────────────────────

    def _refresh_registration(self):
        state = desktop_config.registration_status(desktop_config.server_entry())
        text, button = {
            "registered": ("✅ Claude Desktop に登録済み — Claude Desktop で頼むと、ここにフレーズが届きます", "再登録"),
            "outdated": ("⚠️ Claude Desktop の登録が古いパスを指しています（アプリを移動した？）", "登録を更新"),
            "missing": ("Claude Desktop に未登録です。登録すると Claude Desktop から使えます", "Claude Desktop に登録"),
            "unreadable": ("⚠️ Claude Desktop の設定ファイルを読めません（JSON が壊れている可能性）", "登録を試す"),
        }[state]
        self._status.setText(text)
        self._register_btn.setText(button)

    def _register(self):
        try:
            backup = desktop_config.register(desktop_config.server_entry())
        except Exception as e:
            QMessageBox.warning(self, "登録できませんでした",
                                f"{e}\n\n設定ファイル: {desktop_config.config_path()}")
            return
        self._refresh_registration()
        msg = "Claude Desktop を再起動すると claude2midi が使えるようになります。"
        if backup:
            msg += f"\n\n以前の設定のバックアップ:\n{backup}"
        QMessageBox.information(self, "登録しました", msg)

    # ── Guitar Pro ────────────────────────────────────────────────────

    def _open_gp(self):
        selection = load_gp_selection()
        last_dir = self._settings.value("gp_dir", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "Guitar Pro ファイルを開く", last_dir,
                                              "Guitar Pro (*.gp *.gpx *.gp5 *.gp4 *.gp3)")
        if not path:
            return
        self._settings.setValue("gp_dir", str(Path(path).parent))
        try:
            song = load_gp(path)
        except GPImportError as e:
            QMessageBox.warning(self, "読み込めませんでした", str(e))
            return
        same_file = selection if selection and selection.get("path") == song.path else None
        dlg = GPContextDialog(song, same_file, self)
        if dlg.exec() and dlg.request_text:
            QMessageBox.information(
                self, "Claude Desktop で依頼してください",
                "選択した範囲を保存し、依頼文をクリップボードにコピーしました。\n\n"
                "Claude Desktop に貼り付けて、「イメージ:」の後にピアノのイメージを書き足して送信してください。\n\n"
                + dlg.request_text)

    # ── library ───────────────────────────────────────────────────────

    def reload(self, select_new: bool):
        current_name = self._current.name if self._current else None
        self._phrases = list_phrases(self._lib, limit=200)
        new_names = {p.name for p in self._phrases} - self._known_names
        first_load = not self._known_names
        self._known_names = {p.name for p in self._phrases}

        self._list.blockSignals(True)
        self._list.clear()
        for p in self._phrases:
            m = p.doc.meta
            item = QListWidgetItem(f"{p.title}\n{p.created.replace('T', ' ')}  ·  {m.bars}小節 {m.bpm:g}BPM {m.key}")
            self._list.addItem(item)
        self._list.blockSignals(False)

        names = [p.name for p in self._phrases]
        if select_new and new_names and not first_load:
            newest = max(new_names)
            self._list.setCurrentRow(names.index(newest))
            self.statusBar().showMessage(f"新しいフレーズ: {self._phrases[names.index(newest)].title}", 5000)
        elif current_name in names:
            self._list.blockSignals(True)
            self._list.setCurrentRow(names.index(current_name))
            self._list.blockSignals(False)
        elif self._phrases:
            self._list.setCurrentRow(0)
        else:
            self._show(None)

    def _select_row(self, row: int):
        self._show(self._phrases[row] if 0 <= row < len(self._phrases) else None)

    def _show(self, phrase: SavedPhrase | None):
        self._player.stop()
        self._current = phrase
        if phrase is None:
            self._title.setText("—")
            self._meta.setText("Claude Desktop でフレーズを頼むと、ここに表示されます")
            self._roll.set_phrase(None)
            self._plan.setPlainText("")
            self._rendered = None
            self._drag.set_midi_file(None)
            self._chip.set_midi_file(None)
            self._chip.set_info("")
            self._update_play_button()
            return
        doc = phrase.doc
        m = doc.meta
        findings = check_phrase(doc)
        flagged = {i for f in findings if f.level != "info" for i in f.note_indexes}
        self._title.setText(phrase.title)
        meta_text = (f"{m.bars}小節 · {m.time_sig_num}/{m.time_sig_den} · {m.bpm:g} BPM · {m.key} · "
                     f"{len(doc.notes)} ノート")
        src = phrase.source or {}
        if src.get("gp_first_bar"):
            song = f"「{src['song']}」の" if src.get("song") else ""
            meta_text += f"　→ {song}GP {src['gp_first_bar']}小節に対応：Logic の {src['gp_first_bar']} 小節目にドロップ"
        self._meta.setText(meta_text)
        self._roll.set_phrase(doc, flagged)
        text = doc.plan
        if findings:
            text += "\n\n" + "\n".join(f"[{LEVEL_JP.get(f.level, f.level)}] {f.message}" for f in findings)
        self._plan.setPlainText(text)
        self._chip.set_info(phrase.title)
        self._render_current()
        self._update_play_button()

    # ── export settings / rendering ───────────────────────────────────

    def _load_options(self) -> ExportOptions:
        try:
            return ExportOptions.from_dict(json.loads(self._settings.value("export_options", "{}") or "{}"))
        except (TypeError, ValueError):
            return ExportOptions()

    def _options_changed(self, options: ExportOptions):
        self._options = options
        self._settings.setValue("export_options", json.dumps(options.to_dict()))
        self._player.stop()
        self._render_current()
        self._update_play_button()

    def _render_current(self):
        """Re-render the selected phrase with the current settings for drag/preview."""
        if self._current is None:
            return
        try:
            self._rendered = self._options.render(self._current.doc)
            path = self._export_dir / f"{slugify(self._current.title)}.mid"
            path.write_bytes(self._rendered)
        except Exception as e:   # never leave the UI pointing at a stale file silently
            self._rendered = None
            self._drag.set_midi_file(None)
            self._chip.set_midi_file(None)
            self.statusBar().showMessage(f"MIDI を書き出せませんでした: {e}", 8000)
            return
        self._drag.set_midi_file(str(path))
        self._chip.set_midi_file(str(path))

    # ── preview ───────────────────────────────────────────────────────

    def _toggle_play(self):
        if self._player.is_playing:
            self._player.stop()
        elif self._rendered is not None:
            err = self._player.play(self._rendered)
            if err:
                self.statusBar().showMessage(err, 5000)
            else:
                self._play_timer.start()
        self._update_play_button()

    def _update_play_button(self):
        playing = self._player.is_playing
        if not playing:
            self._play_timer.stop()
        self._play_btn.setText("■ 停止" if playing else "▶ 試聴（内蔵音源）")
        self._play_btn.setEnabled(self._current is not None and self._player.available)

    def closeEvent(self, event):
        self._player.stop()
        self._chip.close()
        super().closeEvent(event)
