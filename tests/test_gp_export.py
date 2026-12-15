"""Writing a phrase into a Guitar Pro piano track (round-trip through our own GP reader)."""
import json
from pathlib import Path

import pytest

from core.gp_export import GPExportError, list_tracks, spell, write_phrase
from core.gp_import import load_gp
from core.phrase_model import PhraseDocument, PhraseMeta, PhraseNote
from core.phrase_parser import parse_phrase
from tests.gp_fixture import demo_song

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())
BAR = 3840


@pytest.fixture
def song(tmp_path):
    return demo_song(tmp_path / "song.gp", empty_piano=0)


@pytest.fixture
def doc():
    d, _ = parse_phrase(FIXTURE)
    return d


def expected_events(doc: PhraseDocument, first_bar: int):
    tps = 960 // doc.meta.steps_per_beat
    off = (first_bar - 1) * BAR
    return sorted((off + ((n.bar - 1) * doc.meta.steps_per_bar + n.step) * tps, n.pitch, n.length * tps)
                  for n in doc.notes)


def events(track):
    return sorted((e.tick, e.midi_pitch, e.duration_ticks) for e in track.events)


def test_list_tracks(song):
    tracks = list_tracks(song)
    assert [(t.name, t.staff_count, t.is_keyboard) for t in tracks] == [
        ("Acoustic Piano", 2, True), ("Rhythm L", 1, False), ("Rhythm R", 1, False), ("Lead", 1, False)]


def test_reader_handles_grand_staff_before_other_tracks(song, tmp_path):
    plain = load_gp(demo_song(tmp_path / "plain.gp"))
    with_piano = load_gp(song)
    assert [t.name for t in with_piano.tracks][1:] == [t.name for t in plain.tracks]
    for a, b in zip(with_piano.tracks[1:], plain.tracks):
        assert events(a) == events(b)


def test_write_roundtrip(song, doc):
    original = song.read_bytes()
    before = load_gp(song)
    res = write_phrase(doc, song, track_index=0, first_bar=5)
    assert res.path.name == "song_claude2midi.gp" and (res.first_bar, res.last_bar) == (5, 8)
    assert res.notes_written == len(doc.notes)
    assert any("ペダル" in w for w in res.warnings)
    assert song.read_bytes() == original                       # original untouched

    after = load_gp(res.path)
    assert events(after.tracks[0]) == expected_events(doc, 5)   # ties across bar lines merge back
    for a, b in zip(after.tracks[1:], before.tracks[1:]):
        assert events(a) == events(b)                           # other tracks unchanged
    assert after.sections() == before.sections() and after.bpm_at(1) == before.bpm_at(1)


def test_hands_go_to_their_staff(song, doc):
    import xml.etree.ElementTree as ET
    import zipfile
    res = write_phrase(doc, song, 0, 1)
    root = ET.fromstring(zipfile.ZipFile(res.path).read("Content/score.gpif"))
    bars = {b.get("id"): b for b in root.findall("Bars/Bar")}
    voices = {v.get("id"): v for v in root.findall("Voices/Voice")}
    beats = {b.get("id"): b for b in root.findall("Beats/Beat")}
    notes = {n.get("id"): n for n in root.findall("Notes/Note")}
    mb = root.findall("MasterBars/MasterBar")[0]
    treble, bass = (bars[i] for i in mb.findtext("Bars").split()[:2])

    def pitches(bar):
        out = set()
        for vid in bar.findtext("Voices").split():
            if vid == "-1":
                continue
            for bid in voices[vid].findtext("Beats").split():
                for nid in (beats[bid].findtext("Notes") or "").split():
                    out.add(int(notes[nid].find("Properties/Property[@name='Midi']/Number").text))
        return out
    rh = {n.pitch for n in doc.notes if n.hand == "R" and n.bar == 1}
    lh = {n.pitch for n in doc.notes if n.hand == "L" and n.bar == 1}
    assert pitches(treble) == rh and pitches(bass) == lh
    assert treble.findtext("Clef") == "G2" and bass.findtext("Clef") == "F4"


def test_polyphony_uses_voices_then_falls_back(song):
    meta = PhraseMeta(bpm=140, key="D minor", bars=2)
    # held whole note + moving quarters (2 voices) in bar 1;
    # bar 2: five staggered overlapping notes → more than 4 voices → tied single voice
    notes = [PhraseNote("R", 74, 1, 0, 16, 90)] + [PhraseNote("R", 62 + i, 1, i * 4, 4, 70) for i in range(4)]
    notes += [PhraseNote("R", 60 + i * 2, 2, i, 16 - i, 80) for i in range(5)]
    doc = PhraseDocument(meta=meta, notes=notes)
    res = write_phrase(doc, song, 0, 3)
    assert res.split_bars == [4]
    assert events(load_gp(res.path).tracks[0]) == expected_events(doc, 3)


def test_errors(song, doc, tmp_path):
    with pytest.raises(GPExportError, match="ピアノ"):
        write_phrase(doc, song, 1, 1)                     # guitar track
    with pytest.raises(GPExportError, match="範囲"):
        write_phrase(doc, song, 0, 6)                     # 4 bars from bar 6 > 8 bars
    with pytest.raises(GPExportError):
        write_phrase(doc, song, 9, 1)
    with pytest.raises(GPExportError, match="上書き"):
        write_phrase(doc, song, 0, 1, out_path=song)
    other = PhraseDocument(meta=PhraseMeta(time_sig_num=3, bars=1), notes=[PhraseNote("R", 60, 1, 0, 4, 80)])
    with pytest.raises(GPExportError, match="拍子"):
        write_phrase(other, song, 0, 1)
    legacy = tmp_path / "old.gp5"
    legacy.write_bytes(b"FICHIER GUITAR PRO v5.00")
    with pytest.raises(GPExportError, match=".gp"):
        write_phrase(doc, legacy, 0, 1)


def test_spell():
    def names(a, l):
        return [v[1] + "." * v[2] + ("3" if v[3] else "") for v in spell(a, l)]
    assert names(0, 3840) == ["Whole"]
    assert names(0, 1440) == ["Quarter."]
    assert names(240, 720) == ["16th", "Eighth"]
    assert names(960, 1920) == ["Quarter", "Quarter"]
    assert names(160, 480) == ["16th3", "Eighth3"]


def _parsed(path):
    import xml.etree.ElementTree as ET
    import zipfile
    root = ET.fromstring(zipfile.ZipFile(path).read("Content/score.gpif"))
    return root


def test_strings_and_frets_like_guitar_pro(song):
    """Every note gets string+fret on the staff's nominal tuning; chord notes use distinct strings;
    a tied note keeps its string."""
    from core.gp_export import DEFAULT_TUNINGS
    meta = PhraseMeta(bars=2)
    notes = [PhraseNote("R", p, 1, 0, 4, 80) for p in (60, 64, 67, 72, 76, 79, 84)]     # 7-note chord
    notes += [PhraseNote("R", 74, 1, 8, 16, 80)]                                         # tied over the bar
    notes += [PhraseNote("L", p, 1, 0, 32, 70) for p in (26, 33, 38)]
    doc = PhraseDocument(meta=meta, notes=notes)
    res = write_phrase(doc, song, 0, 1)
    root = _parsed(res.path)

    def prop(n, name, child):
        return int(n.find(f"Properties/Property[@name='{name}']/{child}").text)
    notes_by_id = {n.get("id"): n for n in root.findall("Notes/Note")}
    beats = root.findall("Beats/Beat")
    bars = {b.get("id"): b for b in root.findall("Bars/Bar")}
    voices = {v.get("id"): v for v in root.findall("Voices/Voice")}
    beat_by_id = {b.get("id"): b for b in beats}
    masters = root.findall("MasterBars/MasterBar")
    tie_strings = {}
    for staff in (0, 1):
        tuning = DEFAULT_TUNINGS[staff]
        for mb in masters[:2]:
            bar = bars[mb.findtext("Bars").split()[staff]]
            for vid in bar.findtext("Voices").split():
                if vid == "-1":
                    continue
                for bid in voices[vid].findtext("Beats").split():
                    ns = [notes_by_id[i] for i in (beat_by_id[bid].findtext("Notes") or "").split()]
                    strings = [prop(n, "String", "String") for n in ns]
                    assert len(set(strings)) == len(strings)
                    for n, st in zip(ns, strings):
                        midi, fret = prop(n, "Midi", "Number"), prop(n, "Fret", "Fret")
                        assert tuning[st] + fret == midi and fret >= 0
                        tie = n.find("Tie")
                        if tie is not None and tie.get("destination") == "true":
                            assert tie_strings[(staff, midi)] == st
                        if tie is not None and tie.get("origin") == "true":
                            tie_strings[(staff, midi)] = st
    assert tie_strings                                                   # the 74 tie was checked
    # the 7-note chord did not fit on 6 strings → two voices in bar 1, all notes round-trip
    assert events(load_gp(res.path).tracks[0]) == expected_events(doc, 1)


def test_mcp_write_tool(song, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE2MIDI_DIR", str(tmp_path / "lib"))
    from core.phrase_library import list_phrases, save_gp_selection
    from mcp_server.server import render, write_to_gp
    save_gp_selection(str(song), 5, 8, [1])
    render("サビ", FIXTURE, gp_first_bar=5, song="Test Song")
    saved = list_phrases()[0]
    assert saved.source["gp_path"] == str(song)                 # picked up from the app's selection
    out = write_to_gp(saved.name, str(song))                    # first piano track, phrase's bar
    assert "GP bars 5–8" in out and "Acoustic Piano" in out
    assert events(load_gp(tmp_path / "song_claude2midi.gp").tracks[0]) == expected_events(saved.doc, 5)
    assert write_to_gp("nope", str(song)).startswith("ERROR")
    guitar_only = demo_song(tmp_path / "g.gp")
    assert "no piano track" in write_to_gp(saved.name, str(guitar_only))


def test_export_dialog(song, doc, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from ui.gp_export_dialog import GPExportDialog
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: 0)
    dlg = GPExportDialog(doc, "arp", str(song), 5)
    assert dlg.track.count() == 4 and dlg.track.currentData() == 0 and dlg.ok.isEnabled()
    assert not dlg.track.model().item(1).isEnabled()           # guitar tracks are not selectable
    dlg._write()
    assert dlg.result and dlg.result.path.exists() and (dlg.result.first_bar, dlg.result.last_bar) == (5, 8)
    app.processEvents()
