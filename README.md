# claude2midi

自然言語で伝えたピアノフレーズのイメージを Claude API で MIDI にして、Logic Pro に流し込む macOS アプリ（開発中）。

```
「Dマイナー、BPM140、8小節。Gojira系リフの後ろで鳴る冷たいアルペジオ。左手はオクターブ」
   → Claude（構造化 JSON）→ 検証・ヒューマナイズ → .mid → Logic へドラッグ / 仮想MIDIで直接録音
```

## 現在の状態
- **P1（core）完了**: フレーズ JSON のパース・検証、音楽理論チェック、ヒューマナイズ、MIDI 生成。
- 計画と今後のフェーズ: [docs/PLAN.md](docs/PLAN.md)

## 開発環境（Apple Silicon Mac）
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m tools.json2mid tests/fixtures/dm_arpeggio_4bars.json out.mid --humanize
```
`out.mid` を Logic のトラック領域へドラッグすると、Dm–B♭–F–C の 4 小節アルペジオ（ペダル付き）が読み込まれます。
