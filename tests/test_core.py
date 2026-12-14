import io
import json
from pathlib import Path

import mido
import pytest

from core.pitch import name_to_midi, midi_to_name, midi_to_logic_name
from core.phrase_model import PhraseMeta, TICKS_PER_BEAT
from core.phrase_parser import parse_phrase, PhraseParseError
from core.theory_check import parse_key, check_phrase
from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi, render_pedal, REPEDAL_TICKS

FIXTURE = Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json"


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text())


def base_doc(notes=None, pedal=None, **meta) -> dict:
    m = {"bpm": 120, "time_signature": "4/4", "key": "C major", "bars": 2, "steps_per_beat": 4}
    m.update(meta)
    return {"plan": "", "meta": m, "notes": notes or [], "pedal": pedal or []}


def read_mid(data: bytes) -> mido.MidiFile:
    return mido.MidiFile(file=io.BytesIO(data))


def abs_messages(track: mido.MidiTrack) -> list[tuple[int, mido.Message]]:
    t, out = 0, []
    for msg in track:
        t += msg.time
        out.append((t, msg))
    return out


# ── pitch ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,midi", [
    ("C4", 60), ("A0", 21), ("C8", 108), ("Bb2", 46), ("B♭2", 46), ("F#3", 54), ("Cb4", 59), ("C-1", 0),
])
def test_name_to_midi(name, midi):
    assert name_to_midi(name) == midi


def test_name_to_midi_rejects_garbage():
    for bad in ("H4", "C", "C99", "", "4C"):
        with pytest.raises(ValueError):
            name_to_midi(bad)


def test_midi_names():
    assert midi_to_name(60) == "C4"
    assert midi_to_logic_name(60) == "C3"


# ── parser ─────────────────────────────────────────────────────────────

def test_parse_fixture_clean():
    doc, issues = parse_phrase(load_fixture())
    assert issues == []
    assert len(doc.notes) == 72
    assert doc.meta.steps_per_bar == 16
    assert doc.meta.ticks_per_step == 120


def test_parse_accepts_json_string():
    doc, _ = parse_phrase(json.dumps(load_fixture()))
    assert len(doc.notes) == 72


def test_parse_drops_and_fixes_bad_notes():
    data = base_doc(notes=[
        {"hand": "R", "pitch": "C4", "bar": 1, "step": 0, "len": 4, "vel": 80},     # ok
        {"hand": "R", "pitch": "X9", "bar": 1, "step": 0, "len": 4, "vel": 80},     # bad pitch
        {"hand": "R", "pitch": "D4", "bar": 3, "step": 0, "len": 4, "vel": 80},     # bar out of range
        {"hand": "R", "pitch": "E4", "bar": 1, "step": 16, "len": 4, "vel": 80},    # step out of bar
        {"hand": "R", "pitch": "F4", "bar": 2, "step": 12, "len": 8, "vel": 80},    # runs past end → shortened
        {"hand": "L", "pitch": "G2", "bar": 1, "step": 0, "len": 4, "vel": 200},    # velocity clamped
    ])
    doc, issues = parse_phrase(data)
    assert [n.pitch for n in doc.notes] == [43, 60, 65]
    assert sum(i.level == "error" for i in issues) == 3
    assert next(n for n in doc.notes if n.pitch == 65).length == 4
    assert next(n for n in doc.notes if n.pitch == 43).velocity == 127


def test_parse_expected_meta_wins():
    data = base_doc(bpm=90, bars=2)
    doc, issues = parse_phrase(data, expected=PhraseMeta(bpm=140, bars=2))
    assert doc.meta.bpm == 140
    assert any("BPM" in i.message for i in issues)


def test_parse_structural_errors():
    with pytest.raises(PhraseParseError):
        parse_phrase("not json")
    with pytest.raises(PhraseParseError):
        parse_phrase(base_doc(time_signature="4/3"))
    with pytest.raises(PhraseParseError):
        parse_phrase(base_doc(steps_per_beat=5))


def test_triplet_and_compound_grids():
    doc, _ = parse_phrase(base_doc(time_signature="6/8", steps_per_beat=4))
    assert doc.meta.steps_per_bar == 12
    doc, _ = parse_phrase(base_doc(steps_per_beat=6))
    assert doc.meta.steps_per_bar == 24 and doc.meta.ticks_per_step == 80


# ── theory ─────────────────────────────────────────────────────────────

def test_parse_key_variants():
    assert parse_key("D minor")[0] == 2
    assert parse_key("Dm")[1] == "minor"
    assert parse_key("B♭ dorian")[0] == 10
    assert parse_key("E phrygian dominant")[1] == "phrygian dominant"
    assert parse_key("whatever") is None


def test_check_flags_span_range_and_scale():
    data = base_doc(key="C major", notes=[
        {"hand": "L", "pitch": "C2", "bar": 1, "step": 0, "len": 4, "vel": 80},
        {"hand": "L", "pitch": "G3", "bar": 1, "step": 0, "len": 4, "vel": 80},   # 19 semitones
        {"hand": "R", "pitch": "C#5", "bar": 1, "step": 4, "len": 4, "vel": 80},  # out of key
        {"hand": "R", "pitch": "G#0", "bar": 2, "step": 0, "len": 4, "vel": 80},  # below A0
    ])
    doc, _ = parse_phrase(data)
    findings = check_phrase(doc)
    levels = {f.level for f in findings}
    assert levels == {"error", "warning", "info"}


def test_minor_allows_raised_6_and_7():
    data = base_doc(key="A minor", notes=[
        {"hand": "R", "pitch": "G#4", "bar": 1, "step": 0, "len": 4, "vel": 80},
        {"hand": "R", "pitch": "F#4", "bar": 1, "step": 4, "len": 4, "vel": 80},
    ])
    doc, _ = parse_phrase(data)
    assert not [f for f in check_phrase(doc) if f.level == "info"]


# ── MIDI generation ────────────────────────────────────────────────────

def test_generate_fixture_structure():
    doc, _ = parse_phrase(load_fixture())
    mid = read_mid(generate_midi(doc))
    assert mid.ticks_per_beat == TICKS_PER_BEAT
    assert len(mid.tracks) == 2
    conductor = mid.tracks[0]
    tempo = next(m for m in conductor if m.type == "set_tempo")
    assert round(mido.tempo2bpm(tempo.tempo)) == 140
    assert any(m.type == "key_signature" and m.key == "Dm" for m in conductor)

    msgs = abs_messages(mid.tracks[1])
    ons = [(t, m) for t, m in msgs if m.type == "note_on" and m.velocity > 0]
    assert len(ons) == 72
    # Bar 2 left-hand octave starts exactly at tick 1920
    assert any(t == 1920 and m.note == name_to_midi("Bb1") for t, m in ons)
    # Track ends at the phrase end (4 bars × 1920)
    assert msgs[-1][0] == 4 * 1920


def test_split_hands_tracks_and_channels():
    doc, _ = parse_phrase(load_fixture())
    mid = read_mid(generate_midi(doc, split_hands=True))
    assert [t.name for t in mid.tracks[1:]] == ["Piano RH", "Piano LH"]
    rh_ch = {m.channel for m in mid.tracks[1] if m.type == "note_on"}
    lh_ch = {m.channel for m in mid.tracks[2] if m.type == "note_on"}
    assert rh_ch == {0} and lh_ch == {1}
    # pedal duplicated on both tracks
    for tr in mid.tracks[1:]:
        assert any(m.type == "control_change" and m.control == 64 for m in tr)


def test_legato_repedal_and_final_release():
    doc, _ = parse_phrase(load_fixture())
    ev = render_pedal(doc)
    # bar 2: up at 1920 then down 60 ticks later
    assert (1920, 0) in ev and (1920 + REPEDAL_TICKS, 127) in ev
    # pedal released at the end
    assert ev[-1] == (4 * 1920, 0)


def test_overlapping_same_pitch_is_truncated():
    data = base_doc(notes=[
        {"hand": "R", "pitch": "C4", "bar": 1, "step": 0, "len": 8, "vel": 80},
        {"hand": "L", "pitch": "C4", "bar": 1, "step": 4, "len": 4, "vel": 70},   # same pitch, overlaps
        {"hand": "R", "pitch": "E4", "bar": 1, "step": 0, "len": 4, "vel": 50},
        {"hand": "R", "pitch": "E4", "bar": 1, "step": 0, "len": 4, "vel": 90},   # exact duplicate
    ])
    doc, _ = parse_phrase(data)
    msgs = abs_messages(read_mid(generate_midi(doc)).tracks[1])
    c4 = [(t, m.type) for t, m in msgs if getattr(m, "note", None) == 60]
    assert c4 == [(0, "note_on"), (480, "note_off"), (480, "note_on"), (960, "note_off")]
    e4_ons = [m for _, m in msgs if m.type == "note_on" and m.note == 64]
    assert len(e4_ons) == 1 and e4_ons[0].velocity == 90


def test_humanize_is_deterministic_and_bounded():
    doc, _ = parse_phrase(load_fixture())
    cfg = HumanizeConfig(seed=42)
    a, b = generate_midi(doc, humanize=cfg), generate_midi(doc, humanize=cfg)
    assert a == b
    assert a != generate_midi(doc, humanize=HumanizeConfig(seed=43))
    plain = generate_midi(doc)
    assert a != plain

    ons = [(t, m) for t, m in abs_messages(read_mid(a).tracks[1]) if m.type == "note_on"]
    # 8 ms @140 BPM ≈ 9 ticks; notes never start before 0 and stay near the grid
    for t, m in ons:
        assert t >= 0
        assert min(t % 120, 120 - t % 120) <= 10
        assert 1 <= m.velocity <= 127


def test_chord_roll_orders_low_to_high():
    data = base_doc(notes=[
        {"hand": "R", "pitch": p, "bar": 1, "step": 0, "len": 8, "vel": 80} for p in ("G4", "C4", "E4")
    ])
    doc, _ = parse_phrase(data)
    cfg = HumanizeConfig(timing=False, velocity=False, downbeat_accent=False, chord_roll=True, chord_roll_ms=20)
    ons = [(t, m.note) for t, m in abs_messages(read_mid(generate_midi(doc, humanize=cfg)).tracks[1])
           if m.type == "note_on"]
    assert [n for _, n in sorted(ons)] == [60, 64, 67]
    assert ons[0][0] < ons[1][0] < ons[2][0]
