# claude2midi — 開発メモ（Claude Code 向け）

自然言語でピアノフレーズを指示 → Claude API が構造化 JSON で音符を返す → MIDI 化して Logic Pro へ渡す macOS アプリ。
技術構成は姉妹プロジェクト gp2logic（Python + PyQt6 + mido + pyobjc + PyInstaller）に準拠。計画は `docs/PLAN.md`。

## 設計原則
- `core/` は Qt / pyobjc / rtmidi を import しない純ロジック。Linux のクラウドセッションでも `pytest` で検証できる状態を保つ。
- `midi_io/` は macOS 依存（rtmidi・AVFoundation）だが Qt 非依存。`ui/` は PyQt6 の表示とイベントのみ。
- 中心の型は `core/phrase_model.py` の `PhraseDocument`。Claude の JSON（小節＋グリッド step の整数）→ `PhraseDocument` → `generate_midi()` → `bytes`。
- MIDI はファイルに書かず bytes で返す。保存・ドラッグ・試聴・送信は UI 側で選ぶ。
- ピッチは科学的表記（C4 = 60）。Logic の表示（C3 = 60）は `midi_to_logic_name` で変換して見せる。

## Claude 連携
- 主経路は **MCP サーバー**（`mcp_server/server.py`、mcp SDK 2.x の `MCPServer`）。ユーザーは Claude Pro で API キーが無いため、Claude Desktop からツール `render_piano_phrase` を呼ばせる。
  保存先は `core/phrase_library`（既定 `~/Music/claude2midi`、`CLAUDE2MIDI_DIR` で変更）。GUI はこのフォルダを監視する。
- Guitar Pro: `core/gp/`（gp2logic から流用、960 tpq）→ `core/gp_import.build_context` が範囲・トラックを Claude 向けテキストに。GUI の選択は `phrase_library` の `.gp_selection.json`、MCP は `get_selected_song_context`。書き込みは `core/gp_export`（.gp のみ、別名保存。ピアノの音符も GP は弦/フレットを持つ: 上段 40 45 50 55 59 64・下段 23 28 33 38 43）。テストは `tests/gp_fixture.py` の合成ファイルのみ（ユーザーの曲はコミットしない）。
- ツールのロジックは MCP 非依存の関数（`render` / `recent` / `load`）に置き、単体テストする。
- 副経路（API キーがある場合）:
- 公式 `anthropic` Python SDK を使う（HTTP 直叩きしない）。モデルは `claude-opus-5-5`。
- 出力は `output_config.format`（JSON スキーマ = `core/schema.py`）。スキーマに数値制約は書けないので範囲チェックは `phrase_parser` で行う。

## ビルド・配布
- `main.py` が唯一のエントリ: 引数なし = GUI、`--mcp` = MCP サーバー（Qt を import しない）、`--smoke-test` = CI 用。
- `.app` は GitHub Actions（`.github/workflows/build-macos.yml`, macos-15 arm64）でビルドし（**ユーザーが指示したときだけ**: コミットメッセージに `[build]` を含めて push、または workflow_dispatch。それ以外の push ではジョブはスキップ）、`core/__init__.py` の `__version__` ごとに Release `v<version>` を作成。新しい Release を出すときはバージョンを上げる。
- アイコンは `assets/icon.svg` が原本（Playwright で 1024px に描画 → Pillow で `icon.icns` と `icon_512.png` を生成）。
- spec の `console=True` は `--mcp` の stdio のため。Linux でも PyInstaller の試しビルドで同梱漏れを確認できる。

## 検証
- `.venv/bin/python -m pytest`
- 動作確認用 CLI: `.venv/bin/python -m tools.json2mid tests/fixtures/dm_arpeggio_4bars.json out.mid --humanize`
- 対象機は Apple Silicon Mac（PyInstaller の `target_arch='arm64'`）。

## 規約
- コミット: `feat:` / `fix:` / `docs:` / `build:` / `chore:` / `test:` ＋日本語本文。
- UI 文言・コメントは日本語、識別子・docstring 冒頭は英語の混在スタイル。
- 機能追加時は `docs/MANUAL.md`（作成後）も更新する。
