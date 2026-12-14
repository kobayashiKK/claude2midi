"""
User-adjustable export settings applied when (re)rendering a phrase to MIDI
in the GUI.  The defaults reproduce exactly what the MCP server saved, so a
phrase dragged with untouched settings is identical to the library .mid.
"""
from dataclasses import dataclass, asdict, fields

from .humanize import HumanizeConfig
from .midi_generator import generate_midi
from .phrase_model import PhraseDocument


@dataclass
class ExportOptions:
    humanize: bool = True          # ヒューマナイズ全体の ON/OFF
    timing_ms: float = 8.0         # タイミング揺れ（±ms）
    velocity_range: int = 6        # ベロシティ揺れ（±）
    downbeat_accent: bool = True   # 小節頭・拍頭アクセント
    accent_amount: int = 6
    chord_roll: bool = False       # 和音を低音→高音へばらす
    chord_roll_ms: float = 12.0
    seed: int = 0                  # 乱数シード（振り直しで変える）
    split_hands: bool = False      # 右手/左手を別トラック
    velocity_offset: int = 0       # ベロシティ全体の上下（-40〜+40）
    dynamics_percent: int = 100    # 強弱の幅（50〜150%）

    def humanize_config(self) -> HumanizeConfig | None:
        if not self.humanize:
            return None
        return HumanizeConfig(
            timing=self.timing_ms > 0,
            velocity=self.velocity_range > 0,
            downbeat_accent=self.downbeat_accent,
            chord_roll=self.chord_roll,
            timing_ms=self.timing_ms,
            velocity_range=self.velocity_range,
            accent_amount=self.accent_amount,
            chord_roll_ms=self.chord_roll_ms,
            seed=self.seed,
        )

    def render(self, doc: PhraseDocument) -> bytes:
        return generate_midi(doc, humanize=self.humanize_config(), split_hands=self.split_hands,
                             velocity_offset=self.velocity_offset,
                             dynamics_scale=self.dynamics_percent / 100.0)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "ExportOptions":
        """Tolerant loader for saved settings: unknown keys ignored, bad values → default."""
        opts = cls()
        for f in fields(cls):
            if not data or f.name not in data:
                continue
            raw = data[f.name]
            try:
                if f.type in (bool, "bool"):
                    value = raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "yes")
                elif f.type in (int, "int"):
                    value = int(raw)
                elif f.type in (float, "float"):
                    value = float(raw)
                else:
                    continue
            except (TypeError, ValueError):
                continue
            setattr(opts, f.name, value)
        return opts
