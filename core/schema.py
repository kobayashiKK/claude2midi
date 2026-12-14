"""
JSON schema Claude must follow (passed as ``output_config.format``).

Structured outputs do not support numeric constraints (minimum/maximum) or
string patterns, so ranges are validated in ``phrase_parser`` instead.
Field order matters: ``plan`` comes first so Claude decides the harmony,
voicing strategy and dynamic arc *before* writing notes.
"""

PHRASE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "plan": {
            "type": "string",
            "description": "Harmonic plan, voicing strategy and dynamic arc, written before the notes.",
        },
        "meta": {
            "type": "object",
            "properties": {
                "bpm": {"type": "number"},
                "time_signature": {"type": "string", "description": "e.g. '4/4', '6/8'"},
                "key": {"type": "string", "description": "'<tonic> <mode>' e.g. 'D minor'"},
                "bars": {"type": "integer"},
                "steps_per_beat": {"type": "integer", "enum": [4, 6, 8]},
            },
            "required": ["bpm", "time_signature", "key", "bars", "steps_per_beat"],
            "additionalProperties": False,
        },
        "notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "hand": {"type": "string", "enum": ["R", "L"]},
                    "pitch": {"type": "string", "description": "Scientific pitch, C4 = middle C (MIDI 60). e.g. 'F#3', 'Bb5'"},
                    "bar": {"type": "integer", "description": "1-based bar number"},
                    "step": {"type": "integer", "description": "0-based grid step within the bar"},
                    "len": {"type": "integer", "description": "Length in grid steps"},
                    "vel": {"type": "integer", "description": "MIDI velocity 1-127"},
                },
                "required": ["hand", "pitch", "bar", "step", "len", "vel"],
                "additionalProperties": False,
            },
        },
        "pedal": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "bar": {"type": "integer"},
                    "step": {"type": "integer"},
                    "down": {"type": "boolean"},
                },
                "required": ["bar", "step", "down"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["plan", "meta", "notes", "pedal"],
    "additionalProperties": False,
}
