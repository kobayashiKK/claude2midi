"""
claude2midi MCP server — lets Claude Desktop (Pro plan, no API key) write
piano phrases that become MIDI files for Logic Pro.

Claude Desktop starts this over stdio:
    .venv/bin/python -m mcp_server

Tools
  get_piano_writing_guide  — format + arranging rules (call once per chat)
  render_piano_phrase      — validate, humanise, save .mid/.json, report problems
  list_recent_phrases      — what was made recently
  load_phrase              — fetch an earlier phrase's JSON to revise it
  read_guitar_pro          — overview / bar-by-bar excerpt of a Guitar Pro file
  get_selected_song_context — the Guitar Pro excerpt the user selected in the claude2midi app
"""
import json
from typing import Literal

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer

from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi
from core.gp_export import GPExportError, list_tracks, write_phrase
from core.gp_import import GPImportError, load_gp, overview, build_context
from core.phrase_library import (save_phrase, load_phrase as _load, list_phrases, library_dir,
                                 load_gp_selection)
from core.phrase_parser import parse_phrase, PhraseParseError
from core.prompt_builder import WRITING_GUIDE
from core.theory_check import check_phrase

INSTRUCTIONS = """\
claude2midi turns piano phrases you write into MIDI files the user drags into Logic Pro.
When the user describes a piano phrase: call get_piano_writing_guide once in the conversation, make sure
you know BPM, time signature and number of bars (they must match the user's Logic project — ask if missing;
you may choose the key), then call render_piano_phrase. Reply to the user in their language.
If the result lists errors or warnings, fix the phrase and call render_piano_phrase again before replying.
For revisions, edit the previous phrase and render it again under a new title.
If the user wants the piano to fit their Guitar Pro song: when they mention a selection made in the claude2midi
app (or give no file path), call get_selected_song_context; when they give a .gp file path, call read_guitar_pro
(first without bars to see sections/tracks, then with the bar range). Use the returned frame, write the piano
part to fit the excerpt, and pass gp_first_bar / song / gp_path to render_piano_phrase so the user knows where to drop it.
If the user wants the phrase written into their Guitar Pro score, call write_phrase_to_guitar_pro (it needs a piano
track in the .gp file; the result is saved as a new file and the original is not changed).
"""


# ── input models (mirror core/schema.py) ──────────────────────────────

class MetaIn(BaseModel):
    bpm: float = Field(description="Tempo; must match the Logic project")
    time_signature: str = Field(description="e.g. '4/4', '6/8'")
    key: str = Field(description="'<tonic> <mode>' e.g. 'D minor', 'E phrygian dominant'")
    bars: int = Field(description="Number of bars")
    steps_per_beat: Literal[4, 6, 8] = Field(description="Grid steps per quarter note: 4=16ths, 6=16th triplets, 8=32nds")


class NoteIn(BaseModel):
    hand: Literal["R", "L"]
    pitch: str = Field(description="Scientific pitch, C4 = middle C (MIDI 60), e.g. 'F#3'")
    bar: int = Field(description="1-based bar")
    step: int = Field(description="0-based grid step within the bar")
    len: int = Field(description="Length in grid steps")
    vel: int = Field(description="MIDI velocity 1-127")


class PedalIn(BaseModel):
    bar: int
    step: int
    down: bool


class PhraseIn(BaseModel):
    plan: str = Field(description="Chord progression per bar, hand roles, voicing and dynamic arc — written before the notes")
    meta: MetaIn
    notes: list[NoteIn]
    pedal: list[PedalIn]


# ── tool logic (plain functions: unit-testable without MCP) ───────────

def render(title: str, phrase: dict, humanize: bool = True, seed: int = 0,
           chord_roll: bool = False, split_hands: bool = False,
           gp_first_bar: int | None = None, song: str | None = None, gp_path: str | None = None) -> str:
    try:
        doc, issues = parse_phrase(phrase)
    except PhraseParseError as e:
        return f"ERROR: the phrase could not be read: {e}\nFix it and call render_piano_phrase again."
    if not doc.notes:
        return "ERROR: the phrase has no valid notes. Fix it and call render_piano_phrase again."

    findings = check_phrase(doc)
    cfg = HumanizeConfig(seed=seed, chord_roll=chord_roll) if humanize else None
    if gp_first_bar and not gp_path:
        sel = load_gp_selection()           # the excerpt usually came from the app's selection
        if sel and int(sel.get("first_bar", 0)) <= gp_first_bar <= int(sel.get("last_bar", 0)):
            gp_path = sel.get("path")
    source = {k: v for k, v in (("song", song), ("gp_first_bar", gp_first_bar), ("gp_path", gp_path)) if v}
    saved = save_phrase(doc, generate_midi(doc, humanize=cfg, split_hands=split_hands), title,
                        source=source or None)

    lines = [
        f"Saved '{title}' as {saved.name}",
        f"  MIDI: {saved.mid_path}",
        f"  {len(doc.notes)} notes, {doc.meta.bars} bars, {doc.meta.time_sig_num}/{doc.meta.time_sig_den}, "
        f"{doc.meta.bpm:g} BPM, {doc.meta.key}",
        "  If the claude2midi app is open it shows the phrase; otherwise the user can drag the .mid from Finder into Logic.",
    ]
    if gp_first_bar:
        lines.append(f"  Tell the user to drop it at bar {gp_first_bar} in Logic (aligned with the Guitar Pro excerpt).")
    problems = [f"- [{i.level}] {i.message}" for i in issues] + \
               [f"- [{f.level}] {f.message}" for f in findings if f.level != "info"]
    infos = [f"- [info] {f.message}" for f in findings if f.level == "info"]
    if problems:
        lines += ["", "Problems (fix these and render again unless they are intentional):", *problems]
    if infos:
        lines += ["", "Notes (fine if intentional):", *infos]
    if not problems:
        lines += ["", "No problems found."]
    return "\n".join(lines)


def recent(limit: int = 10) -> str:
    items = list_phrases(limit=limit)
    if not items:
        return f"No phrases yet in {library_dir()}."
    rows = []
    for p in items:
        m = p.doc.meta
        rows.append(f"- {p.name}: '{p.title}' — {m.bars} bars, {m.bpm:g} BPM, {m.key}")
    return "\n".join(rows)


def load(name: str) -> str:
    try:
        saved = _load(name)
    except (FileNotFoundError, OSError, ValueError, KeyError):
        return f"ERROR: no phrase named {name!r}. Use list_recent_phrases to see names."
    return json.dumps({"title": saved.title, "phrase": saved.doc.to_dict()}, ensure_ascii=False)


def _context_reply(path: str, first_bar: int, last_bar: int, tracks: list[int] | None) -> str:
    song = load_gp(path)
    ctx = build_context(song, first_bar, last_bar, tracks)
    sig = f"{ctx.time_sig[0]}/{ctx.time_sig[1]}" if ctx.time_sig else "mixed (split the range)"
    lines = [ctx.text, "",
             "## Suggested frame for render_piano_phrase",
             f"bpm {ctx.bpm:g}, time_signature {sig}, key {ctx.key}, bars {ctx.last_bar - ctx.first_bar + 1}, "
             f"steps_per_beat 4 (or {ctx.steps_per_beat} if the piano needs the excerpt's finer grid); "
             f"gp_first_bar {ctx.first_bar}, song {song.title!r}, gp_path {path!r}"]
    if ctx.warnings:
        lines += ["", "Warnings:"] + [f"- {w}" for w in ctx.warnings]
    return "\n".join(lines)


def read_gp(path: str, first_bar: int | None = None, last_bar: int | None = None,
            tracks: list[int] | None = None, section: str | None = None) -> str:
    try:
        if first_bar is None and section is None:
            return overview(load_gp(path)) + ("\n\nCall again with first_bar/last_bar (or section) and the "
                                              "relevant tracks to get the bar-by-bar excerpt.")
        if section is not None:
            song = load_gp(path)
            matches = [(f, l) for name, f, l in song.sections() if name.lower() == section.strip().lower()]
            if not matches:
                return f"ERROR: no section named {section!r}.\n\n" + overview(song)
            first_bar, last_bar = matches[0]
            note = (f"(section {section!r} occurs {len(matches)} times; using the first, bars "
                    f"{first_bar}–{last_bar}. Others: " + ", ".join(f"{f}–{l}" for f, l in matches[1:]) + ")\n\n"
                    if len(matches) > 1 else "")
            return note + _context_reply(path, first_bar, last_bar, tracks)
        return _context_reply(path, first_bar, last_bar if last_bar is not None else first_bar, tracks)
    except GPImportError as e:
        return f"ERROR: {e}"


def write_to_gp(name: str, gp_path: str, track: int | None = None, first_bar: int | None = None) -> str:
    try:
        saved = _load(name)
    except (FileNotFoundError, OSError, ValueError, KeyError):
        return f"ERROR: no saved phrase named {name!r}. Use list_recent_phrases."
    try:
        tracks = list_tracks(gp_path)
        if track is None:
            pianos = [t.index for t in tracks if t.is_keyboard]
            if not pianos:
                return ("ERROR: the file has no piano track. Ask the user to add a piano track in Guitar Pro, "
                        "save, and try again. Tracks: " + ", ".join(f"[{t.index}] {t.name}" for t in tracks))
            track = pianos[0]
        bar = first_bar or (saved.source or {}).get("gp_first_bar") or 1
        res = write_phrase(saved.doc, gp_path, track, int(bar))
    except GPExportError as e:
        return f"ERROR: {e}"
    lines = [f"Wrote {res.notes_written} notes into track [{track}] {tracks[track].name}, GP bars "
             f"{res.first_bar}–{res.last_bar}.", f"Saved as {res.path} (the original file is unchanged)."]
    lines += [f"- {w}" for w in res.warnings]
    return "\n".join(lines)


def selected_context() -> str:
    sel = load_gp_selection()
    if sel is None:
        return ("ERROR: nothing is selected. Ask the user to open the Guitar Pro file in the claude2midi app "
                "(「GPファイルを開く」), choose bars and tracks and press 「Claude に渡す」 — or give the file path.")
    try:
        return _context_reply(sel["path"], int(sel["first_bar"]), int(sel["last_bar"]), sel.get("tracks") or None)
    except (GPImportError, KeyError, ValueError) as e:
        return f"ERROR: {e}"


# ── MCP wiring ────────────────────────────────────────────────────────

server = MCPServer("claude2midi", instructions=INSTRUCTIONS)


@server.tool(structured_output=False)
def get_piano_writing_guide() -> str:
    """Return the phrase format and piano arranging rules for render_piano_phrase. Call once per conversation before writing the first phrase."""
    return WRITING_GUIDE


@server.tool(structured_output=False)
def render_piano_phrase(title: str, phrase: PhraseIn, humanize: bool = True, seed: int = 0,
                        chord_roll: bool = False, split_hands: bool = False,
                        gp_first_bar: int | None = None, song: str | None = None,
                        gp_path: str | None = None) -> str:
    """Validate a piano phrase, humanise it and save it as a MIDI file for Logic Pro.

    Write notes on the exact grid (bar 1-based, step 0-based, len in steps, C4 = MIDI 60);
    humanisation is applied here. Returns the saved file and any problems found — fix
    problems and call again. title: short descriptive name (any language).
    humanize: add subtle timing/velocity variation. seed: change for a different humanisation.
    chord_roll: roll chords low→high. split_hands: separate RH/LH tracks.
    gp_first_bar / song / gp_path: when written for a Guitar Pro excerpt, its first bar, song title
    and file (the app then tells the user which Logic bar to drop it on and can write it into the .gp).
    """
    return render(title, phrase.model_dump(), humanize, seed, chord_roll, split_hands, gp_first_bar, song,
                  gp_path)


@server.tool(structured_output=False)
def write_phrase_to_guitar_pro(name: str, gp_path: str, track: int | None = None,
                               first_bar: int | None = None) -> str:
    """Write a saved phrase into a piano track of a Guitar Pro 7/8 (.gp) file, saved as a new file
    '<name>_claude2midi.gp' next to it (the original is not changed). Use when the user asks to put
    the phrase into their Guitar Pro score. name: from list_recent_phrases / render_piano_phrase.
    track: index of the piano track (omit to use the first piano track; the user must add one in
    Guitar Pro first). first_bar: GP bar for phrase bar 1 (omit to use the phrase's gp_first_bar)."""
    return write_to_gp(name, gp_path, track, first_bar)


@server.tool(structured_output=False)
def list_recent_phrases(limit: int = 10) -> str:
    """List recently rendered phrases (newest first) with their names."""
    return recent(limit)


@server.tool(structured_output=False)
def load_phrase(name: str) -> str:
    """Return the JSON of an earlier phrase (by name from list_recent_phrases) so it can be revised."""
    return load(name)


@server.tool(structured_output=False)
def read_guitar_pro(path: str, first_bar: int | None = None, last_bar: int | None = None,
                    tracks: list[int] | None = None, section: str | None = None) -> str:
    """Read a Guitar Pro file (.gp/.gpx/.gp5/...) so a piano part can be written to fit it.

    Without first_bar/section: overview (sections with bar ranges, tracks, tempo, key).
    With first_bar..last_bar (max 32 bars) or a section name: bar-by-bar notes of the chosen
    tracks (indexes from the overview; default all), a harmony guess and a suggested frame.
    path may start with ~.
    """
    return read_gp(path, first_bar, last_bar, tracks, section)


@server.tool(structured_output=False)
def get_selected_song_context() -> str:
    """Return the Guitar Pro excerpt (file, bars, tracks) the user selected in the claude2midi app, bar by bar, with a suggested frame."""
    return selected_context()


def main():
    server.run("stdio")


if __name__ == "__main__":
    main()
