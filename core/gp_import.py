"""
Guitar Pro (.gp / .gpx / .gp5 …) → song overview and a compact, text-only
"song context" that Claude reads before writing a piano part that fits.

Note events come from the gp2logic parsers (core/gp/, 960 ticks per quarter).
Bar-level information (time signatures, section names, key, tempo) is read
here: from the GPIF XML for GP7/8 files, from PyGuitarPro measure headers for
older formats.

Bar numbers are the *notated* Guitar Pro bar numbers (repeats are not unrolled),
which match Logic bars when the song was imported from the same file.
"""
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .gp.gp_parser import parse_gp_file, NoteEvent
from .pitch import midi_to_name, pc_name

GP_TPQ = 960            # Guitar Pro parser resolution (ticks per quarter)
MAX_CONTEXT_BARS = 32   # keep the context (and Claude's input) small

# Circle of fifths: index = accidentals + 7
_MAJOR_BY_ACC = ["Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"]
_MINOR_BY_ACC = ["Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#", "G#", "D#", "A#"]

_ART_TAGS = {"palm_mute": "pm", "palm_mute_dead": "x", "dead_note": "x", "ghost_note": "gh",
             "bend": "bend", "tremolo_picking": "trem", "natural_harmonic": "harm",
             "pinch_harmonic": "harm", "artificial_harmonic": "harm"}


class GPImportError(ValueError):
    pass


@dataclass
class GPBar:
    number: int          # 1-based notated bar number
    num: int             # time signature
    den: int
    start: int           # tick (960/quarter)
    end: int
    section: str = ""    # section text starting at this bar ("" if none)


@dataclass
class GPTrack:
    index: int
    name: str
    instrument: str
    events: list[NoteEvent] = field(default_factory=list)


@dataclass
class GPSong:
    path: str
    title: str
    bars: list[GPBar]
    tracks: list[GPTrack]
    key_accidentals: int = 0
    key_mode: str = "major"
    tempo_changes: list[tuple[int, float]] = field(default_factory=list)   # (bar, bpm), first is bar 1

    @property
    def key_name(self) -> str:
        idx = max(-7, min(7, self.key_accidentals)) + 7
        if self.key_mode == "minor":
            return f"{_MINOR_BY_ACC[idx]} minor"
        return f"{_MAJOR_BY_ACC[idx]} major"

    def bpm_at(self, bar: int) -> float:
        bpm = self.tempo_changes[0][1] if self.tempo_changes else 120.0
        for b, t in self.tempo_changes:
            if b <= bar:
                bpm = t
        return bpm

    def sections(self) -> list[tuple[str, int, int]]:
        """[(name, first_bar, last_bar)] in order."""
        starts = [(b.number, b.section) for b in self.bars if b.section]
        out = []
        for i, (first, name) in enumerate(starts):
            last = starts[i + 1][0] - 1 if i + 1 < len(starts) else len(self.bars)
            out.append((name, first, last))
        return out

    def section_of(self, bar: int) -> str:
        for name, first, last in self.sections():
            if first <= bar <= last:
                return name
        return ""


# ── loading ───────────────────────────────────────────────────────────

def _bars_from_meters(meters: list[tuple[int, int]], sections: list[str]) -> list[GPBar]:
    bars, tick = [], 0
    for i, (num, den) in enumerate(meters):
        length = num * GP_TPQ * 4 // den
        bars.append(GPBar(i + 1, num, den, tick, tick + length, sections[i] if i < len(sections) else ""))
        tick += length
    return bars


def _read_gpif_meta(path: str) -> dict:
    with zipfile.ZipFile(path) as zf:
        name = next((n for n in zf.namelist() if n.lower().endswith("score.gpif")), None)
        if name is None:
            raise GPImportError("score.gpif が見つかりません")
        root = ET.fromstring(zf.read(name))

    meters, sections = [], []
    key_acc, key_mode = 0, "major"
    for i, mb in enumerate(root.findall("MasterBars/MasterBar")):
        try:
            num, den = (int(x) for x in (mb.findtext("Time") or "4/4").strip().split("/"))
        except ValueError:
            num, den = 4, 4
        meters.append((num, den))
        sec = mb.find("Section")
        sections.append(" ".join(filter(None, [(sec.findtext("Letter") or "").strip(),
                                               (sec.findtext("Text") or "").strip()])) if sec is not None else "")
        if i == 0 and mb.find("Key") is not None:
            try:
                key_acc = int((mb.findtext("Key/AccidentalCount") or "0").strip())
            except ValueError:
                pass
            key_mode = "minor" if (mb.findtext("Key/Mode") or "").strip().lower() == "minor" else "major"

    tempos = []
    for auto in root.findall("MasterTrack/Automations/Automation"):
        if (auto.findtext("Type") or "").strip() != "Tempo":
            continue
        try:
            bar0 = int((auto.findtext("Bar") or "0").strip())
            bpm = float((auto.findtext("Value") or "").strip().split()[0])
        except (ValueError, IndexError):
            continue
        tempos.append((bar0 + 1, bpm))
    tempos.sort()

    title = (root.findtext("Score/Title") or "").strip()
    return {"meters": meters, "sections": sections, "key_acc": key_acc, "key_mode": key_mode,
            "tempos": tempos, "title": title}


def _read_legacy_meta(path: str) -> dict:
    import guitarpro
    song = guitarpro.parse(path)
    meters, sections, tempos = [], [], [(1, float(song.tempo))]
    for h in song.measureHeaders:
        meters.append((h.timeSignature.numerator, h.timeSignature.denominator.value))
        sections.append(h.marker.title.strip() if getattr(h, "marker", None) and h.marker.title else "")
    try:
        key_acc, minor = song.key.value
    except (AttributeError, TypeError, ValueError):
        key_acc, minor = 0, False
    return {"meters": meters, "sections": sections, "key_acc": int(key_acc),
            "key_mode": "minor" if minor else "major", "tempos": tempos, "title": song.title or ""}


def load_gp(path: str | Path) -> GPSong:
    path = str(Path(path).expanduser())
    if not Path(path).exists():
        raise GPImportError(f"ファイルが見つかりません: {path}")
    try:
        meta = _read_gpif_meta(path) if zipfile.is_zipfile(path) else _read_legacy_meta(path)
        _song, tracks_raw = parse_gp_file(path)
    except GPImportError:
        raise
    except Exception as e:
        raise GPImportError(f"Guitar Pro ファイルを読めません: {e}") from e

    bars = _bars_from_meters(meta["meters"], meta["sections"])
    tempos = meta["tempos"] or [(1, float(getattr(_song, "tempo", 120) or 120))]
    if tempos[0][0] != 1:
        tempos.insert(0, (1, tempos[0][1]))
    tracks = [GPTrack(t.index, t.name, t.instrument, list(t.events)) for t in tracks_raw]
    return GPSong(path=path, title=meta["title"] or Path(path).stem, bars=bars, tracks=tracks,
                  key_accidentals=meta["key_acc"], key_mode=meta["key_mode"], tempo_changes=tempos)


# ── overview ──────────────────────────────────────────────────────────

def overview(song: GPSong) -> str:
    lines = [f"Guitar Pro: {song.title}  ({Path(song.path).name})",
             f"{len(song.bars)} bars, key {song.key_name}, tempo " +
             ", ".join(f"{bpm:g} BPM from bar {b}" for b, bpm in song.tempo_changes)]
    meters = []
    for b in song.bars:
        sig = f"{b.num}/{b.den}"
        if not meters or meters[-1][1] != sig:
            meters.append((b.number, sig))
    lines.append("time signatures: " + ", ".join(f"{sig} from bar {n}" for n, sig in meters))
    secs = song.sections()
    if secs:
        lines.append("sections:")
        lines += [f"  - {name}: bars {first}–{last}" for name, first, last in secs]
    lines.append("tracks:")
    for t in song.tracks:
        lines.append(f"  - [{t.index}] {t.name} ({t.instrument or '?'}) — {len(t.events)} notes")
    return "\n".join(lines)


# ── context for Claude ────────────────────────────────────────────────

@dataclass
class SongContext:
    text: str                 # what Claude reads
    first_bar: int
    last_bar: int
    bpm: float
    time_sig: tuple[int, int] | None   # None when the range mixes meters
    key: str
    steps_per_beat: int
    track_names: list[str]
    warnings: list[str] = field(default_factory=list)


def _choose_grid(events: list[NoteEvent], starts: list[int]) -> int:
    """Smallest of 16ths / 16th triplets / 32nds that every onset sits on."""
    for spb in (4, 6, 8):
        step = GP_TPQ // spb
        if all(((e.tick - s) % step) == 0 for e, s in zip(events, starts)):
            return spb
    return 4


def _bar_for_tick(bars: list[GPBar], tick: int) -> GPBar | None:
    for b in bars:
        if b.start <= tick < b.end:
            return b
    return None


def guess_chord(weights: Counter, bass_pc: int | None, flats: bool = False) -> str:
    """Rough chord label from a duration-weighted pitch-class histogram."""
    if not weights:
        return "N.C."
    total = sum(weights.values())
    best, best_root, best_score = "N.C.", None, -1e9
    for root in range(12):
        for suffix, ivs in (("m", (0, 3, 7)), ("", (0, 4, 7)), ("5", (0, 7)),
                            ("dim", (0, 3, 6)), ("sus2", (0, 2, 7)), ("sus4", (0, 5, 7))):
            pcs = {(root + i) % 12 for i in ivs}
            inside = sum(w for pc, w in weights.items() if pc in pcs)
            outside = total - inside
            score = inside - 1.2 * outside - 0.08 * total * len(ivs)
            if suffix in ("dim", "sus2", "sus4"):
                score -= 0.15 * total   # prefer plain triads / power chords unless clearly coloured
            if root == bass_pc:
                score += 0.25 * total
            if suffix == "5" and any(weights.get((root + i) % 12, 0) > 0.15 * total for i in (3, 4)):
                continue   # a clear third is present → not a power chord
            if score > best_score:
                best, best_root, best_score = pc_name(root, flats) + suffix, root, score
    if bass_pc is not None and best_root is not None and bass_pc != best_root:
        best += "/" + pc_name(bass_pc, flats)
    return best


def build_context(song: GPSong, first_bar: int, last_bar: int,
                  track_indexes: list[int] | None = None) -> SongContext:
    nbars = len(song.bars)
    if not 1 <= first_bar <= last_bar <= nbars:
        raise GPImportError(f"小節範囲が不正です: {first_bar}–{last_bar}（1–{nbars}）")
    warnings = []
    if last_bar - first_bar + 1 > MAX_CONTEXT_BARS:
        warnings.append(f"{MAX_CONTEXT_BARS}小節を超えるため {first_bar}–{first_bar + MAX_CONTEXT_BARS - 1} に縮めました")
        last_bar = first_bar + MAX_CONTEXT_BARS - 1
    bars = song.bars[first_bar - 1:last_bar]
    lo, hi = bars[0].start, bars[-1].end

    tracks = song.tracks if track_indexes is None else [t for t in song.tracks if t.index in track_indexes]
    in_range = {t.index: [e for e in t.events if lo <= e.tick < hi] for t in tracks}
    tracks = [t for t in tracks if in_range[t.index]]
    if not tracks:
        raise GPImportError("選択した範囲・トラックにノートがありません")

    meters = {(b.num, b.den) for b in bars}
    time_sig = next(iter(meters)) if len(meters) == 1 else None
    if time_sig is None:
        warnings.append("範囲内で拍子が変わります。ピアノは拍子が一定の範囲ごとに作ってください")

    all_events = [e for t in tracks for e in in_range[t.index]]
    starts = [_bar_for_tick(bars, e.tick).start for e in all_events]
    spb = _choose_grid(all_events, starts)
    step_ticks = GP_TPQ // spb
    off_grid = sum(1 for e, s in zip(all_events, starts) if (e.tick - s) % step_ticks)
    if off_grid:
        warnings.append(f"{off_grid} 個のノートがグリッド外のため最寄りのステップに丸めました")

    bpm = song.bpm_at(first_bar)
    flats = song.key_accidentals < 0   # spell Bb rather than A# in flat keys
    if any(first_bar < b <= last_bar for b, _ in song.tempo_changes):
        warnings.append("範囲内でテンポが変わります（フレーズは開始時のテンポで作ります）")

    def bar_line(events: list[NoteEvent], bar: GPBar) -> str:
        by_step: dict[int, list[NoteEvent]] = {}
        for e in events:
            step = round((e.tick - bar.start) / step_ticks)
            by_step.setdefault(step, []).append(e)
        parts = []
        for step in sorted(by_step):
            group = sorted(by_step[step], key=lambda e: e.midi_pitch)
            pitches = "+".join(midi_to_name(e.midi_pitch, flats) for e in group)
            length = max(1, round(max(e.duration_ticks for e in group) / step_ticks))
            tags = sorted({_ART_TAGS[e.articulation_id] for e in group if e.articulation_id in _ART_TAGS})
            parts.append(f"{pitches}@{step}({length}{',' + ','.join(tags) if tags else ''})")
        return " ".join(parts) if parts else "rest"

    grid_jp = {4: "16th notes", 6: "16th-note triplets", 8: "32nd notes"}[spb]
    sig_text = f"{time_sig[0]}/{time_sig[1]}" if time_sig else "mixed"
    sec_names = []
    for name, f, l in song.sections():
        if f <= last_bar and l >= first_bar:
            sec_names.append(f"{name} (GP bars {max(f, first_bar)}–{min(l, last_bar)})")
    lines = [
        f"Guitar Pro song: {song.title}",
        f"Excerpt: Guitar Pro bars {first_bar}–{last_bar} → piano bars 1–{last_bar - first_bar + 1} "
        f"(piano bar 1 = GP bar {first_bar}). {sig_text}, {bpm:g} BPM, key {song.key_name}.",
    ]
    if sec_names:
        lines.append("Sections: " + "; ".join(sec_names))
    lines += [
        f"Grid: {grid_jp}, {spb} steps per quarter. Notation: pitch@step(length in steps[,tags]); "
        "chords joined with '+'; C4 = middle C. Tags: pm = palm mute, x = dead/muted note, gh = ghost, "
        "trem = tremolo picking, harm = harmonic.",
        "Bars identical to an earlier bar of the same track are written as '= bar N'.",
    ]

    # Identical tracks (doubled rhythm guitars) are listed once.
    seen_tracks: dict[tuple, str] = {}
    for t in tracks:
        lines.append("")
        lines.append(f"## {t.name} ({t.instrument or '?'})")
        bar_texts: list[str] = []
        for i, bar in enumerate(bars):
            events = [e for e in in_range[t.index] if bar.start <= e.tick < bar.end]
            bar_texts.append(bar_line(events, bar))
        sig = tuple(bar_texts)
        if sig in seen_tracks:
            lines.append(f"(identical to {seen_tracks[sig]})")
            continue
        seen_tracks[sig] = t.name
        first_seen: dict[str, int] = {}
        for i, text in enumerate(bar_texts):
            n = i + 1
            if text in first_seen and text != "rest":
                lines.append(f"bar {n}: = bar {first_seen[text]}")
            else:
                first_seen.setdefault(text, n)
                lines.append(f"bar {n}: {text}")

    # Harmony guess from every selected track, per bar
    lines += ["", "## Harmony guess per bar (from all tracks above; verify against the notes)"]
    for i, bar in enumerate(bars):
        weights: Counter = Counter()
        lowest = None
        for t in tracks:
            for e in in_range[t.index]:
                if bar.start <= e.tick < bar.end and e.articulation_id not in ("dead_note", "palm_mute_dead"):
                    weights[e.midi_pitch % 12] += min(e.duration_ticks, bar.end - e.tick)
                    if lowest is None or e.midi_pitch < lowest:
                        lowest = e.midi_pitch
        lines.append(f"bar {i + 1}: {guess_chord(weights, lowest % 12 if lowest is not None else None, flats)}")

    return SongContext(text="\n".join(lines), first_bar=first_bar, last_bar=last_bar, bpm=bpm,
                       time_sig=time_sig, key=song.key_name, steps_per_beat=spb,
                       track_names=[t.name for t in tracks], warnings=warnings)
