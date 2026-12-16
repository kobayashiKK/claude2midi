# -*- mode: python ; coding: utf-8 -*-
# claude2midi — PyInstaller build spec for an Apple Silicon macOS .app
#
#   pyinstaller claude2midi.spec --noconfirm   →   dist/claude2midi.app
#
# The same executable serves two roles:
#   claude2midi.app/Contents/MacOS/claude2midi          → GUI
#   claude2midi.app/Contents/MacOS/claude2midi --mcp    → MCP server for Claude Desktop (stdio)

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
VERSION = open("core/__init__.py").read().split('"')[1]

pyqt6_datas = collect_data_files("PyQt6", includes=["Qt6/plugins/**/*"])

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[*pyqt6_datas, ("assets/icon_512.png", "assets")],
    hiddenimports=[
        # MCP server is imported lazily (only with --mcp), so list it explicitly
        "mcp_server", "mcp_server.server",
        *collect_submodules("mcp.server.mcpserver"),
        *collect_submodules("mcp_types"),
        "mido", "mido.backends",
        *collect_submodules("guitarpro"),        # Guitar Pro 3–5 (.gp3/.gp4/.gp5); GP6/7 is parsed with zipfile+xml
        "core.gp", "core.gp.gp_parser", "core.gp.gp7_parser", "core.gp_import",
        "objc", "Foundation", "AVFoundation",   # pyobjc: floating chip overlay + AVMIDIPlayer preview
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pydoc", "doctest", "anthropic"],   # API path is CLI-only
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="claude2midi",
    debug=False,
    strip=False,
    upx=False,           # UPX can break Qt dylibs on macOS
    # console=True keeps stdin/stdout wired up for the --mcp (stdio) mode.
    # Inside a .app bundle launched from Finder no Terminal window appears.
    console=True,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="claude2midi")

app = BUNDLE(
    coll,
    name="claude2midi.app",
    icon="assets/icon.icns",
    bundle_identifier="com.kobayashikk.claude2midi",
    info_plist={
        "CFBundleName":               "claude2midi",
        "CFBundleDisplayName":        "claude2midi",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion":            VERSION,
        "NSPrincipalClass":           "NSApplication",
        "NSHighResolutionCapable":    True,
        "LSMinimumSystemVersion":     "12.0",
    },
)
