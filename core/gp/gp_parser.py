"""
Parses GuitarPro files (.gp, .gpx, .gp5) using the guitarpro library.
Returns a list of NoteEvent objects with timing and articulation info.
"""
from dataclasses import dataclass, field
from typing import Optional
import guitarpro


@dataclass
class BendPoint:
    """One point in a pitch-bend envelope, as a fraction of note duration."""
    offset_frac: float   # 0.0 = note start, 1.0 = note end
    semitones: float     # positive = bend up (1.0 = 1 semitone)


@dataclass
class NoteEvent:
    """A single note with its position in ticks and detected articulation."""
    tick: int
    duration_ticks: int
    midi_pitch: int          # The actual pitch of the note
    velocity: int
    articulation_id: str     # canonical articulation key
    string_num: int = 0      # 0-based string number (GPIF convention)
    bend_points: list = field(default_factory=list)   # list of BendPoint
    vibrato_type: Optional[str] = None                # "Slight", "Wide", or None
    is_let_ring: bool = False  # let ring: note rings until next note on same string
    tremolo_value: Optional[str] = None               # "1/2"=8th, "1/4"=16th, "1/8"=32nd
    is_staccato: bool = False  # staccato: play a shortened, detached note
    whammy_points: list = field(default_factory=list)  # beat-level tremolo-bar BendPoints
    stroke: Optional[str] = None   # chord stroke direction: "Up", "Down", or None


@dataclass
class TrackInfo:
    index: int
    name: str
    channel: int
    events: list = field(default_factory=list)  # list of NoteEvent
    bar_bounds: list = field(default_factory=list)  # [(start_tick, end_tick)] per measure
    key_accidentals: int = 0      # key signature: >0 sharps, <0 flats (first measure)
    key_mode: str = "major"       # "major" | "minor"
    bar_keys: list = field(default_factory=list)  # accidental count per measure (転調対応)
    instrument: str = ""          # instrument name (GPIF InstrumentSet/Name)
    tuning: list = field(default_factory=list)  # open-string sounding pitches, low→high
    fret_count: int = 24          # highest fret — bounds the playable range
    staff_count: int = 1          # 段数 (grand staff = 2); MasterBar/Bars は譜表単位


def detect_instrument_mode(instrument_name: str) -> str:
    """Classify an instrument name into a sound-source mode:
    'strings' / 'brass' / 'guitar'.

    - 擦弦楽器 (violin/viola/cello/contrabass 等) → strings
    - 金管楽器 → brass
    - それ以外 (ギター・ベース含む) → guitar
    Checked in this order so that "Contrabass"/"Double Bass" hit the strings
    keywords before the generic "bass" (= bass guitar) falls through.
    """
    n = (instrument_name or "").lower()
    strings_kw = ("violin", "viola", "cello", "violoncello", "contrabass",
                  "double bass", "doublebass", "upright bass", "fiddle",
                  "strings", "string ensemble")
    brass_kw = ("trumpet", "trombone", "horn", "tuba", "cornet",
                "flugel", "euphonium", "brass")
    if any(k in n for k in strings_kw):
        return "strings"
    if any(k in n for k in brass_kw):
        return "brass"
    return "guitar"


def _detect_stroke(beat) -> Optional[str]:
    """Return 'down' or 'up' from beat stroke, or None."""
    if not hasattr(beat, 'stroke') or beat.stroke is None:
        return None
    stroke = beat.stroke
    # guitarpro: stroke.value = StrokeEffect enum
    sv = getattr(stroke, 'value', None)
    if sv is None:
        return None
    sv_str = str(sv).lower()
    if 'down' in sv_str:
        return 'down'
    if 'up' in sv_str:
        return 'up'
    return None


def _is_palm_mute(beat) -> bool:
    if not hasattr(beat, 'effect') or beat.effect is None:
        return False
    return getattr(beat.effect, 'palmMute', False)


def _detect_harmonic_type(note):
    """Return 'natural', 'pinch', 'artificial', or None."""
    if not hasattr(note, 'effect') or note.effect is None:
        return None
    h = getattr(note.effect, 'harmonic', None)
    if h is None:
        return None
    h_type = str(type(h).__name__).lower()
    if 'natural' in h_type:
        return 'natural'
    if 'pinch' in h_type or 'semi' in h_type:
        return 'pinch'
    if 'artificial' in h_type or 'tapped' in h_type or 'feedback' in h_type:
        return 'artificial'
    return 'natural'


def _detect_slides(note) -> list:
    """Return list of slide type strings from note.effect.slides."""
    if not hasattr(note, 'effect') or note.effect is None:
        return []
    slides = getattr(note.effect, 'slides', [])
    if not slides:
        return []
    result = []
    for s in slides:
        s_str = str(s).lower()
        if 'intofrombove' in s_str or 'fromabove' in s_str or 'fromplucked' in s_str:
            result.append('from_above')
        elif 'intofromblow' in s_str or 'frombelow' in s_str:
            result.append('from_below')
        elif 'outdownward' in s_str or 'downward' in s_str:
            result.append('to_down')
        elif 'outupward' in s_str or 'upward' in s_str:
            result.append('to_up')
        elif 'legato' in s_str:
            result.append('legato')
        elif 'shift' in s_str:
            result.append('shift')
        else:
            result.append('legato')
    return result


def _articulation_from_beat_note(beat, note, string_index: int) -> str:
    """Derive the canonical articulation ID from a beat+note combination."""
    # Note-level techniques take priority
    effect = getattr(note, 'effect', None)

    is_dead = getattr(note, 'type', None) is not None and \
              str(getattr(note, 'type', '')).lower() in ('dead', 'muted')

    is_hammer = effect and getattr(effect, 'hammer', False)
    is_pull = effect and getattr(effect, 'pullOff', False)
    slides = _detect_slides(note)
    harmonic = _detect_harmonic_type(note)
    bend = effect and getattr(effect, 'bend', None)

    palm_mute = _is_palm_mute(beat)
    stroke = _detect_stroke(beat)

    beat_effect = getattr(beat, 'effect', None)
    is_tremolo = beat_effect and getattr(beat_effect, 'tremoloPicking', None)
    is_vibrato = (beat_effect and getattr(beat_effect, 'vibrato', False)) or \
                 (effect and getattr(effect, 'vibrato', False))
    is_tap = beat_effect and getattr(beat_effect, 'tap', False)
    is_slap = beat_effect and getattr(beat_effect, 'slap', False)
    is_pop = beat_effect and getattr(beat_effect, 'pop', False)

    # Priority order — IDs match GP-vocab (same as gp7_parser)
    if is_slap:
        return 'slap'
    if is_pop:
        return 'pop'
    if is_tap:
        return 'tapping'
    if harmonic == 'pinch':
        return 'pinch_harmonic'
    if harmonic == 'natural':
        return 'natural_harmonic'
    if harmonic == 'artificial':
        return 'artificial_harmonic'
    if is_tremolo:
        return 'tremolo_picking'
    if slides:
        # guitarpro slide types → GP-vocab IDs
        s = slides[0]
        if s == 'legato':
            return 'legato_slide'
        if s == 'shift':
            return 'shift_slide'
        if s == 'from_above':
            return 'slide_in_above'
        if s == 'from_below':
            return 'slide_in_below'
        if s == 'to_down':
            return 'slide_out_down'
        if s == 'to_up':
            return 'slide_out_up'
        return 'shift_slide'
    if is_hammer:
        return 'hammer_on'
    if is_pull:
        return 'pull_off'
    if bend:
        return 'bend'
    if is_vibrato:
        return 'vibrato'
    if is_dead and palm_mute:
        return 'palm_mute_dead'
    if palm_mute:
        return 'palm_mute'
    if is_dead:
        return 'dead_note'
    return 'normal'


def _is_zip(filepath: str) -> bool:
    """GP7 (.gp) files are ZIP archives; detect by magic bytes."""
    try:
        with open(filepath, "rb") as f:
            return f.read(2) == b"PK"
    except OSError:
        return False


def parse_gp_file(filepath: str) -> tuple:
    """
    Parse a GuitarPro file and return (song_or_tempo, [TrackInfo]).
    Automatically detects GP7 (ZIP-based) vs older formats.
    """
    if _is_zip(filepath):
        from .gp7_parser import parse_gp7_file
        tempo, tracks = parse_gp7_file(filepath)
        # Return a simple object that carries tempo so main_window stays compatible
        class _Song:
            pass
        song = _Song()
        song.tempo = tempo
        return song, tracks

    song = guitarpro.parse(filepath)
    ticks_per_beat = 960  # guitarpro internal resolution

    # Key signature: KeySignature.value = (accidental_count, is_minor)
    key_acc, key_mode = 0, "major"
    try:
        kv = song.key.value
        key_acc  = int(kv[0])
        key_mode = "minor" if kv[1] else "major"
    except (AttributeError, TypeError, IndexError, ValueError):
        pass

    tracks = []
    for track_idx, track in enumerate(song.tracks):
        # Instrument category from the GM program number
        # (40-45 solo strings / 48-51 ensembles → strings, 56-63 → brass)
        prog = track.channel.instrument if track.channel else 0
        if prog in range(40, 46) or prog in range(48, 52):
            instrument = "strings"
        elif prog in range(56, 64):
            instrument = "brass"
        else:
            instrument = ""

        info = TrackInfo(
            index=track_idx,
            name=track.name or f"Track {track_idx + 1}",
            channel=track.channel.channel if track.channel else 0,
            key_accidentals=key_acc,
            key_mode=key_mode,
            instrument=instrument,
            tuning=[s.value for s in reversed(track.strings)] if track.strings else [],
            fret_count=int(getattr(track, 'fretCount', 24) or 24),
        )

        current_tick = 0
        for measure in track.measures:
            beat_tick = current_tick
            for voice in measure.voices:
                voice_tick = current_tick
                for beat in voice.beats:
                    duration_ticks = _beat_duration_ticks(beat, ticks_per_beat)
                    beat_effect = getattr(beat, 'effect', None)
                    is_let_ring = bool(beat_effect and getattr(beat_effect, 'letRing', False))
                    stroke_dir = _detect_stroke(beat)   # 'down' / 'up' / None

                    # Tremolo picking speed: TremoloPickingEffect.duration.value
                    # 8=8th note("1/2"), 16=16th("1/4"), 32=32nd("1/8")
                    _tp = beat_effect and getattr(beat_effect, 'tremoloPicking', None)
                    tremolo_value: Optional[str] = None
                    if _tp is not None:
                        _dur_val = getattr(getattr(_tp, 'duration', None), 'value', None)
                        tremolo_value = {8: "1/2", 16: "1/4", 32: "1/8"}.get(_dur_val, "1/4")

                    for note in beat.notes:
                        # note.value is the fret, note.string is 1-based
                        # The actual MIDI pitch: combine with tuning
                        midi_pitch = _note_to_midi(song, track, note)
                        articulation = _articulation_from_beat_note(beat, note, note.string)
                        velocity = getattr(beat, 'velocity', None)
                        if velocity is None:
                            velocity = getattr(note, 'velocity', 95)
                        # guitarpro velocity is enum; convert to int
                        if hasattr(velocity, 'value'):
                            velocity = velocity.value

                        evt = NoteEvent(
                            tick=voice_tick,
                            duration_ticks=duration_ticks,
                            midi_pitch=midi_pitch,
                            velocity=int(velocity),
                            articulation_id=articulation,
                            string_num=note.string,
                            is_let_ring=is_let_ring,
                            tremolo_value=tremolo_value,
                            stroke=stroke_dir,
                        )
                        info.events.append(evt)
                    voice_tick += duration_ticks
            # Advance current_tick by the measure's total duration
            # (sum of beats in first voice)
            measure_start = current_tick
            if measure.voices and measure.voices[0].beats:
                measure_ticks = sum(
                    _beat_duration_ticks(b, ticks_per_beat)
                    for b in measure.voices[0].beats
                )
                current_tick += measure_ticks
            else:
                # Fallback: use time signature
                ts = measure.timeSignature
                current_tick += ticks_per_beat * ts.numerator * 4 // ts.denominator.value
            info.bar_bounds.append((measure_start, current_tick))
            # Per-measure key signature (転調対応)
            try:
                info.bar_keys.append(int(measure.keySignature.value[0]))
            except (AttributeError, TypeError, IndexError, ValueError):
                info.bar_keys.append(key_acc)

        tracks.append(info)

    return song, tracks


def _beat_duration_ticks(beat, ticks_per_beat: int) -> int:
    """Convert beat duration to MIDI ticks."""
    dur = beat.duration
    # guitarpro Duration.value: 1=whole, 2=half, 4=quarter, 8=eighth, 16=sixteenth, 32=32nd, 64=64th
    base = ticks_per_beat * 4 // dur.value
    if dur.isDotted:
        base = base * 3 // 2
    elif dur.isDoubleDotted:
        base = base * 7 // 4
    tuplet = dur.tuplet
    if tuplet and tuplet.enters != tuplet.times:
        base = base * tuplet.times // tuplet.enters
    return max(1, base)


def _note_to_midi(song, track, note) -> int:
    """Calculate MIDI pitch from fret + tuning."""
    # GuitarString.value is the open tuning MIDI note
    strings = track.strings
    string_idx = note.string - 1  # 1-based → 0-based
    if 0 <= string_idx < len(strings):
        open_note = strings[string_idx].value
        fret = note.value
        return open_note + fret
    return 60  # fallback
