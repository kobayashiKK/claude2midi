"""
PhraseDocument → Standard MIDI File bytes.

Like GP2Logic, the result is returned as ``bytes`` (never written here):
the UI decides whether to drag it, save it, preview it or stream it.
"""
import io

import mido

from .phrase_model import PhraseDocument, TICKS_PER_BEAT
from .humanize import RenderedNote, HumanizeConfig, apply_humanize
from .theory_check import parse_key

CC_SUSTAIN = 64
RH_CHANNEL = 0
LH_CHANNEL = 1

# When the pedal is released and pressed again at the same grid position
# ("legato pedalling"), the re-press is delayed by this many ticks so the
# instrument actually sees the pedal come up.  60 ticks = a 32nd note.
REPEDAL_TICKS = 60

# Same-tick ordering: note-offs, then controllers, then note-ons.
_ORDER_NOTE_OFF, _ORDER_CC, _ORDER_NOTE_ON = 0, 1, 2


def render_notes(doc: PhraseDocument) -> list[RenderedNote]:
    meta = doc.meta
    return [
        RenderedNote(
            hand=n.hand,
            pitch=n.pitch,
            start=meta.grid_to_tick(n.bar, n.step),
            end=meta.grid_to_tick(n.bar, n.step) + n.length * meta.ticks_per_step,
            velocity=n.velocity,
            bar=n.bar,
            step=n.step,
        )
        for n in doc.notes
    ]


def render_pedal(doc: PhraseDocument) -> list[tuple[int, int]]:
    """→ [(tick, cc_value)] with legato re-pedal spacing and a final release."""
    meta = doc.meta
    events: list[tuple[int, int]] = []
    last_up_tick: int | None = None
    is_down = False
    for p in doc.pedal:   # parser sorts: up before down at the same position
        tick = min(meta.grid_to_tick(p.bar, p.step), meta.total_ticks)
        if p.down:
            if is_down:   # down while already down → implicit re-pedal
                events.append((tick, 0))
                last_up_tick = tick
            if last_up_tick == tick:
                tick += REPEDAL_TICKS
            events.append((tick, 127))
            is_down = True
        else:
            if not is_down:
                continue
            events.append((tick, 0))
            last_up_tick = tick
            is_down = False
    if is_down:
        events.append((meta.total_ticks, 0))
    return events


def resolve_overlaps(notes: list[RenderedNote], same_channel_for_hands: bool) -> list[RenderedNote]:
    """Same pitch on the same channel must not overlap, otherwise the first
    note-off would cut the second note.  Exact duplicates keep the louder one;
    overlapping notes are truncated at the next onset."""
    def chan(n: RenderedNote) -> int:
        return RH_CHANNEL if same_channel_for_hands or n.hand == "R" else LH_CHANNEL

    by_key: dict[tuple[int, int], list[RenderedNote]] = {}
    for n in notes:
        by_key.setdefault((chan(n), n.pitch), []).append(n)

    result: list[RenderedNote] = []
    for group in by_key.values():
        group.sort(key=lambda n: (n.start, -n.velocity))
        kept: list[RenderedNote] = []
        for n in group:
            if kept and kept[-1].start == n.start:
                continue   # duplicate onset — louder one already kept
            if kept and kept[-1].end > n.start:
                kept[-1].end = n.start
            kept.append(n)
        result.extend(k for k in kept if k.end > k.start)
    result.sort(key=lambda n: (n.start, n.pitch))
    return result


def adjust_velocities(notes: list[RenderedNote], offset: int = 0, scale: float = 1.0) -> list[RenderedNote]:
    """Widen/narrow the dynamic range around the phrase's mean velocity, then shift.

    scale 1.0 = unchanged, 0.5 = half the contrast, 1.5 = more contrast.
    Useful to match how hard a given piano instrument responds.
    """
    if not notes:
        return notes
    mean = sum(n.velocity for n in notes) / len(notes)
    for n in notes:
        n.velocity = max(1, min(127, round(mean + (n.velocity - mean) * scale + offset)))
    return notes


def _key_signature_name(key: str) -> str | None:
    info = parse_key(key)
    if info is None:
        return None
    tonic, mode, _ = info
    if mode not in ("major", "ionian", "minor", "aeolian"):
        return None
    sharps = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    name = sharps[tonic] + ("m" if mode in ("minor", "aeolian") else "")
    return name


def _to_track(events: list[tuple[int, int, mido.Message]], end_tick: int, name: str) -> mido.MidiTrack:
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("track_name", name=name, time=0))
    events.sort(key=lambda e: (e[0], e[1]))
    now = 0
    for tick, _, msg in events:
        track.append(msg.copy(time=tick - now))
        now = tick
    track.append(mido.MetaMessage("end_of_track", time=max(0, end_tick - now)))
    return track


def generate_midi(doc: PhraseDocument,
                  humanize: HumanizeConfig | None = None,
                  split_hands: bool = False,
                  include_tempo: bool = True,
                  velocity_offset: int = 0,
                  dynamics_scale: float = 1.0) -> bytes:
    """Build a type-1 MIDI file.

    split_hands=False → one "Piano" track (both hands ch1) — the usual case
                        for dropping onto a single Logic piano track.
    split_hands=True  → "Piano RH" (ch1) and "Piano LH" (ch2) tracks; the
                        sustain pedal is written to both.
    velocity_offset / dynamics_scale → see ``adjust_velocities``.
    """
    meta = doc.meta
    notes = render_notes(doc)
    if humanize is not None:
        notes = apply_humanize(notes, meta, humanize)
    if velocity_offset or dynamics_scale != 1.0:
        notes = adjust_velocities(notes, velocity_offset, dynamics_scale)
    notes = resolve_overlaps(notes, same_channel_for_hands=not split_hands)
    pedal = render_pedal(doc)

    end_tick = max([meta.total_ticks] + [n.end for n in notes] + [t for t, _ in pedal])

    mid = mido.MidiFile(type=1, ticks_per_beat=TICKS_PER_BEAT)

    conductor = mido.MidiTrack()
    conductor.append(mido.MetaMessage("track_name", name="claude2midi", time=0))
    if include_tempo:
        conductor.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(meta.bpm), time=0))
    conductor.append(mido.MetaMessage("time_signature", numerator=meta.time_sig_num,
                                      denominator=meta.time_sig_den, time=0))
    ks = _key_signature_name(meta.key)
    if ks:
        try:
            conductor.append(mido.MetaMessage("key_signature", key=ks, time=0))
        except (ValueError, KeyError):
            pass
    conductor.append(mido.MetaMessage("end_of_track", time=end_tick))
    mid.tracks.append(conductor)

    def note_events(sel: list[RenderedNote], ch_of) -> list:
        ev = []
        for n in sel:
            ch = ch_of(n)
            ev.append((n.start, _ORDER_NOTE_ON, mido.Message("note_on", channel=ch, note=n.pitch, velocity=n.velocity)))
            ev.append((n.end, _ORDER_NOTE_OFF, mido.Message("note_off", channel=ch, note=n.pitch, velocity=0)))
        return ev

    def pedal_events(ch: int) -> list:
        return [(t, _ORDER_CC, mido.Message("control_change", channel=ch, control=CC_SUSTAIN, value=v))
                for t, v in pedal]

    if split_hands:
        for hand, ch, name in (("R", RH_CHANNEL, "Piano RH"), ("L", LH_CHANNEL, "Piano LH")):
            sel = [n for n in notes if n.hand == hand]
            mid.tracks.append(_to_track(note_events(sel, lambda _n, c=ch: c) + pedal_events(ch), end_tick, name))
    else:
        mid.tracks.append(_to_track(note_events(notes, lambda _n: RH_CHANNEL) + pedal_events(RH_CHANNEL),
                                    end_tick, "Piano"))

    buf = io.BytesIO()
    mid.save(file=buf)
    return buf.getvalue()
