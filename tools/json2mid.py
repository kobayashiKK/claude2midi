"""
フレーズ JSON → .mid 変換（P1 の動作確認用 CLI）。

    python -m tools.json2mid tests/fixtures/dm_arpeggio_4bars.json out.mid --humanize --seed 1
"""
import argparse
import sys
from pathlib import Path

from core.phrase_parser import parse_phrase
from core.theory_check import check_phrase
from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="claude2midi フレーズJSON → MIDI")
    ap.add_argument("src", type=Path)
    ap.add_argument("dst", type=Path)
    ap.add_argument("--humanize", action="store_true", help="ヒューマナイズを適用")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--chord-roll", action="store_true", help="和音を低音→高音へばらす")
    ap.add_argument("--split-hands", action="store_true", help="右手/左手を別トラックに")
    args = ap.parse_args(argv)

    doc, issues = parse_phrase(args.src.read_text(encoding="utf-8"))
    for i in issues:
        print(f"[{i.level}] {i.message}", file=sys.stderr)
    for f in check_phrase(doc):
        print(f"[{f.level}] {f.message}", file=sys.stderr)

    cfg = HumanizeConfig(seed=args.seed, chord_roll=args.chord_roll) if args.humanize else None
    args.dst.write_bytes(generate_midi(doc, humanize=cfg, split_hands=args.split_hands))
    print(f"✓ {args.dst}  ({len(doc.notes)} notes, {doc.meta.bars} bars @ {doc.meta.bpm:g} BPM)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
