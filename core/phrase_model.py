"""
Core data model shared by every module ("the currency" of the app).

Claude writes phrases on an integer grid — bar number + step — because
language models place notes far more reliably on a symbolic grid than with
raw tick / second values.  ``midi_generator`` converts the grid to ticks.

Grid
────
``meta.steps_per_beat`` is the number of grid steps per quarter note:
  4 → 16th notes (default)   6 → 16th triplets   8 → 32nd notes
A bar has ``time_sig_num * steps_per_beat * 4 / time_sig_den`` steps.
"""
from dataclasses import dataclass, field, asdict

TICKS_PER_BEAT = 480   # output MIDI resolution (per quarter note)

HANDS = ("R", "L")


@dataclass
class PhraseMeta:
    bpm: float = 120.0
    time_sig_num: int = 4
    time_sig_den: int = 4
    key: str = "C major"          # "<tonic> <mode>" e.g. "D minor", "F# phrygian dominant"
    bars: int = 8
    steps_per_beat: int = 4       # grid resolution per quarter note

    @property
    def steps_per_bar(self) -> int:
        return self.time_sig_num * self.steps_per_beat * 4 // self.time_sig_den

    @property
    def ticks_per_step(self) -> int:
        return TICKS_PER_BEAT // self.steps_per_beat

    @property
    def ticks_per_bar(self) -> int:
        return self.steps_per_bar * self.ticks_per_step

    @property
    def total_ticks(self) -> int:
        return self.bars * self.ticks_per_bar

    def grid_to_tick(self, bar: int, step: int) -> int:
        """bar is 1-based, step is 0-based."""
        return (bar - 1) * self.ticks_per_bar + step * self.ticks_per_step


@dataclass
class PhraseNote:
    hand: str          # "R" | "L"
    pitch: int         # MIDI note number (C4 = 60)
    bar: int           # 1-based
    step: int          # 0-based within the bar
    length: int        # in grid steps (may cross bar lines)
    velocity: int      # 1..127


@dataclass
class PedalEvent:
    bar: int
    step: int
    down: bool         # True = sustain pedal down (CC64 127), False = up


@dataclass
class PhraseDocument:
    plan: str = ""
    meta: PhraseMeta = field(default_factory=PhraseMeta)
    notes: list[PhraseNote] = field(default_factory=list)
    pedal: list[PedalEvent] = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialise to the same JSON shape Claude produces (pitch as name)."""
        from .pitch import midi_to_name

        meta = self.meta
        return {
            "plan": self.plan,
            "meta": {
                "bpm": meta.bpm,
                "time_signature": f"{meta.time_sig_num}/{meta.time_sig_den}",
                "key": meta.key,
                "bars": meta.bars,
                "steps_per_beat": meta.steps_per_beat,
            },
            "notes": [
                {
                    "hand": n.hand,
                    "pitch": midi_to_name(n.pitch),
                    "bar": n.bar,
                    "step": n.step,
                    "len": n.length,
                    "vel": n.velocity,
                }
                for n in self.notes
            ],
            "pedal": [asdict(p) for p in self.pedal],
        }

    def notes_in_bars(self, first: int, last: int) -> list[PhraseNote]:
        return [n for n in self.notes if first <= n.bar <= last]
