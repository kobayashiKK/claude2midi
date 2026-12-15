# claude2midi

自然言語で伝えたピアノフレーズのイメージを Claude が MIDI にして、Logic Pro に流し込む macOS アプリ（開発中）。

```
Claude Desktop で「Dマイナー、BPM140、8小節。Gojira系リフの後ろで鳴る冷たいアルペジオ。左手はオクターブ」
   → Claude が claude2midi（MCP サーバー）を呼ぶ → 検証・ヒューマナイズ → ~/Music/claude2midi/*.mid
   → Logic へドラッグ（P3 以降はアプリのフローティングチップから）
```

**Claude Pro プランで動きます（API キー不要）。** Claude Desktop の MCP 連携を使うため、追加料金は不要で、Pro の利用枠を消費します。
API キーがある場合は CLI（`tools/generate.py`）でも生成できます。

### Claude のプランについて
- **Pro 以上を推奨。** フレーズは音符を 1 つずつ書き出すため Claude の出力が長く、Guitar Pro の範囲を読ませると入力も大きくなります。
- **無料プランでも動く見込み**です（Claude Desktop のローカル MCP 連携は無料プランでも使える想定。未検証なので、
  登録後にツールメニューに claude2midi が出るか確認してください）。ただし利用上限が小さく、生成や修正を数回行うと上限に達します。
- フレーズ一覧・ピアノロール・試聴・ドラッグ・書き出し設定・GP ファイルの範囲選択は、プランに関係なく使えます。
  Claude が必要なのは新しいフレーズを作るときだけです。
- CLI（API 版）は Claude のプランとは別の、従量課金の API キーで動きます。

## ダウンロード（ビルド済みアプリ）
GitHub の **Releases** から `claude2midi-<version>-arm64.zip`（Apple Silicon 用）をダウンロード。
インストール手順は [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md)。アプリの「Claude Desktop に登録」ボタンで連携設定まで完了します。

## 現在の状態
- P1 core（パース・検証・理論チェック・ヒューマナイズ・MIDI 生成）✅
- P2 API 版 CLI ✅（API キーが必要）
- MCP サーバー（Claude Desktop 連携）✅
- GUI（フレーズ一覧・ピアノロール・試聴・Logic へドラッグ・フローティングチップ・Claude Desktop 登録）✅
- 書き出し設定（ヒューマナイズ強さ・シード振り直し・和音ロール・左右分割・ベロシティ補正／強弱の幅）✅
- ピアノロールでの編集（移動・長さ・追加・削除・ベロシティ・左右の手・複製・取り消し）→ 「編集」として保存 ✅
- Guitar Pro のピアノトラックへの書き込み（別名の .gp として保存）✅
- Guitar Pro 読み込み（.gp / .gp3〜.gp5 の小節範囲・トラックを Claude に聴かせて、合うピアノを作る）✅
- GitHub Actions で .app をビルド → Release に添付 ✅
- 計画: [docs/PLAN.md](docs/PLAN.md)

## セットアップ（Apple Silicon Mac）
```bash
git clone -b claude/eloquent-fermat-cyy62t https://github.com/kobayashiKK/claude2midi
cd claude2midi
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

### ソースから起動
```bash
.venv/bin/python main.py          # GUI（「Claude Desktop に登録」ボタンあり）
./build_mac.sh --zip              # dist/claude2midi.app と ZIP を作成
```

### Claude Desktop に登録（手動で行う場合）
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

### アプリでフレーズを直す
ピアノロールで直接編集できます。試聴・ドラッグには編集結果がすぐ反映されます。
- クリックで選択（⇧で追加）、空白をドラッグで範囲選択、ノートをドラッグで移動（⌥で横だけ）、右端をドラッグで長さ
- 空白をダブルクリックで追加（左手/右手は音の高さで自動。H で入れ替え）
- ⌫ 削除 / ↑↓ 半音（⇧でオクターブ）/ ←→ 1ステップ（⇧で1拍）/ ⌘D 複製 / ⌘A 全選択 / ⌘Z 取り消し / ⇧⌘Z やり直し
- ベロシティは下のボックスで選択中のノートに設定
- 「編集を保存」で「<タイトル> 編集」として新しく保存（元のフレーズは残ります）。Claude に「最近のフレーズ」から読ませてさらに直してもらうこともできます。

### Guitar Pro の曲に合わせる
ギターのリフやコード進行に合わせたピアノを作れます（.gp / .gpx / .gp3〜.gp5）。

1. アプリの **「GPファイルを開く…」** で曲を開き、セクション（Chorus など）をクリックするか小節範囲を指定。
   Claude に聴かせるトラック（リズムギター・ベース・リード等）にチェック → **「Claude に渡す」**。
   選択が保存され、依頼文がクリップボードにコピーされます。
2. Claude Desktop に貼り付けて、イメージを書き足して送信:
   > claude2midi で選択した Guitar Pro の範囲（my_song の 49〜66小節（Chorus））に合わせて、ピアノのフレーズを作って。
   > イメージ: リフの8分刻みには乗らず、白玉の上で高音のきらびやかなアルペジオ
3. Claude が範囲の音符・推定コード・テンポ／拍子／キーを読み、それに合わせたフレーズを保存します。
   アプリに **「→ GP 49小節に対応：Logic の 49 小節目にドロップ」** と出るので、その小節にドラッグ。

**できたフレーズを Guitar Pro に書き込む**
1. Guitar Pro で曲にピアノトラックを追加して保存（中身は空で OK）。
2. claude2midi でフレーズを選び **「GP に書き込む…」** → .gp ファイル・ピアノトラック・開始小節（GP の範囲から作ったフレーズなら自動で入ります）を選んで「書き込む」。
3. 元のファイルはそのままで、`<ファイル名>_claude2midi.gp` に保存されます。「Guitar Pro で開く」で確認。
- 右手は上の段、左手は下の段。編集中の内容がそのまま書き込まれます。
- 拍子が合わない範囲・ピアノ以外のトラックには書き込みません。ペダルは書き込みません。
- 和音は GP の仕様上 1 段 6 音（下段 5 音）まで。超える分や重なり合う音は別ボイスに分けます（多すぎる小節はタイで分割）。
- Claude Desktop で「今のフレーズを ~/Music/song.gp のピアノトラックに書き込んで」と頼むこともできます。

アプリを使わずに「~/Music/song.gp のサビに合わせて」とファイルパスを伝えても、Claude が直接読みます（`read_guitar_pro`）。
- ピアノの 1 小節目 = GP の範囲の先頭小節。GP の小節番号は譜面上の番号（リピートは展開しない）なので、
  Logic 側もリピート展開していない前提です。
- 1 回に渡せるのは 32 小節まで。長いサビは分けて頼んでください。
- コード名は全トラックの音からの推定です（Claude には「確認して使う」よう伝えています）。

生成した `.mid` は Finder から Logic のトラック領域（Studio Piano などのピアノトラック）へドラッグしてください。

## API キーがある場合（任意）
`ant auth login` または `export ANTHROPIC_API_KEY=...` の後:
```bash
.venv/bin/python -m tools.generate "…" --bpm 140 --key "D minor" --bars 8 -o out.mid --humanize
```
