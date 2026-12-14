"""
Prompt construction for phrase generation and refinement.

The system prompt is frozen text (no timestamps / per-request values) so it
stays byte-identical across requests; everything request-specific goes into
the user message.
"""
import json
from dataclasses import dataclass, field

from .phrase_model import PhraseDocument, PhraseMeta

# Shared by the API path (SYSTEM_PROMPT) and the MCP path (get_piano_writing_guide tool).
WRITING_GUIDE = """\
## Phrase format
- `plan` comes first: in the user's language, briefly state the chord progression (per bar), the right-hand
  and left-hand roles, the voicing approach and the dynamic arc. Then write the notes so they follow the plan.
- `meta`: echo the frame you were given exactly (bpm, time_signature, key, bars, steps_per_beat).
- `notes`: every note as {hand, pitch, bar, step, len, vel}.
  - `bar` is 1-based. `step` is the 0-based grid position inside the bar. `len` is the length in grid steps
    and may cross bar lines, but no note may end after the last bar.
  - Grid: `steps_per_beat` steps per quarter note (4 = 16th notes, 6 = 16th triplets, 8 = 32nd notes).
    A bar has time_signature_numerator × steps_per_beat × 4 / time_signature_denominator steps
    (4/4 with steps_per_beat 4 → 16 steps, 6/8 → 12 steps, 3/4 → 12 steps).
  - `pitch` uses scientific pitch notation: C4 is middle C (MIDI 60). Use sharps or flats as the key suggests.
  - `vel` is MIDI velocity: pp ≈ 30, p ≈ 45, mp ≈ 60, mf ≈ 75, f ≈ 95, ff ≈ 112.
- `pedal`: sustain pedal events {bar, step, down}. To re-pedal on a chord change, write an up and a down at the
  same position (the app spaces them correctly). Leave the pedal up where the texture must stay dry.

## Writing rules
- Write on the grid. Do not imitate human timing or velocity jitter — the app humanises afterwards.
  Do shape velocities musically (phrase arcs, melody above accompaniment, accents on structural beats).
- Playability: each hand spans at most a 10th at any one onset and plays at most 5 notes at once.
  Stay inside the piano range A0–C8.
- Register: keep left-hand close voicings (3rds, 2nds) above about C3 to avoid mud; below that prefer
  octaves, 5ths and 10ths. Keep the melody clearly above the accompaniment.
- Voice-lead between chords (common tones held, smallest motion) unless the user asks for jumps.
- Honour the requested density, rhythm feel and texture literally (e.g. "16分のアルペジオ" means 16th-note
  arpeggios throughout). When the user names a genre or artist, capture the idiom (harmony, rhythm, register)
  without quoting existing melodies.
- If the user says the piano sits in a dense band mix (heavy guitars, bass, drums), avoid the bass register
  in the left hand and favour mid-high registers and clear rhythmic figures.
- When you are given a Guitar Pro excerpt (song context), piano bar 1 = the first excerpt bar and the piano part
  must fit that music bar by bar:
  - Follow the actual harmony. The "harmony guess" lines are hints; trust the bass and guitar notes over them.
    Riffs often pedal on the root (palm-muted chugs) — imply the chords the melody/bass outline, or use the
    key's minor/modal colour over the pedal.
  - Lock to the rhythm section: place accents and chord changes on the riff's accents (non-palm-muted hits,
    bass movement), or choose a deliberate contrast (long tones / slow arpeggios over fast riffs) — say which in
    the plan.
  - Stay out of the guitars' and bass's register: keep the piano mostly above the guitar chords (roughly C4–C7),
    and use the left hand for octaves an octave or two above the bass at most. Never thicken the low end.
  - Use the excerpt's tempo, time signature and key unless the user says otherwise.
- Fill exactly the requested number of bars. The phrase should feel complete; if the user asks for a loop,
  make the last bar lead smoothly back to the first.
"""

SYSTEM_PROMPT = (
    "You are a professional pianist and arranger writing piano parts that a producer will drop into Logic Pro.\n"
    "You receive a description of the phrase the user wants (usually in Japanese) plus a fixed musical frame\n"
    "(tempo, time signature, key, number of bars, grid). You answer with one JSON document matching the schema.\n\n"
    + WRITING_GUIDE
)

VARIATION_HINTS = [
    "",
    "This is variation 2: take a clearly different approach from the most obvious one "
    "(e.g. a different voicing, register or rhythmic figure) while keeping the brief.",
    "This is variation 3: take a bolder approach (e.g. reharmonisation with borrowed or "
    "modal chords, or a contrasting texture) while keeping the brief.",
]


@dataclass
class GenerationRequest:
    description: str                  # the user's natural-language brief
    meta: PhraseMeta = field(default_factory=PhraseMeta)
    variation: int = 0                # 0-based index when generating alternatives
    context: str = ""                 # optional: other parts of the song (P5)


@dataclass
class RefineRequest:
    previous: PhraseDocument
    instruction: str                  # e.g. "3〜4小節目をもっと切なく"
    first_bar: int | None = None      # restrict changes to these bars (inclusive)
    last_bar: int | None = None
    original_description: str = ""


def format_frame(meta: PhraseMeta) -> str:
    grid = {4: "16th notes", 6: "16th-note triplets", 8: "32nd notes"}.get(meta.steps_per_beat, "?")
    return (
        f"- bpm: {meta.bpm:g}\n"
        f"- time_signature: {meta.time_sig_num}/{meta.time_sig_den}\n"
        f"- key: {meta.key}\n"
        f"- bars: {meta.bars}\n"
        f"- steps_per_beat: {meta.steps_per_beat} ({grid}; {meta.steps_per_bar} steps per bar)"
    )


def build_generation_messages(req: GenerationRequest) -> list[dict]:
    parts = [
        "## Frame (fixed — use exactly)",
        format_frame(req.meta),
    ]
    if req.context.strip():
        parts += ["", "## Other parts of the song (fit the piano around these)", req.context.strip()]
    parts += ["", "## Phrase brief", req.description.strip()]
    hint = VARIATION_HINTS[req.variation] if 0 <= req.variation < len(VARIATION_HINTS) else (
        f"This is variation {req.variation + 1}: make it distinct from the obvious approach.")
    if hint:
        parts += ["", hint]
    return [{"role": "user", "content": "\n".join(parts)}]


def build_refine_messages(req: RefineRequest) -> list[dict]:
    meta = req.previous.meta
    if req.first_bar is not None:
        last = req.last_bar or req.first_bar
        scope = (f"Change ONLY bars {req.first_bar}–{last}. Copy every note and pedal event of the other "
                 f"bars unchanged, and make the edited bars connect smoothly to their neighbours.")
    else:
        scope = "You may change any bar, but keep what the instruction does not ask to change."
    parts = [
        "## Frame (fixed — use exactly)",
        format_frame(meta),
    ]
    if req.original_description.strip():
        parts += ["", "## Original brief", req.original_description.strip()]
    parts += [
        "",
        "## Current phrase",
        json.dumps(req.previous.to_dict(), ensure_ascii=False),
        "",
        "## Revision request",
        req.instruction.strip(),
        "",
        scope,
        "Return the complete revised phrase (all bars), with `plan` describing what you changed.",
    ]
    return [{"role": "user", "content": "\n".join(parts)}]
