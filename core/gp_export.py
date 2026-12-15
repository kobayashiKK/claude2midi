"""
Write a phrase into a track of a Guitar Pro 7/8 file (.gp = ZIP + Content/score.gpif).

The original file is never modified: the result is a new .gp next to it
(``<name>_claude2midi.gp`` by default) with only ``Content/score.gpif`` changed.

Placement
─────────
Phrase bar 1 goes to GP bar ``first_bar`` (normally the bar the phrase was
written for, ``source.gp_first_bar``).  The target bars of that track are
replaced; every other track and bar is left as it was.  On a grand-staff
track (piano) the right hand goes to the upper staff and the left hand to the
lower one; on a one-staff track both hands share it.

Rhythm
──────
Each staff/bar is turned into up to four GP voices.  Notes that start and end
together become one chord (beat); chords that overlap go to separate voices.
If a bar would need more than four voices it falls back to one voice in which
sustained notes are split at every onset and tied (sounds the same, reads
busier).  Lengths are spelled with plain, dotted and triplet values aligned to
the beat, and joined with ties; notes crossing a bar line are tied over it.

Strings
───────
Guitar Pro gives even piano notes a string and fret on a nominal tuning per
staff (upper staff E2 A2 D3 G3 B3 E4, lower staff B0 E1 A1 D2 G2; frets may go
past the fret count).  Every note of a beat needs its own string, so a chord
holds at most 6 (upper) / 5 (lower) notes; larger or unplaceable chords are
split over voices.  A tied note keeps its string, as GP ties per string.

GP stores new Bar / Voice / Beat / Note / Rhythm elements under fresh ids, so
bars that share elements elsewhere in the score are never altered.
"""
from __future__ import annotations

import shutil
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .phrase_model import PhraseDocument

GP_TPQ = 960
MAX_VOICES = 4
DEFAULT_TUNINGS = ([40, 45, 50, 55, 59, 64], [23, 28, 33, 38, 43])   # piano upper / lower staff in GP

_SHARP_STEPS = ["C", "C", "D", "D", "E", "F", "F", "G", "G", "A", "A", "B"]
_SHARP_ACC = ["", "#", "", "#", "", "", "#", "", "#", "", "#", ""]

# (ticks, NoteValue, dots, tuplet)  — largest first
_VALUES = [
    (3840, "Whole", 0, False), (2880, "Half", 1, False), (1920, "Half", 0, False),
    (1440, "Quarter", 1, False), (960, "Quarter", 0, False), (720, "Eighth", 1, False),
    (640, "Quarter", 0, True), (480, "Eighth", 0, False), (360, "16th", 1, False),
    (320, "Eighth", 0, True), (240, "16th", 0, False), (160, "16th", 0, True),
    (120, "32nd", 0, False), (80, "32nd", 0, True), (60, "64th", 0, False),
]

_DYNAMICS = [(15, "PPP"), (30, "PP"), (45, "P"), (60, "MP"), (75, "MF"), (90, "F"), (105, "FF"), (120, "FFF")]


class GPExportError(Exception):
    pass


@dataclass
class GPTrackSlot:
    index: int
    name: str
    instrument_type: str      # e.g. "acousticPiano", "electricGuitar"
    staff_count: int
    is_keyboard: bool


@dataclass
class ExportResult:
    path: Path
    first_bar: int
    last_bar: int
    notes_written: int
    split_bars: list[int] = field(default_factory=list)   # GP bars written in single-voice (tied) mode
    warnings: list[str] = field(default_factory=list)


# ── reading ───────────────────────────────────────────────────────────

def _read_gpif(path: Path) -> tuple[ET.Element, str]:
    if not path.exists():
        raise GPExportError(f"ファイルが見つかりません: {path}")
    if not zipfile.is_zipfile(path):
        raise GPExportError("書き込みは Guitar Pro 7/8 形式（.gp）のみ対応です。"
                           "Guitar Pro で開いて .gp 形式で保存し直してください")
    with zipfile.ZipFile(path) as zf:
        name = next((n for n in zf.namelist() if n.lower().endswith("score.gpif")), None)
        if name is None:
            raise GPExportError("score.gpif が見つかりません")
        return ET.fromstring(zf.read(name)), name


def list_tracks(path: str | Path) -> list[GPTrackSlot]:
    root, _ = _read_gpif(Path(path))
    return [_slot(i, t) for i, t in enumerate(root.findall("Tracks/Track"))]


def _slot(i: int, t: ET.Element) -> GPTrackSlot:
    itype = (t.findtext("InstrumentSet/Type") or "").strip()
    staves = max(1, len(t.findall("Staves/Staff")))
    keyboard = any(k in itype.lower() for k in ("piano", "keyboard", "organ", "harpsichord", "synth", "clav"))
    return GPTrackSlot(i, (t.findtext("Name") or f"Track {i + 1}").strip(), itype, staves, keyboard)


# ── rhythm spelling ───────────────────────────────────────────────────

def _align(ticks: int, tuplet: bool, dots: int) -> int:
    """Where a value may start: plain values on a multiple of themselves, dotted values on a
    multiple of twice their base (e.g. a dotted quarter on beat 1 or 3), triplets on themselves."""
    if tuplet:
        return ticks
    return ticks * 2 // 3 * 2 if dots else ticks


def spell(start: int, length: int) -> list[tuple[int, str, int, bool]]:
    """Split a duration starting at ``start`` (ticks within the bar) into GP values."""
    out = []
    while length > 0:
        for v in _VALUES:
            ticks, _, dots, tup = v
            if ticks <= length and start % _align(ticks, tup, dots) == 0:
                out.append(v)
                start += ticks
                length -= ticks
                break
        else:
            raise GPExportError(f"音価に変換できない長さです（{length} tick）")
    return out


def _dynamic(velocity: int) -> str:
    return min(_DYNAMICS, key=lambda d: abs(d[0] - velocity))[1]


# ── layout: phrase → per staff, per bar, voices of beats ──────────────

@dataclass
class _Piece:          # one note inside one bar
    pitch: int
    start: int         # ticks within the bar
    end: int
    velocity: int
    tie_in: bool       # continues from the previous bar
    tie_out: bool      # continues into the next bar


@dataclass
class _Beat:
    length: int
    value: tuple
    notes: list[tuple[int, bool, bool]]   # (pitch, tie_origin, tie_destination)
    velocity: int = 0


def _bar_pieces(doc: PhraseDocument, staff_of, staves: int, bar_ticks: int) -> list[list[list[_Piece]]]:
    """[staff][bar] → pieces."""
    meta = doc.meta
    tps = GP_TPQ // meta.steps_per_beat
    out = [[[] for _ in range(meta.bars)] for _ in range(staves)]
    total = meta.bars * bar_ticks
    for n in doc.notes:
        start = ((n.bar - 1) * meta.steps_per_bar + n.step) * tps
        end = min(start + n.length * tps, total)
        s = start
        while s < end:
            b = s // bar_ticks
            e = min(end, (b + 1) * bar_ticks)
            out[staff_of(n)][b].append(_Piece(n.pitch, s - b * bar_ticks, e - b * bar_ticks, n.velocity,
                                              tie_in=s > start, tie_out=e < end))
            s = e
    return out


def assign_strings(pitches: list[int], tuning: list[int], fixed: dict[int, int] | None = None) -> dict[int, int] | None:
    """Give each pitch its own string (open pitch ≤ note). ``fixed`` = pitch → string to keep
    (tied notes). Returns pitch → string index, or None if the chord does not fit."""
    out, used = {}, set()
    for pitch, string in (fixed or {}).items():
        if pitch in pitches and string < len(tuning) and tuning[string] <= pitch and string not in used:
            out[pitch] = string
            used.add(string)
    # lowest notes first (fewest usable strings), each on the highest free string below it
    for pitch in sorted(p for p in set(pitches) if p not in out):
        free = [i for i, open_ in enumerate(tuning) if open_ <= pitch and i not in used]
        if not free:
            return None
        out[pitch] = free[-1]
        used.add(free[-1])
    return out


def _split_chord(pitches: list[int], tuning: list[int]) -> list[list[int]]:
    """Split a chord into groups that each fit on the strings."""
    groups: list[list[int]] = []
    for p in sorted(set(pitches)):
        for g in groups:
            if assign_strings(g + [p], tuning) is not None:
                g.append(p)
                break
        else:
            groups.append([p])
    return groups


def _voices(pieces: list[_Piece], bar_ticks: int, tuning: list[int]) -> tuple[list[list[_Beat]], bool]:
    """Pack a bar's pieces into ≤4 voices of beats. Returns (voices, used_split_fallback)."""
    if not pieces:
        return [], False
    chords: dict[tuple[int, int, int], list[_Piece]] = {}
    by_span: dict[tuple[int, int], list[_Piece]] = {}
    for p in pieces:
        by_span.setdefault((p.start, p.end), []).append(p)
    for (s, e), ps in by_span.items():
        for gi, group in enumerate(_split_chord([p.pitch for p in ps], tuning)):
            chords[(s, e, gi)] = [p for p in ps if p.pitch in group]
    lanes: list[list[tuple[int, int, int]]] = []
    for key in sorted(chords):
        for lane in lanes:
            if lane[-1][1] <= key[0]:
                lane.append(key)
                break
        else:
            lanes.append([key])
    if len(lanes) <= MAX_VOICES:
        return [_lane_beats([(s, e, chords[(s, e, g)]) for s, e, g in lane], bar_ticks) for lane in lanes], False

    # fallback: one voice, cut everything at every boundary and tie through
    cuts = sorted({0, bar_ticks} | {p.start for p in pieces} | {p.end for p in pieces})
    capacity = len(tuning)
    segs = []
    for a, b in zip(cuts, cuts[1:]):
        sounding = [p for p in pieces if p.start <= a and p.end >= b]
        sounding = sorted(sounding, key=lambda p: -p.pitch)[:capacity]   # keep the top notes if it cannot fit
        if sounding:
            segs.append((a, b, [_Piece(p.pitch, a, b, p.velocity, tie_in=p.tie_in or p.start < a,
                                       tie_out=p.tie_out or p.end > b) for p in sounding]))
    return [_lane_beats(segs, bar_ticks)], True


def _lane_beats(segs: list[tuple[int, int, list[_Piece]]], bar_ticks: int) -> list[_Beat]:
    beats: list[_Beat] = []
    pos = 0

    def rest(a: int, b: int):
        for v in spell(a, b - a):
            beats.append(_Beat(v[0], v, []))

    for s, e, ps in segs:
        if s > pos:
            rest(pos, s)
        values = spell(s, e - s)
        vel = max(p.velocity for p in ps)
        for k, v in enumerate(values):
            first, last = k == 0, k == len(values) - 1
            notes = [(p.pitch, (not last) or p.tie_out, (not first) or p.tie_in) for p in sorted(ps, key=lambda p: p.pitch)]
            beats.append(_Beat(v[0], v, notes, vel))
        pos = e
    if pos < bar_ticks:
        rest(pos, bar_ticks)
    return beats


# ── XML building ──────────────────────────────────────────────────────

class _Ids:
    def __init__(self, root: ET.Element, path: str):
        self.next = 1 + max((int(e.get("id")) for e in root.findall(path) if (e.get("id") or "").isdigit()),
                            default=-1)

    def take(self) -> str:
        i, self.next = self.next, self.next + 1
        return str(i)


def _pitch_el(parent: ET.Element, name: str, midi: int, octave_shift: int = 0):
    prop = ET.SubElement(parent, "Property", name=name)
    pitch = ET.SubElement(prop, "Pitch")
    ET.SubElement(pitch, "Step").text = _SHARP_STEPS[midi % 12]
    ET.SubElement(pitch, "Accidental").text = _SHARP_ACC[midi % 12]
    ET.SubElement(pitch, "Octave").text = str(midi // 12 + octave_shift)


def _note_el(nid: str, midi: int, tie_origin: bool, tie_dest: bool, transpose: int,
             string: int, fret: int) -> ET.Element:
    """A note as Guitar Pro writes it on a piano staff (same layout as GP's own files).

    GP octave numbers are MIDI // 12 (MIDI 60 = C5 in GP's ConcertPitch).
    TransposedPitch is the written pitch (track transposition applied).
    """
    note = ET.Element("Note", id=nid)
    if tie_origin or tie_dest:
        ET.SubElement(note, "Tie", origin=str(tie_origin).lower(), destination=str(tie_dest).lower())
    ET.SubElement(note, "InstrumentArticulation").text = "0"
    props = ET.SubElement(note, "Properties")
    _pitch_el(props, "ConcertPitch", midi)
    fret_p = ET.SubElement(props, "Property", name="Fret")
    ET.SubElement(fret_p, "Fret").text = str(fret)
    midi_p = ET.SubElement(props, "Property", name="Midi")
    ET.SubElement(midi_p, "Number").text = str(midi)
    string_p = ET.SubElement(props, "Property", name="String")
    ET.SubElement(string_p, "String").text = str(string)
    _pitch_el(props, "TransposedPitch", midi - transpose)
    return note


def _staff_tunings(track: ET.Element, staves: int) -> list[list[int]]:
    out = []
    for i, staff in enumerate(track.findall("Staves/Staff")[:staves]):
        pitches = None
        for prop in staff.findall("Properties/Property"):
            if prop.get("name") == "Tuning":
                try:
                    pitches = sorted(int(x) for x in (prop.findtext("Pitches") or "").split())
                except ValueError:
                    pitches = None
        out.append(pitches or DEFAULT_TUNINGS[min(i, 1)])
    while len(out) < staves:
        out.append(DEFAULT_TUNINGS[min(len(out), 1)])
    return out


def _transpose_semitones(track: ET.Element) -> int:
    try:
        chrom = int((track.findtext("Transpose/Chromatic") or "0").strip())
        octave = int((track.findtext("Transpose/Octave") or "0").strip())
    except ValueError:
        return 0
    return chrom + 12 * octave


def write_phrase(doc: PhraseDocument, gp_path: str | Path, track_index: int, first_bar: int,
                 out_path: str | Path | None = None) -> ExportResult:
    gp_path = Path(gp_path)
    root, gpif_name = _read_gpif(gp_path)
    tracks = root.findall("Tracks/Track")
    if not 0 <= track_index < len(tracks):
        raise GPExportError(f"トラック番号が範囲外です: {track_index}")
    track = tracks[track_index]
    slot = _slot(track_index, track)
    masters = root.findall("MasterBars/MasterBar")
    meta = doc.meta
    last_bar = first_bar + meta.bars - 1
    if first_bar < 1 or last_bar > len(masters):
        raise GPExportError(f"GP の小節範囲を超えます: {first_bar}〜{last_bar}小節（曲は {len(masters)} 小節）")

    bar_ticks = meta.time_sig_num * GP_TPQ * 4 // meta.time_sig_den
    warnings = []
    for i in range(first_bar - 1, last_bar):
        sig = (masters[i].findtext("Time") or "4/4").strip()
        if sig != f"{meta.time_sig_num}/{meta.time_sig_den}":
            raise GPExportError(f"GP {i + 1}小節は {sig} 拍子で、フレーズ（{meta.time_sig_num}/{meta.time_sig_den}）"
                                "と合いません")
    if not slot.is_keyboard:
        raise GPExportError(f"「{slot.name}」はピアノ（鍵盤）トラックではありません。"
                           "Guitar Pro でピアノトラックを追加してから選んでください")

    staves = slot.staff_count
    staff_of = (lambda n: 0 if n.hand == "R" else 1) if staves >= 2 else (lambda n: 0)
    pieces = _bar_pieces(doc, staff_of, min(staves, 2), bar_ticks)
    col0 = sum(_slot(i, t).staff_count for i, t in enumerate(tracks[:track_index]))
    transpose = _transpose_semitones(track)
    tunings = _staff_tunings(track, staves)
    dropped: list[str] = []
    for staff in range(min(staves, 2)):
        for b in range(meta.bars):
            keep = []
            for p in pieces[staff][b]:
                if p.pitch < tunings[staff][0] and staves >= 2 and staff == 0 and p.pitch >= tunings[1][0]:
                    pieces[1][b].append(p)          # too low for the upper staff → lower staff
                elif p.pitch < tunings[staff][0]:
                    dropped.append(f"{first_bar + b}小節 {p.pitch}")
                else:
                    keep.append(p)
            pieces[staff][b] = keep

    for parent_tag in ("Bars", "Voices", "Beats", "Notes", "Rhythms"):
        if root.find(parent_tag) is None:
            ET.SubElement(root, parent_tag)
    bars_el, voices_el, beats_el = root.find("Bars"), root.find("Voices"), root.find("Beats")
    notes_el, rhythms_el = root.find("Notes"), root.find("Rhythms")
    ids = {k: _Ids(root, f"{k}s/{k}") for k in ("Bar", "Voice", "Beat", "Note", "Rhythm")}
    old_bars = {b.get("id"): b for b in bars_el.findall("Bar")}
    rhythm_ids: dict[tuple, str] = {}

    def rhythm(value) -> str:
        key = value[1:]
        if key not in rhythm_ids:
            rid = ids["Rhythm"].take()
            r = ET.SubElement(rhythms_el, "Rhythm", id=rid)
            ET.SubElement(r, "NoteValue").text = value[1]
            if value[2]:
                ET.SubElement(r, "AugmentationDot", count=str(value[2]))
            if value[3]:
                ET.SubElement(r, "PrimaryTuplet", num="3", den="2")
            rhythm_ids[key] = rid
        return rhythm_ids[key]

    split_bars, written = [], 0
    for staff in range(staves):
        col = col0 + staff
        tuning = tunings[staff]
        tie_strings: dict[int, int] = {}      # pitch → string of a note tied into the next beat
        for b in range(meta.bars):
            mb = masters[first_bar - 1 + b]
            bar_ids = (mb.findtext("Bars") or "").split()
            if col >= len(bar_ids):
                raise GPExportError("小節とトラックの対応が読めません（ファイル構造が想定外）")
            old = old_bars.get(bar_ids[col])
            new_bar = ET.SubElement(bars_el, "Bar", id=ids["Bar"].take())
            clef = old.findtext("Clef") if old is not None else None
            ET.SubElement(new_bar, "Clef").text = (clef or ("G2" if staff == 0 else "F4")).strip()
            staff_pieces = pieces[staff][b] if staff < len(pieces) else []
            voices, split = _voices(staff_pieces, bar_ticks, tuning)
            if split:
                split_bars.append(first_bar + b)
            voice_ids = []
            for beats in voices:
                vid = ids["Voice"].take()
                beat_ids = []
                for beat in beats:
                    bid = ids["Beat"].take()
                    be = ET.SubElement(beats_el, "Beat", id=bid)
                    if beat.notes:
                        ET.SubElement(be, "Dynamic").text = _dynamic(beat.velocity)
                    ET.SubElement(be, "Rhythm", ref=rhythm(beat.value))
                    if beat.notes:
                        nids = []
                        fixed = {p: tie_strings[p] for p, _, t_in in beat.notes if t_in and p in tie_strings}
                        pitches = [p for p, _, _ in beat.notes]
                        strings = assign_strings(pitches, tuning, fixed) or assign_strings(pitches, tuning) or {}
                        for pitch, t_out, t_in in beat.notes:
                            nid = ids["Note"].take()
                            string = strings.get(pitch, 0)
                            notes_el.append(_note_el(nid, pitch, t_out, t_in, transpose,
                                                     string, pitch - tuning[string]))
                            if t_out:
                                tie_strings[pitch] = string
                            else:
                                tie_strings.pop(pitch, None)
                            nids.append(nid)
                            if not t_in:
                                written += 1
                        ET.SubElement(be, "Notes").text = " ".join(nids)
                    beat_ids.append(bid)
                v = ET.SubElement(voices_el, "Voice", id=vid)
                ET.SubElement(v, "Beats").text = " ".join(beat_ids)
                voice_ids.append(vid)
            ET.SubElement(new_bar, "Voices").text = " ".join((voice_ids + ["-1"] * MAX_VOICES)[:MAX_VOICES])
            bar_ids[col] = new_bar.get("id")
            mb.find("Bars").text = " ".join(bar_ids)

    if staves == 1 and any(n.hand == "L" for n in doc.notes):
        warnings.append("1段のトラックなので、左手も同じ段に書きました")
    if doc.pedal:
        warnings.append("サステインペダルは書き込んでいません（Guitar Pro 側で必要なら追加してください）")
    if dropped:
        warnings.append("Guitar Pro の譜表で扱えない低い音を省きました: " + ", ".join(dropped))
    if split_bars:
        warnings.append("声部が多い小節はタイで分割して書きました: " + ", ".join(map(str, split_bars)) + "小節")

    out_path = Path(out_path) if out_path else gp_path.with_name(f"{gp_path.stem}_claude2midi.gp")
    if out_path.resolve() == gp_path.resolve():
        raise GPExportError("元のファイルには上書きしません。別の名前を指定してください")
    _write_zip(gp_path, out_path, gpif_name, root)
    return ExportResult(out_path, first_bar, last_bar, written, split_bars, warnings)


def _write_zip(src: Path, dst: Path, gpif_name: str, root: ET.Element) -> None:
    data = ('<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")).encode("utf-8")
    tmp = dst.with_name(dst.name + ".tmp")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            payload = data if item.filename == gpif_name else zin.read(item.filename)
            zout.writestr(item, payload)
    shutil.move(str(tmp), str(dst))
