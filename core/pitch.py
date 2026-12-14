"""
Pitch-name helpers.

Claude writes pitches in scientific pitch notation (C4 = MIDI 60).
Logic Pro displays middle C as C3 by default, so the UI offers
``midi_to_logic_name`` for display.
"""
import re

_NOTE_BASE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_SHARP_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_FLAT_NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]

_PITCH_RE = re.compile(r"^\s*([A-Ga-g])([#♯b♭x]*|bb)?\s*(-?\d+)\s*$")

MIDI_MIN = 0
MIDI_MAX = 127
PIANO_LOWEST = 21    # A0
PIANO_HIGHEST = 108  # C8


def normalize_accidentals(text: str) -> str:
    return text.replace("♯", "#").replace("♭", "b")


def pitch_class(name: str) -> int:
    """'F#' / 'Bb' / 'B♭' → 0..11. Raises ValueError."""
    name = normalize_accidentals(name.strip())
    if not name or name[0].upper() not in _NOTE_BASE:
        raise ValueError(f"不正な音名: {name!r}")
    pc = _NOTE_BASE[name[0].upper()]
    for ch in name[1:]:
        if ch == "#":
            pc += 1
        elif ch == "b":
            pc -= 1
        elif ch == "x":
            pc += 2
        else:
            raise ValueError(f"不正な音名: {name!r}")
    return pc % 12


def name_to_midi(name: str | int) -> int:
    """'C4' → 60, 'Bb2' → 46, 'F#3' → 54. Integers pass through.

    Raises ValueError on unparseable or out-of-MIDI-range input.
    """
    if isinstance(name, bool):
        raise ValueError(f"不正なピッチ: {name!r}")
    if isinstance(name, int):
        value = name
    else:
        m = _PITCH_RE.match(normalize_accidentals(str(name)))
        if not m:
            raise ValueError(f"不正なピッチ: {name!r}")
        letter, acc, octave = m.group(1), m.group(2) or "", int(m.group(3))
        semis = _NOTE_BASE[letter.upper()]
        for ch in acc:
            semis += {"#": 1, "b": -1, "x": 2}[ch]
        value = (octave + 1) * 12 + semis
    if not MIDI_MIN <= value <= MIDI_MAX:
        raise ValueError(f"MIDI範囲外のピッチ: {name!r} ({value})")
    return value


def pc_name(pc: int, flats: bool = False) -> str:
    """Pitch-class name: 10 → 'A#' (or 'Bb' with flats=True)."""
    return (_FLAT_NAMES if flats else _SHARP_NAMES)[pc % 12]


def midi_to_name(midi: int, flats: bool = False) -> str:
    """60 → 'C4' (scientific pitch notation; sharps unless flats=True)."""
    return f"{pc_name(midi, flats)}{midi // 12 - 1}"


def midi_to_logic_name(midi: int) -> str:
    """60 → 'C3' (Logic Pro's default octave numbering)."""
    return f"{_SHARP_NAMES[midi % 12]}{midi // 12 - 2}"
