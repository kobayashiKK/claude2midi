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
"""
import json
from typing import Literal

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer

from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi
from core.phrase_library import save_phrase, load_phrase as _load, list_phrases, library_dir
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
           chord_roll: bool = False, split_hands: bool = False) -> str:
    try:
        doc, issues = parse_phrase(phrase)
    except PhraseParseError as e:
        return f"ERROR: the phrase could not be read: {e}\nFix it and call render_piano_phrase again."
    if not doc.notes:
        return "ERROR: the phrase has no valid notes. Fix it and call render_piano_phrase again."

    findings = check_phrase(doc)
    cfg = HumanizeConfig(seed=seed, chord_roll=chord_roll) if humanize else None
    saved = save_phrase(doc, generate_midi(doc, humanize=cfg, split_hands=split_hands), title)

    lines = [
        f"Saved '{title}' as {saved.name}",
        f"  MIDI: {saved.mid_path}",
        f"  {len(doc.notes)} notes, {doc.meta.bars} bars, {doc.meta.time_sig_num}/{doc.meta.time_sig_den}, "
        f"{doc.meta.bpm:g} BPM, {doc.meta.key}",
        "  If the claude2midi app is open it shows the phrase; otherwise the user can drag the .mid from Finder into Logic.",
    ]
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


# ── MCP wiring ────────────────────────────────────────────────────────

server = MCPServer("claude2midi", instructions=INSTRUCTIONS)


@server.tool(structured_output=False)
def get_piano_writing_guide() -> str:
    """Return the phrase format and piano arranging rules for render_piano_phrase. Call once per conversation before writing the first phrase."""
    return WRITING_GUIDE


@server.tool(structured_output=False)
def render_piano_phrase(title: str, phrase: PhraseIn, humanize: bool = True, seed: int = 0,
                        chord_roll: bool = False, split_hands: bool = False) -> str:
    """Validate a piano phrase, humanise it and save it as a MIDI file for Logic Pro.

    Write notes on the exact grid (bar 1-based, step 0-based, len in steps, C4 = MIDI 60);
    humanisation is applied here. Returns the saved file and any problems found — fix
    problems and call again. title: short descriptive name (any language).
    humanize: add subtle timing/velocity variation. seed: change for a different humanisation.
    chord_roll: roll chords low→high. split_hands: separate RH/LH tracks.
    """
    return render(title, phrase.model_dump(), humanize, seed, chord_roll, split_hands)


@server.tool(structured_output=False)
def list_recent_phrases(limit: int = 10) -> str:
    """List recently rendered phrases (newest first) with their names."""
    return recent(limit)


@server.tool(structured_output=False)
def load_phrase(name: str) -> str:
    """Return the JSON of an earlier phrase (by name from list_recent_phrases) so it can be revised."""
    return load(name)


def main():
    server.run("stdio")


if __name__ == "__main__":
    main()
