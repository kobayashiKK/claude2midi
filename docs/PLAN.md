# claude2midi 実装計画

技術構成は gp2logic に準拠（Python 3.10+ / PyQt6 / mido / pyobjc / PyInstaller）。対象は Apple Silicon Mac（arm64）。

## 技術スタック

| 層 | 採用技術 | 用途 |
|---|---|---|
| GUI | PyQt6（Fusion + ダークパレット） | タブ = 1 フレーズセッション |
| Claude 連携（主） | **MCP サーバー**（公式 `mcp` SDK 2.x）を Claude Desktop に登録 | Pro プランで API キー不要 |
| Claude 連携（副） | 公式 `anthropic` SDK、`claude-opus-5-5`、構造化出力 | API キーがある場合の CLI |
| MIDI 生成 | mido（bytes 返却） | 480 PPQ、CC64 ペダル |
| Logic 連携 | QDrag + 一時 .mid（gp2logic の DragExportWidget / FloatingDragChip を流用） | ドラッグ＆ドロップ |
| 直接送信 | python-rtmidi 仮想ポート + MIDI クロック / SPP 受信 | Logic で録音 |
| 試聴 | pyobjc AVFoundation `AVMIDIPlayer` | macOS 内蔵音源でプレビュー |
| APIキー | keyring（macOS キーチェーン）→ 無ければ SDK 標準の資格情報 | |
| 配布 | PyInstaller `.app`（arm64）→ `ditto` で ZIP | |

## ディレクトリ

```
core/      pitch, phrase_model, schema, phrase_parser, theory_check, humanize, midi_generator,
           (P2) prompt_builder, claude_client, (P5) midi_importer, preset_manager
mcp_server/ server（Claude Desktop 用 MCP、stdio）
midi_io/   (P4) virtual_port, clock_sync, (P3) preview_player
ui/        (P3) main_window, phrase_session_widget, piano_roll_widget, generate_worker,
           settings_dialog, drag_export_widget, floating_drag_chip
core/gp/   gp_parser・gp7_parser（gp2logic から流用）, core/gp_import（GP → Claude 用テキスト）
tools/     json2mid（動作確認 CLI）, generate（API 版、--gp 対応）
tests/     pytest
```

## フェーズ

| # | 内容 | 状態 |
|---|---|---|
| P1 | core: モデル・スキーマ・パーサ・理論チェック・ヒューマナイズ・MIDI 生成 + pytest | ✅ |
| P2 | claude_client / prompt_builder / phrase_ops（モックテスト）+ CLI `python -m tools.generate "…"` | ✅ |
| MCP | mcp_server（ガイド提供・検証付き保存・一覧・読込）+ phrase_library + Claude Desktop 登録手順 | ✅ |
| P3a | GUI 最小版: フォルダ監視・一覧・ピアノロール・試聴・ドラッグ／フローティングチップ・Claude Desktop 登録 + .app ビルド（GitHub Actions） | ✅ |
| P3b | GUI 書き出し設定: ヒューマナイズ強さ・シード振り直し・和音ロール・左右分割・ベロシティ補正／強弱の幅（設定は保存） | ✅ |
| GP | Guitar Pro 読み込み: 範囲・トラック選択 → 小節ごとの音符＋推定コードを Claude へ（MCP `read_guitar_pro` / `get_selected_song_context`、CLI `--gp`）。ドロップ先小節を表示 | ✅ |
| EDIT | ピアノロール編集（core/phrase_edit の EditSession: 移動・長さ・追加・削除・ベロシティ・手・複製・undo）→ 別名保存 | ✅ |
| GPW | GP ピアノトラックへの書き込み（core/gp_export: 声部分け・音価分解・タイ・弦/フレット割当、別名保存）＋ MCP `write_phrase_to_guitar_pro` | ✅ |
| P4 | 仮想 MIDI ポート + Logic の MIDI クロック同期録音 | |
| P5 | 既存 MIDI を文脈として渡す、スタイルプリセット | |
| 配布 | spec（arm64）/ build_mac.sh / Actions → Release ✅、MANUAL.md | 一部 |

## Claude に書かせる JSON

`core/schema.py` 参照。要点:
- `plan` を先頭に置き、和声・ボイシング・強弱の設計を言語化させてから音符を書かせる。
- 音符は `bar`（1始まり）/ `step`（0始まり、`steps_per_beat` = 4:16分 / 6:16分3連 / 8:32分）/ `len`（step 数）/ `vel`。
- ピッチは科学的表記（C4 = 60）。
- ユーザー指定の BPM・小節数・拍子は常に優先（Claude の echo が違えば上書きして警告）。

## Logic 側の受け皿（README / MANUAL に記載予定）
- ドラッグ: ピアノトラック（Studio Piano）のトラック領域へドロップ。
- 直接録音（P4）: `ファイル > プロジェクト設定 > 同期 > MIDI` で MIDI クロック送信先に「claude2midi Sync」、ソングポジションポインタ ON。
  `設定 > 録音 > MIDI 録音が重なったとき: テイクフォルダを作成` で 3 案をテイクとして比較。
