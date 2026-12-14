"""
Claude's JSON (dict or str) → PhraseDocument, with a list of issues.

Policy: never raise on bad notes.  A single malformed note should not throw
away an otherwise good phrase — it is dropped (error) or clamped (warning)
and reported so the UI can show it.  Only a structurally broken document
(not JSON / no meta) raises ``PhraseParseError``.
"""
import json
from dataclasses import dataclass

from .phrase_model import PhraseDocument, PhraseMeta, PhraseNote, PedalEvent, HANDS
from .pitch import name_to_midi

VALID_STEPS_PER_BEAT = (4, 6, 8)
VALID_DENOMINATORS = (2, 4, 8, 16)
MAX_BARS = 64


class PhraseParseError(ValueError):
    pass


@dataclass
class Issue:
    level: str          # "error" (item dropped) | "warning" (item fixed / suspicious)
    message: str
    note_index: int | None = None


def _parse_time_sig(text: str) -> tuple[int, int]:
    try:
        num_s, den_s = str(text).split("/")
        num, den = int(num_s), int(den_s)
    except ValueError as e:
        raise PhraseParseError(f"拍子記号を解釈できません: {text!r}") from e
    if num <= 0 or den not in VALID_DENOMINATORS:
        raise PhraseParseError(f"未対応の拍子記号: {text!r}")
    return num, den


def parse_meta(raw: dict) -> PhraseMeta:
    if not isinstance(raw, dict):
        raise PhraseParseError("meta がありません")
    num, den = _parse_time_sig(raw.get("time_signature", "4/4"))
    try:
        bpm = float(raw.get("bpm", 120))
        bars = int(raw.get("bars", 8))
        spb = int(raw.get("steps_per_beat", 4))
    except (TypeError, ValueError) as e:
        raise PhraseParseError(f"meta の数値が不正です: {e}") from e
    if not 20 <= bpm <= 400:
        raise PhraseParseError(f"BPM が範囲外です: {bpm}")
    if not 1 <= bars <= MAX_BARS:
        raise PhraseParseError(f"小節数が範囲外です: {bars}")
    if spb not in VALID_STEPS_PER_BEAT:
        raise PhraseParseError(f"未対応のグリッド: steps_per_beat={spb}")
    meta = PhraseMeta(bpm=bpm, time_sig_num=num, time_sig_den=den,
                      key=str(raw.get("key", "C major")), bars=bars,
                      steps_per_beat=spb)
    if meta.steps_per_bar <= 0:
        raise PhraseParseError(f"この拍子とグリッドの組み合わせは扱えません: {num}/{den}, {spb}")
    return meta


def parse_phrase(data: dict | str, expected: PhraseMeta | None = None
                 ) -> tuple[PhraseDocument, list[Issue]]:
    """Parse Claude's output.

    ``expected``: the meta the user asked for.  If Claude echoed different
    tempo / bars / time signature, the user's values win (warning issued) so
    the generated MIDI always lines up with the Logic project.
    """
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as e:
            raise PhraseParseError(f"JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise PhraseParseError("JSON のトップレベルがオブジェクトではありません")

    issues: list[Issue] = []
    meta = parse_meta(data.get("meta"))
    if expected is not None:
        for attr, label in (("bpm", "BPM"), ("bars", "小節数"),
                            ("time_sig_num", "拍子"), ("time_sig_den", "拍子")):
            got, want = getattr(meta, attr), getattr(expected, attr)
            if got != want:
                issues.append(Issue("warning", f"{label}が指定と異なるため指定値を採用しました ({got} → {want})"))
        # Keep Claude's grid if it chose a finer one on purpose; otherwise
        # take the user's frame wholesale.
        meta = PhraseMeta(bpm=expected.bpm, time_sig_num=expected.time_sig_num,
                          time_sig_den=expected.time_sig_den,
                          key=meta.key or expected.key, bars=expected.bars,
                          steps_per_beat=meta.steps_per_beat)

    doc = PhraseDocument(plan=str(data.get("plan", "")), meta=meta)
    spb = meta.steps_per_bar

    for i, raw in enumerate(data.get("notes") or []):
        try:
            hand = str(raw["hand"]).upper()
            pitch = name_to_midi(raw["pitch"])
            bar, step = int(raw["bar"]), int(raw["step"])
            length, vel = int(raw["len"]), int(raw["vel"])
        except (KeyError, TypeError, ValueError) as e:
            issues.append(Issue("error", f"ノート#{i} を解釈できないため削除: {e}", i))
            continue
        if hand not in HANDS:
            issues.append(Issue("warning", f"ノート#{i} の hand={hand!r} を R として扱いました", i))
            hand = "R"
        if not 1 <= bar <= meta.bars:
            issues.append(Issue("error", f"ノート#{i} は範囲外の小節 {bar} のため削除", i))
            continue
        if not 0 <= step < spb:
            issues.append(Issue("error", f"ノート#{i} の step={step} が小節内に収まらないため削除", i))
            continue
        if length <= 0:
            issues.append(Issue("error", f"ノート#{i} の長さ {length} が不正のため削除", i))
            continue
        end_abs = (bar - 1) * spb + step + length
        if end_abs > meta.bars * spb:
            new_len = meta.bars * spb - ((bar - 1) * spb + step)
            issues.append(Issue("warning", f"ノート#{i} がフレーズ末尾を超えるため短縮 ({length} → {new_len})", i))
            length = new_len
        if not 1 <= vel <= 127:
            clamped = max(1, min(127, vel))
            issues.append(Issue("warning", f"ノート#{i} のベロシティ {vel} を {clamped} に補正", i))
            vel = clamped
        doc.notes.append(PhraseNote(hand, pitch, bar, step, length, vel))

    for i, raw in enumerate(data.get("pedal") or []):
        try:
            bar, step, down = int(raw["bar"]), int(raw["step"]), bool(raw["down"])
        except (KeyError, TypeError, ValueError):
            issues.append(Issue("error", f"ペダル#{i} を解釈できないため削除"))
            continue
        if not 1 <= bar <= meta.bars + 1 or not 0 <= step < spb:
            issues.append(Issue("error", f"ペダル#{i} が範囲外のため削除"))
            continue
        doc.pedal.append(PedalEvent(bar, step, down))

    doc.notes.sort(key=lambda n: (n.bar, n.step, n.pitch))
    doc.pedal.sort(key=lambda p: (p.bar, p.step, p.down))  # up before down at same position
    return doc, issues
