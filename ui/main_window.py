"""
Main window: Claude Desktop registration, phrase library browser, piano roll,
preview and drag-to-Logic.

New phrases written by the MCP server appear automatically (folder watch) and
are selected, so the flow is: ask in Claude Desktop → phrase shows up here →
preview → drag into Logic.

The piano roll is editable (see ui/piano_roll_widget.py for the gestures).
Edits are kept in an EditSession; preview and drag use the edited notes at
once, and 「保存」 stores them as a new phrase ("<title> 編集") so the original
stays untouched and Claude can load the edited version.

The dragged / previewed MIDI is re-rendered from the phrase JSON with the
current export settings (humanisation, hand split, velocity tweaks), into a
per-session temp folder named after the phrase so Logic names the region.
"""
import json
import tempfile
from pathlib import Path

from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QListWidget,
                             QListWidgetItem, QLabel, QPushButton, QPlainTextEdit, QMessageBox, QFrame,
                             QFileDialog, QSpinBox)
from PyQt6.QtCore import Qt, QFileSystemWatcher, QTimer, QUrl, QSettings
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut

from core import desktop_config
from core.export_options import ExportOptions
from core.gp_import import GPImportError, load_gp
from core.phrase_edit import EditSession
from core.phrase_library import list_phrases, library_dir, SavedPhrase, slugify, load_gp_selection, save_phrase
from core.pitch import midi_to_logic_name
from core.theory_check import check_phrase
from midi_io.preview_player import PreviewPlayer
from ui.drag_export_widget import DragExportWidget
from ui.export_options_widget import ExportOptionsWidget
from ui.floating_drag_chip import FloatingDragChip
from ui.gp_context_dialog import GPContextDialog
from ui.gp_export_dialog import GPExportDialog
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
        self._session: EditSession | None = None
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
        self._roll.edited.connect(self._edited)
        self._roll.selection_changed.connect(self._selection_changed)
        self._roll.setToolTip("クリックで選択・ドラッグで移動・右端ドラッグで長さ・空白をダブルクリックで追加\n"
                              "⌫ 削除 / ↑↓ 半音（⇧ オクターブ）/ ←→ 1ステップ（⇧ 1拍）/ H 左右の手を入替 / "
                              "⌘D 複製 / ⌘A 全選択 / ⌘Z 取り消し / ⇧⌘Z やり直し")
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
        play_row.addSpacing(16)
        self._sel_label = QLabel()
        self._sel_label.setStyleSheet("color: #9aa;")
        self._vel = QSpinBox()
        self._vel.setRange(1, 127)
        self._vel.setPrefix("ベロシティ ")
        self._vel.setToolTip("選択中のノートのベロシティ")
        self._vel.editingFinished.connect(self._apply_velocity)
        self._undo_btn = QPushButton("取り消し")
        self._undo_btn.clicked.connect(lambda: self._history(undo=True))
        self._redo_btn = QPushButton("やり直し")
        self._redo_btn.clicked.connect(lambda: self._history(undo=False))
        self._discard_btn = QPushButton("変更を破棄")
        self._discard_btn.clicked.connect(self._discard_edits)
        self._save_btn = QPushButton("編集を保存")
        self._save_btn.setToolTip("編集したフレーズを「<タイトル> 編集」として新しく保存します（元のフレーズは残ります）")
        self._save_btn.clicked.connect(self._save_edits)
        play_row.addWidget(self._sel_label, 1)
        play_row.addWidget(self._vel)
        play_row.addWidget(self._undo_btn)
        play_row.addWidget(self._redo_btn)
        play_row.addWidget(self._discard_btn)
        play_row.addWidget(self._save_btn)
        self._gp_write_btn = QPushButton("GP に書き込む…")
        self._gp_write_btn.setToolTip("表示中のフレーズ（編集を含む）を Guitar Pro ファイルのピアノトラックに書き込みます")
        self._gp_write_btn.clicked.connect(self._write_gp)
        play_row.addWidget(self._gp_write_btn)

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

    def _write_gp(self):
        if not self._session:
            return
        src = self._current.source or {}
        sel = load_gp_selection() or {}
        path = src.get("gp_path") or sel.get("path") or ""
        if path and not Path(path).exists():
            path = ""
        dlg = GPExportDialog(self._session.doc, self._current.title, path,
                             int(src.get("gp_first_bar") or 1), self)
        if dlg.exec() and dlg.result:
            self.statusBar().showMessage(f"書き込みました: {dlg.result.path}", 8000)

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
        if select_new and new_names and not first_load and self._session and self._session.dirty:
            # don't throw away unsaved edits just because a new phrase arrived
            self.statusBar().showMessage("新しいフレーズが届きました（編集中のため切り替えていません）", 8000)
            if current_name in names:
                self._list.blockSignals(True)
                self._list.setCurrentRow(names.index(current_name))
                self._list.blockSignals(False)
        elif select_new and new_names and not first_load:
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
        phrase = self._phrases[row] if 0 <= row < len(self._phrases) else None
        if (self._current is not None and (phrase is None or phrase.name != self._current.name)
                and not self._confirm_leave()):
            names = [p.name for p in self._phrases]
            self._list.blockSignals(True)
            self._list.setCurrentRow(names.index(self._current.name) if self._current.name in names else -1)
            self._list.blockSignals(False)
            return
        self._show(phrase)

    def _confirm_leave(self) -> bool:
        """Ask what to do with unsaved edits. True = go ahead."""
        if not (self._session and self._session.dirty):
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "編集が保存されていません",
                          f"「{self._current.title}」の編集を保存しますか？", parent=self)
        save = box.addButton("保存", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("破棄", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            return self._save_edits(select=False)
        return box.clickedButton() is discard

    def _show(self, phrase: SavedPhrase | None):
        self._player.stop()
        self._current = phrase
        if phrase is None:
            self._title.setText("—")
            self._meta.setText("Claude Desktop でフレーズを頼むと、ここに表示されます")
            self._session = None
            self._roll.set_phrase(None)
            self._plan.setPlainText("")
            self._rendered = None
            self._drag.set_midi_file(None)
            self._chip.set_midi_file(None)
            self._chip.set_info("")
            self._update_play_button()
            return
        self._session = EditSession(phrase.doc)
        self._title.setText(phrase.title)
        self._chip.set_info(phrase.title)
        self._roll.set_session(self._session)
        self._refresh_details()
        self._render_current()
        self._update_play_button()

    def _refresh_details(self):
        """Meta line, theory findings, flags and edit buttons for the current (possibly edited) notes."""
        doc = self._session.doc
        m = doc.meta
        findings = check_phrase(doc)
        self._roll.set_flagged({i for f in findings if f.level != "info" for i in f.note_indexes})
        meta_text = (f"{m.bars}小節 · {m.time_sig_num}/{m.time_sig_den} · {m.bpm:g} BPM · {m.key} · "
                     f"{len(doc.notes)} ノート")
        src = self._current.source or {}
        if src.get("gp_first_bar"):
            song = f"「{src['song']}」の" if src.get("song") else ""
            meta_text += f"　→ {song}GP {src['gp_first_bar']}小節に対応：Logic の {src['gp_first_bar']} 小節目にドロップ"
        if self._session.dirty:
            meta_text += "　● 未保存の編集あり"
        self._meta.setText(meta_text)
        text = doc.plan
        if findings:
            text += "\n\n" + "\n".join(f"[{LEVEL_JP.get(f.level, f.level)}] {f.message}" for f in findings)
        self._plan.setPlainText(text)
        self._update_edit_buttons()

    # ── editing ───────────────────────────────────────────────────────

    def _update_edit_buttons(self):
        s = self._session
        self._undo_btn.setEnabled(bool(s and s.can_undo))
        self._redo_btn.setEnabled(bool(s and s.can_redo))
        self._discard_btn.setEnabled(bool(s and s.dirty))
        self._save_btn.setEnabled(bool(s and s.dirty))
        self._gp_write_btn.setEnabled(bool(s and s.doc.notes))
        self._selection_changed()

    def _selection_changed(self):
        s, sel = self._session, sorted(self._roll.selected)
        self._vel.setEnabled(bool(s and sel))
        if not s or not sel:
            self._sel_label.setText("ピアノロールで編集できます（ツールチップに操作一覧）" if s else "")
            return
        notes = [s.doc.notes[i] for i in sel if i < len(s.doc.notes)]
        if not notes:
            return
        self._vel.blockSignals(True)
        self._vel.setValue(round(sum(n.velocity for n in notes) / len(notes)))
        self._vel.blockSignals(False)
        if len(notes) == 1:
            n = notes[0]
            spb = s.doc.meta.steps_per_beat
            self._sel_label.setText(f"{midi_to_logic_name(n.pitch)}（{'右手' if n.hand == 'R' else '左手'}）"
                                    f" {n.bar}小節 {n.step // spb + 1}拍目+{n.step % spb} · 長さ {n.length}ステップ")
        else:
            self._sel_label.setText(f"{len(notes)} ノート選択中")

    def _edited(self):
        self._player.stop()
        self._refresh_details()
        self._render_current()
        self._update_play_button()

    def _apply_velocity(self):
        if self._session and self._session.set_velocity(self._roll.selected, self._vel.value()):
            self._roll.update()
            self._edited()

    def _history(self, undo: bool):
        if self._session and (self._session.undo() if undo else self._session.redo()):
            self._roll.selected = set()
            self._roll.update()
            self._edited()

    def _discard_edits(self):
        if self._current is not None:
            self._show(self._current)

    def _save_edits(self, select: bool = True) -> bool:
        if not (self._session and self._session.dirty and self._current):
            return True
        title = self._current.title if self._current.title.endswith(" 編集") else f"{self._current.title} 編集"
        source = dict(self._current.source or {})
        source["edited_from"] = self._current.name
        doc = self._session.doc
        try:
            saved = save_phrase(doc, ExportOptions().render(doc), title, self._lib, source=source)
        except Exception as e:
            QMessageBox.warning(self, "保存できませんでした", str(e))
            return False
        self._session.dirty = False
        self._known_names.add(saved.name)    # the folder watch must not treat it as "new from Claude"
        if select:
            self._current = None
            self.reload(select_new=False)
            names = [p.name for p in self._phrases]
            if saved.name in names:
                self._list.setCurrentRow(names.index(saved.name))
        self.statusBar().showMessage(f"保存しました: {title}", 5000)
        return True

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
            self._rendered = self._options.render(self._session.doc if self._session else self._current.doc)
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
        if not self._confirm_leave():
            event.ignore()
            return
        self._player.stop()
        self._chip.close()
        super().closeEvent(event)
