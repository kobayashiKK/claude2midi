## claude2midi（Apple Silicon Mac 用）

Claude Desktop（Pro プランで可、API キー不要）でピアノフレーズを頼むと、MIDI にして Logic Pro へドラッグできるアプリです。

### インストール
1. `claude2midi-*-arm64.zip` をダウンロードして展開し、`claude2midi.app` を「アプリケーション」フォルダへ移動。
2. 初回起動: 署名なしアプリのため、ダブルクリックするとブロックされます。
   「システム設定 → プライバシーとセキュリティ」の下部に出る「このまま開く」を押してください。
   （またはターミナルで `xattr -dr com.apple.quarantine /Applications/claude2midi.app`）
3. アプリ上部の **「Claude Desktop に登録」** を押し、Claude Desktop を再起動。

### 使い方
Claude Desktop で「BPM140、4/4、8小節、Dマイナー。冷たい16分アルペジオ、左手はオクターブ」のように頼むと、
フレーズがアプリに届きます。ピアノロールで確認・試聴して、下のエリア（またはフローティングチップ）から Logic のトラック領域へドラッグ。

※ アプリを別の場所へ移動したら「登録を更新」を押し直してください。
