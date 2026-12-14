# claude2midi

自然言語で伝えたピアノフレーズのイメージを Claude が MIDI にして、Logic Pro に流し込む macOS アプリ（開発中）。

```
Claude Desktop で「Dマイナー、BPM140、8小節。Gojira系リフの後ろで鳴る冷たいアルペジオ。左手はオクターブ」
   → Claude が claude2midi（MCP サーバー）を呼ぶ → 検証・ヒューマナイズ → ~/Music/claude2midi/*.mid
   → Logic へドラッグ（P3 以降はアプリのフローティングチップから）
```

**Claude Pro プランで動きます（API キー不要）。** Claude Desktop の MCP 連携を使うため、追加料金は不要で、Pro の利用枠を消費します。
API キーがある場合は CLI（`tools/generate.py`）でも生成できます。

## 現在の状態
- P1 core（パース・検証・理論チェック・ヒューマナイズ・MIDI 生成）✅
- P2 API 版 CLI ✅（API キーが必要）
- **MCP サーバー（Claude Desktop 連携）✅**
- 計画: [docs/PLAN.md](docs/PLAN.md)

## セットアップ（Apple Silicon Mac）
```bash
git clone -b claude/eloquent-fermat-cyy62t https://github.com/kobayashiKK/claude2midi
cd claude2midi
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

### Claude Desktop に登録
1. 設定 JSON を表示:
   ```bash
   .venv/bin/python claude2midi_mcp.py --print-config
   ```
2. Claude Desktop の「設定 → 開発者 → 設定を編集」で `claude_desktop_config.json` を開き、表示された `mcpServers` の中身を追加して保存。
   （ファイルの場所: `~/Library/Application Support/Claude/claude_desktop_config.json`。既に `mcpServers` がある場合は `"claude2midi": {...}` だけを追記）
3. Claude Desktop を再起動。入力欄のツールメニューに **claude2midi** が出れば OK。

### 使い方
Claude Desktop で普通に頼むだけです。
> BPM140、4/4、8小節、Dマイナー。Gojira系のヘヴィなリフの後ろで鳴る冷たい16分アルペジオ。左手はオクターブで支えて。

- Claude がフレーズを書き、claude2midi が検証して `~/Music/claude2midi/日時_タイトル.mid` に保存します。
  音域外・片手で届かない和音などがあれば Claude に差し戻され、Claude が自分で直して保存し直します。
- 「3〜4小節目をもっと切なく」「左手を1オクターブ上げて」などの修正も会話のまま頼めます。
- 前に作ったフレーズは「最近作ったフレーズを見せて」→「◯◯を読み込んで直して」で呼び出せます。
- 保存先を変えるには、設定 JSON の `claude2midi` に `"env": {"CLAUDE2MIDI_DIR": "/path/to/dir"}` を追加。

生成した `.mid` は Finder から Logic のトラック領域（Studio Piano などのピアノトラック）へドラッグしてください。

## API キーがある場合（任意）
`ant auth login` または `export ANTHROPIC_API_KEY=...` の後:
```bash
.venv/bin/python -m tools.generate "…" --bpm 140 --key "D minor" --bars 8 -o out.mid --humanize
```
