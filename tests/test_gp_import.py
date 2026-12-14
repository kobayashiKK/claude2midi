"""Guitar Pro import: parsing, context for Claude, MCP tools, CLI frame, GUI dialog."""
import asyncio
import json
import os
from collections import Counter
from pathlib import Path

import pytest

from core.gp_import import GPImportError, build_context, guess_chord, load_gp, overview
from core.phrase_library import ENV_DIR, load_gp_selection, load_phrase, list_phrases, save_gp_selection
from tests.gp_fixture import demo_song, make_gp7, power_chord_bar

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "dm_arpeggio_4bars.json").read_text())


@pytest.fixture(autouse=True)
def lib_dir(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_DIR, str(tmp_path / "lib"))
    return tmp_path / "lib"


@pytest.fixture
def gp_path(tmp_path):
    return demo_song(tmp_path / "demo.gp")


# ── core ──────────────────────────────────────────────────────────────

def test_load_gp_reads_meta(gp_path):
    song = load_gp(gp_path)
    assert song.title == "Test Song"
    assert len(song.bars) == 8
    assert song.key_name == "D minor"
    assert song.bpm_at(1) == 140
    assert song.sections() == [("Intro", 1, 4), ("Chorus", 5, 8)]
    assert [t.name for t in song.tracks] == ["Rhythm L", "Rhythm R", "Lead"]
    text = overview(song)
    assert "Chorus: bars 5–8" in text and "[2] Lead" in text


def test_load_gp_errors(tmp_path):
    with pytest.raises(GPImportError):
        load_gp(tmp_path / "missing.gp")
    bad = tmp_path / "bad.gp"
    bad.write_bytes(b"not a guitar pro file")
    with pytest.raises(GPImportError):
        load_gp(bad)


def test_context_excerpt(gp_path):
    song = load_gp(gp_path)
    ctx = build_context(song, 5, 8, None)
    assert (ctx.first_bar, ctx.last_bar, ctx.bpm, ctx.time_sig, ctx.key) == (5, 8, 140, (4, 4), "D minor")
    assert ctx.steps_per_beat == 4 and not ctx.warnings
    t = ctx.text
    assert "piano bar 1 = GP bar 5" in t
    assert "## Rhythm R (Electric Guitar)\n(identical to Rhythm L)" in t
    # flat key → flat spelling; 8th notes on the 16th grid
    assert "bar 2: Bb1+F2@0(2) Bb1+F2@2(2)" in t
    assert "bar 1: D5@0(8) F5@8(8)" in t and "bar 3: rest" in t
    assert "Harmony guess" in t and "bar 1: Dm" in t and "bar 2: Bb5" in t


def test_context_repeats_and_track_filter(gp_path):
    ctx = build_context(load_gp(gp_path), 1, 8, [2])
    assert "Rhythm L" not in ctx.text
    assert "bar 5: = bar 1" in ctx.text
    assert ctx.track_names == ["Lead"]


def test_context_invalid_range(gp_path):
    song = load_gp(gp_path)
    with pytest.raises(GPImportError):
        build_context(song, 0, 4, None)
    with pytest.raises(GPImportError):
        build_context(song, 7, 9, None)
    with pytest.raises(GPImportError):
        build_context(song, 3, 3, [2])   # Lead rests in bar 3


def test_context_mixed_meter(tmp_path):
    bars = [power_chord_bar(40), [((40, 47), "Half"), ((40,), "Half")], [((45,), "Quarter")] * 3]
    path = make_gp7(tmp_path / "m.gp", {"Gtr": bars}, meters=["4/4", "4/4", "3/4"], key_acc=1, key_mode="Major")
    ctx = build_context(load_gp(path), 1, 3, None)
    assert ctx.time_sig is None and ctx.key == "G major"
    assert any("拍子" in w or "meter" in w.lower() for w in ctx.warnings)


def test_guess_chord():
    assert guess_chord(Counter(), None) == "N.C."
    assert guess_chord(Counter({2: 3, 5: 2, 9: 3}), 2) == "Dm"
    assert guess_chord(Counter({0: 2, 4: 2, 7: 2}), 4) == "C/E"
    assert guess_chord(Counter({1: 2, 4: 2, 8: 2, 0: 1}), 0) == "C#m/C"   # slash even when names share a letter
    assert guess_chord(Counter({10: 4, 5: 4}), 10, flats=True) == "Bb5"


def test_gp_selection_roundtrip(gp_path):
    assert load_gp_selection() is None
    save_gp_selection(str(gp_path), 5, 8, [0, 2])
    sel = load_gp_selection()
    assert sel["path"] == str(gp_path) and (sel["first_bar"], sel["last_bar"], sel["tracks"]) == (5, 8, [0, 2])
    assert list_phrases() == []   # dotfile is not a phrase


# ── MCP ───────────────────────────────────────────────────────────────

def test_read_gp_overview_and_range(gp_path):
    from mcp_server.server import read_gp
    assert "Intro: bars 1–4" in read_gp(str(gp_path))
    out = read_gp(str(gp_path), 5, 8, [0, 2])
    assert "piano bar 1 = GP bar 5" in out
    assert "bpm 140, time_signature 4/4, key D minor, bars 4" in out and "gp_first_bar 5" in out
    assert read_gp(str(gp_path), 20, 24).startswith("ERROR")
    assert read_gp("/nope.gp").startswith("ERROR")


def test_read_gp_section(gp_path):
    from mcp_server.server import read_gp
    out = read_gp(str(gp_path), section="chorus")
    assert "GP bars 5–8" in out
    missing = read_gp(str(gp_path), section="Bridge")
    assert missing.startswith("ERROR") and "Chorus" in missing


def test_selected_context(gp_path):
    from mcp_server.server import selected_context
    assert selected_context().startswith("ERROR")
    save_gp_selection(str(gp_path), 1, 4, [2])
    out = selected_context()
    assert "piano bar 1 = GP bar 1" in out and "## Lead" in out and "Rhythm L" not in out


def test_render_records_gp_source(lib_dir):
    from mcp_server.server import render
    out = render("サビ", FIXTURE, gp_first_bar=49, song="Test Song")
    assert "49" in out
    saved = list_phrases()[0]
    assert saved.source == {"gp_first_bar": 49, "song": "Test Song"}
    assert load_phrase(saved.name).source == saved.source


def test_mcp_tool_call(gp_path):
    from mcp_server.server import server
    res = asyncio.run(server.call_tool("read_guitar_pro", {"path": str(gp_path), "section": "Intro",
                                                           "tracks": [0]}))
    text = "".join(c.text for c in res.content if getattr(c, "type", None) == "text")
    assert "GP bars 1–4" in text and "## Rhythm L" in text


# ── GUI ───────────────────────────────────────────────────────────────

def test_gp_dialog(gp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from ui.gp_context_dialog import GPContextDialog

    song = load_gp(gp_path)
    dlg = GPContextDialog(song)
    assert dlg.selected_tracks() == [0, 1, 2]
    dlg._pick_section(dlg.sections.item(1))           # Chorus
    assert (dlg.first.value(), dlg.last.value()) == (5, 8)
    dlg.tracks.item(1).setCheckState(dlg.tracks.item(1).checkState().__class__.Unchecked)
    dlg._update_preview()
    assert "piano bar 1 = GP bar 5" in dlg.preview.toPlainText()

    dlg._send()
    sel = load_gp_selection()
    assert (sel["first_bar"], sel["last_bar"], sel["tracks"]) == (5, 8, [0, 2])
    assert "5〜8小節" in dlg.request_text and "Chorus" in dlg.request_text
    assert QtWidgets.QApplication.clipboard().text() == dlg.request_text

    # reopening restores the previous selection
    again = GPContextDialog(song, sel)
    assert (again.first.value(), again.last.value(), again.selected_tracks()) == (5, 8, [0, 2])
    app.processEvents()
