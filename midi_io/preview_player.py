"""
Preview playback with macOS's built-in General MIDI sound bank (AVMIDIPlayer).

For checking a phrase quickly inside the app — the real sound is Logic's
piano.  Silently unavailable when pyobjc/AVFoundation is missing (Linux, tests).
"""


class PreviewPlayer:
    def __init__(self):
        self._player = None
        try:
            import AVFoundation  # noqa: F401
            from Foundation import NSData  # noqa: F401
            self.available = True
        except Exception:
            self.available = False

    def play(self, midi_bytes: bytes) -> str | None:
        """Start playback. Returns an error message, or None on success."""
        if not self.available:
            return "試聴は macOS でのみ利用できます"
        self.stop()
        try:
            import AVFoundation
            from Foundation import NSData

            data = NSData.dataWithBytes_length_(midi_bytes, len(midi_bytes))
            # soundBankURL=None → macOS default GM bank
            player, error = AVFoundation.AVMIDIPlayer.alloc().initWithData_soundBankURL_error_(data, None, None)
            if player is None:
                return f"試聴を開始できません: {error}"
            player.prepareToPlay()
            player.play_(None)
            self._player = player   # keep a reference or playback stops
            return None
        except Exception as e:  # pyobjc bridging errors should never crash the UI
            return f"試聴を開始できません: {e}"

    def stop(self):
        if self._player is not None:
            try:
                self._player.stop()
            except Exception:
                pass
            self._player = None

    @property
    def is_playing(self) -> bool:
        try:
            return bool(self._player is not None and self._player.isPlaying())
        except Exception:
            return False
