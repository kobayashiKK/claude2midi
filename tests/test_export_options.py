import io
import json
from pathlib import Path

import mido

from core.export_options import ExportOptions
from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi
from core.phrase_parser import parse_phrase

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())
DOC = parse_phrase(FIXTURE)[0]


def velocities(data: bytes) -> list[int]:
    mid = mido.MidiFile(file=io.BytesIO(data))
    return [m.velocity for t in mid.tracks for m in t if m.type == "note_on" and m.velocity > 0]


def test_defaults_match_mcp_render():
    assert ExportOptions().render(DOC) == generate_midi(DOC, humanize=HumanizeConfig())


def test_humanize_off_is_grid_exact():
    assert ExportOptions(humanize=False).render(DOC) == generate_midi(DOC)


def test_seed_and_split_change_output():
    base = ExportOptions().render(DOC)
    assert ExportOptions(seed=7).render(DOC) != base
    split = mido.MidiFile(file=io.BytesIO(ExportOptions(split_hands=True).render(DOC)))
    assert len(split.tracks) == 3


def test_velocity_offset_and_dynamics():
    flat = velocities(ExportOptions(humanize=False).render(DOC))
    up = velocities(ExportOptions(humanize=False, velocity_offset=10).render(DOC))
    assert [b - a for a, b in zip(flat, up)] == [10] * len(flat)
    narrow = velocities(ExportOptions(humanize=False, dynamics_percent=50).render(DOC))
    wide = velocities(ExportOptions(humanize=False, dynamics_percent=150).render(DOC))
    spread = lambda v: max(v) - min(v)
    assert spread(narrow) < spread(flat) < spread(wide)
    assert all(1 <= v <= 127 for v in wide + velocities(ExportOptions(velocity_offset=40).render(DOC)))


def test_dict_roundtrip_and_tolerance():
    opts = ExportOptions(seed=42, chord_roll=True, timing_ms=12.5, dynamics_percent=120)
    assert ExportOptions.from_dict(opts.to_dict()) == opts
    # QSettings may hand back strings; garbage falls back to defaults
    loaded = ExportOptions.from_dict({"seed": "5", "humanize": "false", "timing_ms": "x", "unknown": 1})
    assert loaded.seed == 5 and loaded.humanize is False and loaded.timing_ms == 8.0
