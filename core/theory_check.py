"""
Musical sanity checks on a PhraseDocument.

These never modify the phrase — they return findings the UI highlights in
the piano roll.  Out-of-key notes are often intentional (chromatic passing
tones, borrowed chords), so they are "info", not errors.
"""
from dataclasses import dataclass

from .phrase_model import PhraseDocument
from .pitch import pitch_class, PIANO_LOWEST, PIANO_HIGHEST, midi_to_name

# Intervals from the tonic for each supported mode.
MODES: dict[str, tuple[int, ...]] = {
    "major":              (0, 2, 4, 5, 7, 9, 11),
    "ionian":             (0, 2, 4, 5, 7, 9, 11),
    "minor":              (0, 2, 3, 5, 7, 8, 10),
    "aeolian":            (0, 2, 3, 5, 7, 8, 10),
    "harmonic minor":     (0, 2, 3, 5, 7, 8, 11),
    "melodic minor":      (0, 2, 3, 5, 7, 9, 11),
    "dorian":             (0, 2, 3, 5, 7, 9, 10),
    "phrygian":           (0, 1, 3, 5, 7, 8, 10),
    "phrygian dominant":  (0, 1, 4, 5, 7, 8, 10),
    "lydian":             (0, 2, 4, 6, 7, 9, 11),
    "mixolydian":         (0, 2, 4, 5, 7, 9, 10),
    "locrian":            (0, 1, 3, 5, 6, 8, 10),
}
_MODE_ALIASES = {"m": "minor", "min": "minor", "maj": "major", "": "major"}

# Raised 6th / 7th are idiomatic in minor keys — don't flag them.
_MINOR_EXTRAS = (9, 11)

DEFAULT_MAX_HAND_SPAN = 16    # semitones (major 10th)
DEFAULT_MAX_VOICES_PER_HAND = 5


@dataclass
class Finding:
    level: str              # "error" | "warning" | "info"
    message: str
    note_indexes: list[int]


def parse_key(key: str) -> tuple[int, str, frozenset[int]] | None:
    """'D minor' → (2, 'minor', {pitch classes}).  None if unrecognised.

    Accepts 'Dm', 'F# major', 'B♭ dorian', 'E phrygian dominant'.
    """
    text = key.strip().replace("♯", "#").replace("♭", "b")
    if not text:
        return None
    # Split tonic (letter + accidentals) from the mode text.
    i = 1
    while i < len(text) and text[i] in "#b":
        i += 1
    tonic_s, mode_s = text[:i], text[i:].strip().lower()
    mode = _MODE_ALIASES.get(mode_s, mode_s)
    if mode not in MODES:
        return None
    try:
        tonic = pitch_class(tonic_s)
    except ValueError:
        return None
    pcs = {(tonic + iv) % 12 for iv in MODES[mode]}
    if mode in ("minor", "aeolian"):
        pcs |= {(tonic + iv) % 12 for iv in _MINOR_EXTRAS}
    return tonic, mode, frozenset(pcs)


def check_phrase(doc: PhraseDocument,
                 max_hand_span: int = DEFAULT_MAX_HAND_SPAN,
                 max_voices: int = DEFAULT_MAX_VOICES_PER_HAND) -> list[Finding]:
    findings: list[Finding] = []
    notes = doc.notes

    # 1. Piano range
    out_of_range = [i for i, n in enumerate(notes)
                    if not PIANO_LOWEST <= n.pitch <= PIANO_HIGHEST]
    if out_of_range:
        findings.append(Finding("error", "ピアノの音域 (A0〜C8) 外の音があります", out_of_range))

    # 2. Key
    key_info = parse_key(doc.meta.key)
    if key_info is None:
        findings.append(Finding("info", f"キー {doc.meta.key!r} を解釈できないためスケール判定をスキップしました", []))
    else:
        _, _, pcs = key_info
        outside = [i for i, n in enumerate(notes) if n.pitch % 12 not in pcs]
        if outside:
            findings.append(Finding("info", f"{doc.meta.key} のスケール外の音が {len(outside)} 個あります（経過音・借用和音なら問題なし）", outside))

    # 3. Chords per hand: span and voice count at identical onsets
    groups: dict[tuple[str, int, int], list[int]] = {}
    for i, n in enumerate(notes):
        groups.setdefault((n.hand, n.bar, n.step), []).append(i)
    for (hand, bar, step), idxs in groups.items():
        pitches = [notes[i].pitch for i in idxs]
        hand_jp = "右手" if hand == "R" else "左手"
        span = max(pitches) - min(pitches)
        if span > max_hand_span:
            findings.append(Finding(
                "warning",
                f"{bar}小節目 step{step}: {hand_jp}の和音が {span} 半音開いていて片手では届きません "
                f"({midi_to_name(min(pitches))}–{midi_to_name(max(pitches))})",
                idxs))
        if len(set(pitches)) > max_voices:
            findings.append(Finding(
                "warning", f"{bar}小節目 step{step}: {hand_jp}で {len(set(pitches))} 音同時は多すぎます", idxs))

    # 4. Duplicate identical notes (same pitch, same onset)
    seen: dict[tuple[int, int, int], int] = {}
    dups: list[int] = []
    for i, n in enumerate(notes):
        k = (n.pitch, n.bar, n.step)
        if k in seen:
            dups.append(i)
        else:
            seen[k] = i
    if dups:
        findings.append(Finding("warning", "同じ位置に同じ音が重複しています（MIDI化時に1つにまとめます）", dups))

    return findings
