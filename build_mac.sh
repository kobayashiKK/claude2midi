#!/bin/bash
# claude2midi — macOS .app ビルドスクリプト（Apple Silicon）
# 使い方: ./build_mac.sh            （ZIP も作る場合: ./build_mac.sh --zip）
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
PYTHON="$DIR/.venv/bin/python"

if ! "$PYTHON" -c "import PyInstaller" 2>/dev/null; then
    echo "📦 PyInstaller をインストールしています..."
    "$PYTHON" -m pip install pyinstaller
fi

echo "🔨 claude2midi.app をビルドしています..."
"$PYTHON" -m PyInstaller claude2midi.spec --noconfirm

APP="$DIR/dist/claude2midi.app"
[ -d "$APP" ] || { echo "❌ ビルドに失敗しました。"; exit 1; }
echo "✅ ビルド完了: $APP"

if [ "$1" == "--zip" ]; then
    VERSION=$("$PYTHON" -c "import core; print(core.__version__)")
    ZIP="$DIR/dist/claude2midi-$VERSION-arm64.zip"
    rm -f "$ZIP"
    # zip は拡張属性を保存せず PyQt6 同梱ファイルの署名が壊れるため ditto を使う
    (cd "$DIR/dist" && ditto -c -k --keepParent "claude2midi.app" "$ZIP")
    echo "✅ ZIP: $ZIP"
fi

echo ""
echo "  起動:            open \"$APP\""
echo "  Applications へ: cp -R \"$APP\" /Applications/"
echo "  （移動後はアプリの「Claude Desktop に登録」ボタンを押し直してください）"
