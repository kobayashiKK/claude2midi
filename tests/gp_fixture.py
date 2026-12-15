"""Build tiny synthetic Guitar Pro 7 (.gp = ZIP + Content/score.gpif) files for tests.

Only the elements the parsers read are written. No real song data lives in the repo.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

# beat = (pitches, note_value); pitches = () for a rest; note_value = "Quarter" / "Eighth" / "Half" / "Whole"
Beat = tuple[tuple[int, ...], str]


def make_gp7(path: Path, tracks: dict[str, list[list[Beat]]], *,
             meters: list[str] | None = None, sections: dict[int, str] | None = None,
             tempo: float = 140.0, key_acc: int = -1, key_mode: str = "Minor",
             title: str = "Test Song", instrument: str = "Electric Guitar",
             empty_piano: int | None = None) -> Path:
    """``empty_piano``: insert an empty grand-staff piano track at this track index (like adding one in GP)."""
    n_bars = len(next(iter(tracks.values())))
    meters = meters or ["4/4"] * n_bars
    sections = sections or {}

    rhythms: dict[str, int] = {}
    notes_xml, beats_xml, voices_xml, bars_xml = [], [], [], []
    bar_ids_per_master: list[list[str]] = [[] for _ in range(n_bars)]
    tracks_xml = []
    nid = bid = vid = barid = 0

    items = list(tracks.items())
    if empty_piano is not None:
        items.insert(empty_piano, ("Acoustic Piano", None))
    for t_index, (name, bars) in enumerate(items):
        if bars is None:   # empty piano: two staves, bars with no voices
            tracks_xml.append(
                f'<Track id="{t_index}"><Name>{name}</Name><InstrumentSet><Name>Acoustic Piano</Name>'
                f'<Type>acousticPiano</Type></InstrumentSet><Transpose><Chromatic>0</Chromatic>'
                f'<Octave>0</Octave></Transpose><Staves><Staff/><Staff/></Staves></Track>')
            for b_index in range(n_bars):
                for clef in ("G2", "F4"):
                    bars_xml.append(f'<Bar id="{barid}"><Clef>{clef}</Clef><Voices>-1 -1 -1 -1</Voices></Bar>')
                    bar_ids_per_master[b_index].append(str(barid))
                    barid += 1
            continue
        tracks_xml.append(
            f'<Track id="{t_index}"><Name>{escape(name)}</Name>'
            f'<InstrumentSet><Name>{escape(instrument)}</Name></InstrumentSet>'
            f'<MidiConnection><PrimaryChannel>{t_index}</PrimaryChannel></MidiConnection></Track>')
        for b_index, beats in enumerate(bars):
            beat_ids = []
            for pitches, value in beats:
                rid = rhythms.setdefault(value, len(rhythms))
                note_ids = []
                for p in pitches:
                    notes_xml.append(
                        f'<Note id="{nid}"><Properties>'
                        f'<Property name="Midi"><Number>{p}</Number></Property>'
                        f'</Properties></Note>')
                    note_ids.append(str(nid))
                    nid += 1
                notes_el = f"<Notes>{' '.join(note_ids)}</Notes>" if note_ids else ""
                beats_xml.append(f'<Beat id="{bid}"><Rhythm ref="{rid}"/>{notes_el}</Beat>')
                beat_ids.append(str(bid))
                bid += 1
            voices_xml.append(f'<Voice id="{vid}"><Beats>{" ".join(beat_ids)}</Beats></Voice>')
            bars_xml.append(f'<Bar id="{barid}"><Clef>G2</Clef><Voices>{vid} -1 -1 -1</Voices></Bar>')
            bar_ids_per_master[b_index].append(str(barid))
            vid += 1
            barid += 1

    masters = []
    for i in range(n_bars):
        key = (f"<Key><AccidentalCount>{key_acc}</AccidentalCount><Mode>{key_mode}</Mode></Key>"
               if i == 0 else "")
        sec = (f"<Section><Letter/><Text>{escape(sections[i + 1])}</Text></Section>"
               if i + 1 in sections else "")
        masters.append(f"<MasterBar>{key}<Time>{meters[i]}</Time>{sec}"
                       f"<Bars>{' '.join(bar_ids_per_master[i])}</Bars></MasterBar>")

    rhythms_xml = "".join(f'<Rhythm id="{rid}"><NoteValue>{v}</NoteValue></Rhythm>'
                          for v, rid in rhythms.items())
    gpif = (
        '<?xml version="1.0" encoding="utf-8"?><GPIF>'
        f"<Score><Title>{escape(title)}</Title></Score>"
        "<MasterTrack><Automations><Automation><Type>Tempo</Type><Bar>0</Bar>"
        f"<Value>{tempo:g} 2</Value></Automation></Automations></MasterTrack>"
        f"<Tracks>{''.join(tracks_xml)}</Tracks>"
        f"<MasterBars>{''.join(masters)}</MasterBars>"
        f"<Bars>{''.join(bars_xml)}</Bars>"
        f"<Voices>{''.join(voices_xml)}</Voices>"
        f"<Beats>{''.join(beats_xml)}</Beats>"
        f"<Notes>{''.join(notes_xml)}</Notes>"
        f"<Rhythms>{rhythms_xml}</Rhythms>"
        "</GPIF>")
    path = Path(path)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Content/score.gpif", gpif)
    return path


def power_chord_bar(root: int) -> list[Beat]:
    """Eight 8th-note power chords (root + fifth)."""
    return [((root, root + 7), "Eighth")] * 8


def demo_song(path: Path, empty_piano: int | None = None) -> Path:
    """8 bars of D minor: Intro (1–4) / Chorus (5–8). Rhythm L == Rhythm R; bars repeat."""
    riff = [power_chord_bar(38), power_chord_bar(34), power_chord_bar(41), power_chord_bar(36)]
    bars = riff + riff
    lead = [[((74,), "Half"), ((77,), "Half")], [((76,), "Whole")],
            [((), "Whole")], [((72,), "Quarter"), ((), "Quarter"), ((74,), "Half")]] * 2
    return make_gp7(path, {"Rhythm L": bars, "Rhythm R": bars, "Lead": lead},
                    sections={1: "Intro", 5: "Chorus"}, empty_piano=empty_piano)
