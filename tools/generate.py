"""
自然言語 → Claude → .mid（P2 の動作確認用 CLI）。

    python -m tools.generate "Dマイナーの冷たい16分アルペジオ、左手はオクターブ" \
        --bpm 140 --key "D minor" --bars 8 -o out.mid --humanize

認証: ANTHROPIC_API_KEY、または `ant auth login` 済みのプロファイルを使う。
--variations 3 で out_1.mid / out_2.mid / out_3.mid を並列生成。

Guitar Pro の範囲に合わせる:
    python -m tools.generate "サビの上で鳴るきらびやかなアルペジオ" \
        --gp my_song.gp --gp-section Chorus --gp-tracks 0,6,7 -o chorus_piano.mid
    （BPM・拍子・キー・小節数は GP から自動設定。指定すればそちらが優先）
"""
import argparse
import json
import sys
from pathlib import Path

from core.gp_import import GPImportError, load_gp, build_context
from core.claude_client import ClaudeClient, ClaudeError, GenerationResult, EFFORT_LEVELS, Progress
from core.humanize import HumanizeConfig
from core.midi_generator import generate_midi
from core.phrase_model import PhraseMeta
from core.prompt_builder import GenerationRequest
from core.theory_check import check_phrase

PHASE_JP = {"waiting": "送信中", "thinking": "構想中", "writing": "書き込み中"}


def _print_progress(p: Progress, prefix: str = ""):
    msg = f"{prefix}{PHASE_JP.get(p.phase, p.phase)}…"
    if p.phase == "writing":
        msg += f" {p.notes_written} ノート"
    print("\r" + msg.ljust(40), end="", file=sys.stderr, flush=True)


def _report(result: GenerationResult, label: str = ""):
    print(f"\n── {label}plan ──\n{result.doc.plan}", file=sys.stderr)
    for i in result.issues:
        print(f"  [{i.level}] {i.message}", file=sys.stderr)
    for f in check_phrase(result.doc):
        print(f"  [{f.level}] {f.message}", file=sys.stderr)
    note = "（フォールバックモデルが応答）" if result.fallback_used else ""
    print(f"  model={result.model}{note} tokens in/out={result.input_tokens}/{result.output_tokens}",
          file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="claude2midi: 自然言語 → ピアノMIDI")
    ap.add_argument("description", help="フレーズのイメージ（日本語可）")
    ap.add_argument("--bpm", type=float, default=None, help="既定 120（--gp 時は GP から）")
    ap.add_argument("--time-sig", default=None, help="既定 4/4（--gp 時は GP から）")
    ap.add_argument("--key", default=None, help='例: "D minor", "F# phrygian dominant"（既定 C major / GP から）')
    ap.add_argument("--bars", type=int, default=None, help="既定 8（--gp 時は範囲の小節数）")
    ap.add_argument("--gp", type=Path, help="合わせる Guitar Pro ファイル")
    ap.add_argument("--gp-bars", help="GP の小節範囲 例: 17-24")
    ap.add_argument("--gp-section", help="GP のセクション名 例: Chorus（最初に出てくるもの）")
    ap.add_argument("--gp-tracks", help="Claude に聴かせるトラック番号 例: 0,7（既定: 全トラック）")
    ap.add_argument("--grid", type=int, choices=(4, 6, 8), default=None,
                    help="1拍あたりのステップ数 (4=16分, 6=16分3連, 8=32分。既定 4 / GP から)")
    ap.add_argument("--effort", choices=EFFORT_LEVELS, default="medium")
    ap.add_argument("--variations", type=int, default=1)
    ap.add_argument("-o", "--out", type=Path, default=Path("out.mid"))
    ap.add_argument("--humanize", action="store_true")
    ap.add_argument("--split-hands", action="store_true")
    ap.add_argument("--save-json", action="store_true", help=".mid と同名の .json も保存")
    args = ap.parse_args(argv)

    context, frame = "", {"bpm": 120.0, "time_sig": "4/4", "key": "C major", "bars": 8}
    if args.gp:
        try:
            song = load_gp(args.gp)
            if args.gp_section:
                found = [(f, l) for n, f, l in song.sections() if n.lower() == args.gp_section.lower()]
                if not found:
                    print(f"✗ セクション {args.gp_section!r} がありません: "
                          + ", ".join(n for n, _, _ in song.sections()), file=sys.stderr)
                    return 1
                first, last = found[0]
            elif args.gp_bars:
                a, _, b = args.gp_bars.partition("-")
                first, last = int(a), int(b or a)
            else:
                print("✗ --gp には --gp-bars か --gp-section が必要です", file=sys.stderr)
                return 1
            tracks = [int(x) for x in args.gp_tracks.split(",")] if args.gp_tracks else None
            ctx = build_context(song, first, last, tracks)
        except (GPImportError, ValueError) as e:
            print(f"✗ {e}", file=sys.stderr)
            return 1
        for w in ctx.warnings:
            print(f"[warning] {w}", file=sys.stderr)
        context = ctx.text
        frame = {"bpm": ctx.bpm, "time_sig": f"{ctx.time_sig[0]}/{ctx.time_sig[1]}" if ctx.time_sig else "4/4",
                 "key": ctx.key, "bars": ctx.last_bar - ctx.first_bar + 1, "grid": ctx.steps_per_beat}
        print(f"GP: {song.title} {ctx.first_bar}–{ctx.last_bar}小節 → Logic の {ctx.first_bar} 小節目にドロップ",
              file=sys.stderr)

    num, den = (int(x) for x in (args.time_sig or frame["time_sig"]).split("/"))
    meta = PhraseMeta(bpm=args.bpm or frame["bpm"], time_sig_num=num, time_sig_den=den,
                      key=args.key or frame["key"], bars=args.bars or frame["bars"], steps_per_beat=args.grid or frame["grid"])
    req = GenerationRequest(args.description, meta, context=context)
    client = ClaudeClient(effort=args.effort)

    if args.variations <= 1:
        try:
            results = [client.generate(req, on_progress=_print_progress)]
        except ClaudeError as e:
            print(f"\n✗ {e}", file=sys.stderr)
            return 1
        outs = [args.out]
    else:
        results = client.generate_variations(
            req, args.variations, on_progress=lambda i, p: _print_progress(p, f"[案{i + 1}] "))
        outs = [args.out.with_name(f"{args.out.stem}_{i + 1}{args.out.suffix}") for i in range(len(results))]

    humanize = HumanizeConfig() if args.humanize else None
    code = 0
    for i, (res, out) in enumerate(zip(results, outs)):
        label = f"案{i + 1} " if len(results) > 1 else ""
        if isinstance(res, ClaudeError):
            print(f"\n✗ {label}{res}", file=sys.stderr)
            code = 1
            continue
        _report(res, label)
        out.write_bytes(generate_midi(res.doc, humanize=humanize, split_hands=args.split_hands))
        if args.save_json:
            out.with_suffix(".json").write_text(
                json.dumps(res.doc.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"✓ {out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
