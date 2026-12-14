"""
On-disk phrase library shared by the MCP server (writer) and the GUI (reader).

Layout (default ~/Music/claude2midi, override with CLAUDE2MIDI_DIR):
    20261214-153012_cold-arpeggio.json   ← phrase JSON + metadata (source of truth)
    20261214-153012_cold-arpeggio.mid    ← rendered MIDI (convenience copy)

The GUI watches this folder; a new .json means "a new phrase arrived".
"""
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .phrase_model import PhraseDocument
from .phrase_parser import parse_phrase

ENV_DIR = "CLAUDE2MIDI_DIR"
FORMAT_VERSION = 1


def library_dir() -> Path:
    base = os.environ.get(ENV_DIR)
    path = Path(base).expanduser() if base else Path.home() / "Music" / "claude2midi"
    path.mkdir(parents=True, exist_ok=True)
    return path


def slugify(title: str) -> str:
    """Filesystem-safe name; keeps Japanese characters."""
    s = re.sub(r"[\\/:*?\"<>|\s]+", "-", title.strip())
    s = re.sub(r"-{2,}", "-", s).strip("-.")
    return s[:60] or "phrase"


@dataclass
class SavedPhrase:
    name: str            # file stem, used as the ID
    title: str
    created: str         # ISO timestamp
    json_path: Path
    mid_path: Path
    doc: PhraseDocument | None = None
    source: dict | None = None   # e.g. {"song": "my_song", "gp_first_bar": 17}


def save_phrase(doc: PhraseDocument, midi_bytes: bytes, title: str,
                directory: Path | None = None, now: datetime | None = None,
                source: dict | None = None) -> SavedPhrase:
    directory = directory or library_dir()
    now = now or datetime.now()
    stem = f"{now:%Y%m%d-%H%M%S}_{slugify(title)}"
    n = 2
    while (directory / f"{stem}.json").exists():
        stem = f"{now:%Y%m%d-%H%M%S}_{slugify(title)}-{n}"
        n += 1
    json_path, mid_path = directory / f"{stem}.json", directory / f"{stem}.mid"
    # Write the .mid first: the GUI reacts to the .json appearing.
    mid_path.write_bytes(midi_bytes)
    payload = {"format": FORMAT_VERSION, "title": title, "created": now.isoformat(timespec="seconds"),
               "phrase": doc.to_dict()}
    if source:
        payload["source"] = source
    tmp = json_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(json_path)   # atomic: watchers never see a half-written file
    return SavedPhrase(stem, title, payload["created"], json_path, mid_path, doc, source)


def load_phrase(name: str, directory: Path | None = None) -> SavedPhrase:
    directory = directory or library_dir()
    stem = Path(name).stem
    if Path(stem).name != stem or stem.startswith("."):
        raise FileNotFoundError(name)
    json_path = directory / f"{stem}.json"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    doc, _ = parse_phrase(payload["phrase"])
    return SavedPhrase(stem, payload.get("title", stem), payload.get("created", ""),
                       json_path, directory / f"{stem}.mid", doc, payload.get("source"))


def list_phrases(directory: Path | None = None, limit: int = 20) -> list[SavedPhrase]:
    directory = directory or library_dir()
    out: list[SavedPhrase] = []
    paths = [p for p in directory.glob("*.json") if not p.name.startswith(".")]
    for path in sorted(paths, reverse=True)[:limit]:
        try:
            out.append(load_phrase(path.stem, directory))
        except (OSError, ValueError, KeyError):
            continue
    return out


# ── Guitar Pro selection handed from the GUI to the MCP server ─────────

SELECTION_FILE = ".gp_selection.json"   # dot-file: never listed as a phrase


def save_gp_selection(path: str, first_bar: int, last_bar: int, tracks: list[int],
                      directory: Path | None = None) -> Path:
    directory = directory or library_dir()
    target = directory / SELECTION_FILE
    tmp = directory / (SELECTION_FILE + ".tmp")
    tmp.write_text(json.dumps({"path": path, "first_bar": first_bar, "last_bar": last_bar,
                               "tracks": tracks}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return target


def load_gp_selection(directory: Path | None = None) -> dict | None:
    target = (directory or library_dir()) / SELECTION_FILE
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and "path" in data else None
    except (OSError, ValueError):
        return None
