"""
Humanisation applied to rendered (tick-level) notes.

Same style as GP2Logic: a dataclass of per-feature bool flags so the user
can disable whatever fights their instrument, and a seeded RNG so the same
seed always produces the same performance (re-dragging gives identical MIDI).
"""
import random
from dataclasses import dataclass, replace

from .phrase_model import PhraseMeta, TICKS_PER_BEAT


@dataclass
class RenderedNote:
    hand: str
    pitch: int
    start: int        # absolute tick
    end: int          # absolute tick (exclusive)
    velocity: int
    # grid position the note came from (kept for accent / chord grouping)
    bar: int = 1
    step: int = 0


@dataclass
class HumanizeConfig:
    """各機能を個別に ON/OFF できるヒューマナイズ設定。"""
    timing: bool = True            # 発音タイミングの揺らぎ
    velocity: bool = True          # ベロシティの揺らぎ
    downbeat_accent: bool = True   # 小節頭・拍頭をわずかに強く
    chord_roll: bool = False       # 和音を低音→高音へわずかにばらす
    timing_ms: float = 8.0         # 最大ずれ（±ms）
    velocity_range: int = 6        # 最大揺れ（±）
    accent_amount: int = 6         # 小節頭への加算（拍頭はその半分）
    chord_roll_ms: float = 12.0    # 和音1音あたりの遅れ
    seed: int = 0


MIN_NOTE_TICKS = 10


def ms_to_ticks(ms: float, bpm: float) -> int:
    return round(ms / 1000.0 * bpm / 60.0 * TICKS_PER_BEAT)


def apply_humanize(notes: list[RenderedNote], meta: PhraseMeta,
                   cfg: HumanizeConfig) -> list[RenderedNote]:
    """Return a new humanised list; input is left untouched."""
    rng = random.Random(cfg.seed)
    out = [replace(n) for n in notes]
    steps_per_quarter = meta.steps_per_beat
    beat_steps = steps_per_quarter * 4 // meta.time_sig_den  # steps per notated beat

    # Chord roll: offset within (hand, original onset) groups, low → high.
    roll_offsets: dict[int, int] = {}
    if cfg.chord_roll:
        groups: dict[tuple[str, int], list[int]] = {}
        for i, n in enumerate(out):
            groups.setdefault((n.hand, n.start), []).append(i)
        per_note = ms_to_ticks(cfg.chord_roll_ms, meta.bpm)
        for idxs in groups.values():
            if len(idxs) < 2:
                continue
            for k, i in enumerate(sorted(idxs, key=lambda j: out[j].pitch)):
                roll_offsets[i] = k * per_note

    max_jitter = ms_to_ticks(cfg.timing_ms, meta.bpm)
    for i, n in enumerate(out):
        shift = roll_offsets.get(i, 0)
        if cfg.timing and max_jitter > 0:
            shift += rng.randint(-max_jitter, max_jitter)
        orig_end = n.end
        n.start = max(0, n.start + shift)
        # The release moves only half as far, so legato lines stay connected.
        n.end = max(n.start + MIN_NOTE_TICKS, orig_end + shift // 2)

        vel = n.velocity
        if cfg.downbeat_accent:
            if n.step == 0:
                vel += cfg.accent_amount
            elif beat_steps and n.step % beat_steps == 0:
                vel += cfg.accent_amount // 2
        if cfg.velocity and cfg.velocity_range > 0:
            vel += rng.randint(-cfg.velocity_range, cfg.velocity_range)
        n.velocity = max(1, min(127, vel))
    return out
