"""
Always-on-top floating drag chip that stays visible above fullscreen apps
(e.g. Logic Pro in fullscreen), so generated MIDI can be dragged into Logic
without leaving its fullscreen Space.

Adapted from gp2logic: the chip drags an existing .mid file from the phrase
library instead of temporary bytes.

macOS specifics
───────────────
A Qt tool window with WindowStaysOnTopHint floats above normal windows, but
macOS still (a) hides tool windows when the app deactivates and (b) confines
every window to its own Space — a fullscreen app lives in a separate Space,
so the chip would vanish exactly when it is needed.

We therefore promote the underlying NSWindow via pyobjc:
  - collectionBehavior |= canJoinAllSpaces | fullScreenAuxiliary
    (the window follows the user into fullscreen Spaces — the same
     mechanism Spotlight-style overlay panels use)
  - hidesOnDeactivate = False  (stay visible while Logic is frontmost)
  - level = NSStatusWindowLevel (float above fullscreen content)
"""
from PyQt6.QtWidgets import QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout
from PyQt6.QtCore import Qt, QMimeData, QUrl, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import QDrag, QGuiApplication

# AppKit constants (raw values to avoid importing AppKit wholesale)
_NS_JOIN_ALL_SPACES      = 1 << 0   # NSWindowCollectionBehaviorCanJoinAllSpaces
_NS_FULLSCREEN_AUXILIARY = 1 << 8   # NSWindowCollectionBehaviorFullScreenAuxiliary
_NS_NONACTIVATING_PANEL  = 1 << 7   # NSWindowStyleMaskNonactivatingPanel
_NS_POPUP_MENU_LEVEL     = 101      # NSPopUpMenuWindowLevel
# NSStatusWindowLevel (25) is NOT enough: status-level windows are hidden
# together with the auto-hidden menu bar while another app is fullscreen.
# Pop-up-menu level stays visible above fullscreen content.


def _promote_to_overlay(widget):
    """Make the widget's NSWindow visible above fullscreen Spaces.

    Returns the NSWindow on success, None otherwise.  Idempotent — call it
    as often as needed: Qt occasionally rewrites window level / behavior
    (e.g. on app activation changes), so the chip re-asserts periodically.

    Silently no-ops when pyobjc is missing or the platform has no NSWindow
    (e.g. offscreen platform in tests).
    """
    # winId() is only an NSView pointer on the real cocoa platform —
    # passing an offscreen handle to pyobjc would segfault, so guard first.
    if QGuiApplication.platformName() != "cocoa":
        return None
    try:
        from ctypes import c_void_p
        from objc import objc_object

        ns_view = objc_object(c_void_p=int(widget.winId()))
        ns_window = ns_view.window()
        if ns_window is None:
            return None
        # Set absolute flags — do NOT merge with the existing behavior:
        # Qt pre-sets fullScreenPrimary, which is mutually exclusive with
        # fullScreenAuxiliary and trips NSWindow's validation assertion.
        ns_window.setCollectionBehavior_(
            _NS_JOIN_ALL_SPACES | _NS_FULLSCREEN_AUXILIARY
        )
        # Non-activating panel: interacting with the chip must not pull our
        # app (and its Space) to the front while Logic is fullscreen.
        ns_window.setStyleMask_(ns_window.styleMask() | _NS_NONACTIVATING_PANEL)
        ns_window.setHidesOnDeactivate_(False)
        ns_window.setLevel_(_NS_POPUP_MENU_LEVEL)
        return ns_window
    except Exception:
        return None


class FloatingDragChip(QWidget):
    """Small frameless palette: drag its body to drop the MIDI into Logic.

    - Body drag       → starts the MIDI file drag (same as DragExportWidget)
    - Title strip     → drag to reposition the chip
    - ✕               → hides the chip
    """

    TITLE_H = 24   # px: top strip used as the window-move handle

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool
                         | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        # Never steal focus from Logic, never keep the app alive on quit
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
        self.setObjectName("FloatingDragChip")

        self._midi_path: str | None = None
        self._move_offset: QPoint | None = None
        self._overlay_applied = False
        self._positioned = False

        # Qt rewrites the NSWindow level / collection behavior on app
        # activation changes, which silently knocks the chip out of
        # fullscreen Spaces.  Re-assert the overlay attributes while visible.
        self._assert_timer = QTimer(self)
        self._assert_timer.setInterval(1000)
        self._assert_timer.timeout.connect(self._reassert_overlay)

        self.setFixedSize(264, 100)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 4, 10, 10)
        root.setSpacing(2)

        title_row = QHBoxLayout()
        self._title = QLabel("claude2midi")
        tf = self._title.font()
        tf.setPointSize(10)
        self._title.setFont(tf)
        self._title.setStyleSheet("color: #8899aa; background: transparent;")
        title_row.addWidget(self._title)
        title_row.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(20, 20)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #8899aa; }"
            "QPushButton:hover { color: #ffffff; }"
        )
        close_btn.clicked.connect(self.hide)
        title_row.addWidget(close_btn)
        root.addLayout(title_row)

        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        lf = self._label.font()
        lf.setPointSize(12)
        lf.setBold(True)
        self._label.setFont(lf)
        self._label.setStyleSheet("background: transparent; color: #ffffff;")
        root.addWidget(self._label, 1)

        self.set_midi_file(None)

    # ── state ─────────────────────────────────────────────────────────

    def set_midi_file(self, path: str | None):
        self._midi_path = path
        if path:
            self._label.setText("🎵 Logicへドラッグ ▶")
            self.setStyleSheet(
                "#FloatingDragChip { background: #1e4a7b;"
                " border: 2px dashed #4fc3f7; border-radius: 10px; }"
            )
        else:
            self._label.setText("フレーズ未選択")
            self.setStyleSheet(
                "#FloatingDragChip { background: #2a2a2a;"
                " border: 2px dashed #555555; border-radius: 10px; }"
            )

    def set_info(self, text: str):
        """Show the phrase title in the title strip."""
        self._title.setText(f"claude2midi — {text}" if text else "claude2midi")

    @property
    def overlay_applied(self) -> bool:
        return self._overlay_applied

    # ── window behaviour ──────────────────────────────────────────────

    def showEvent(self, event):
        super().showEvent(event)
        self._overlay_applied = _promote_to_overlay(self) is not None
        self._assert_timer.start()
        if not self._positioned:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                self.move(geo.right() - self.width() - 24, geo.top() + 48)
            self._positioned = True

    def hideEvent(self, event):
        self._assert_timer.stop()
        super().hideEvent(event)

    def _reassert_overlay(self):
        """Periodically restore overlay attributes that Qt may have reset,
        and pull the chip back to the front of the current (fullscreen)
        Space while our app is in the background."""
        if not self.isVisible():
            return
        ns_window = _promote_to_overlay(self)
        self._overlay_applied = ns_window is not None
        if ns_window is None:
            return
        app_state = QGuiApplication.applicationState()
        if app_state != Qt.ApplicationState.ApplicationActive:
            # User is working in Logic — make sure the chip is ordered in
            # on the active (fullscreen) Space without stealing focus.
            try:
                ns_window.orderFrontRegardless()
            except Exception:
                pass

    # ── mouse handling ────────────────────────────────────────────────

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if event.position().y() < self.TITLE_H:
            # Title strip → window move
            self._move_offset = (event.globalPosition().toPoint()
                                 - self.frameGeometry().topLeft())
        else:
            self._move_offset = None

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if self._move_offset is not None:
            self.move(event.globalPosition().toPoint() - self._move_offset)
            return
        if self._midi_path is None:
            return

        drag = QDrag(self)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(self._midi_path)])
        drag.setMimeData(mime)

        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        drag.exec(Qt.DropAction.CopyAction)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseReleaseEvent(self, event):
        self._move_offset = None
