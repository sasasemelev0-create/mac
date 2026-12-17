# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: builds a self-contained folder the customer can run.

    pyinstaller app.spec --noconfirm

Produces dist/ReviewsAnalyzer/ containing ReviewsAnalyzer.exe. The folder is
what gets shipped: the .exe cannot work alone, because Python, the FastAPI
stack and the Playwright driver all live beside it.

Why one-dir and not one-file: a one-file build unpacks itself into a temporary
folder on every start. That is slow for a server, and anything written next to
the binary would vanish. One-dir keeps start-up instant and leaves the writable
data where the user can see it.
"""
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
IS_MAC = sys.platform == "darwin"

# ---------------------------------------------------------------- payload
datas = [
    (str(ROOT / "app" / "static"), "app/static"),
    (str(ROOT / "app" / "data"), "app/data"),
    (str(ROOT / "config"), "config"),
    (str(ROOT / ".env.example"), "."),
]

binaries = []
hiddenimports = [
    # Uvicorn resolves these at runtime by string, so the static analysis
    # cannot see them and the server would die with ImportError.
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # Application modules imported lazily.
    "app.main",
    "app.jobs",
    "app.stats",
    "app.llm",
    "app.analysis",
    "app.collectors.yandex",
    "app.collectors.base",
]

# Playwright ships a node binary and cli.js inside its wheel. Both have to be
# collected as data, not just imported, or the browser installer cannot run.
pw_datas, pw_binaries, pw_hidden = collect_all("playwright")
datas += pw_datas
binaries += pw_binaries
hiddenimports += pw_hidden

hiddenimports += collect_submodules("app")

# Heavyweight libraries that are never used: dropping them keeps the folder
# roughly 60 MB smaller.
# Do not add pip, wheel or setuptools here: PyInstaller's own setuptools hook
# aliases them and the build dies with "already imported as ExcludedModule".
excludes = [
    "tkinter", "matplotlib", "numpy", "pandas", "scipy", "PIL",
    "pytest", "IPython", "notebook", "jupyter", "sqlalchemy",
]


a = Analysis(
    [str(ROOT / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

# Icon: .ico on Windows, .icns on macOS. Neither is required.
if IS_MAC:
    _icon_file = ROOT / "app" / "static" / "icon.icns"
else:
    _icon_file = ROOT / "app" / "static" / "favicon.ico"
icon = str(_icon_file) if _icon_file.exists() else None

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ReviewsAnalyzer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Windows: a console window shows progress and errors.
    # macOS: console=True adds LSBackgroundOnly to Info.plist, and the .app
    # would run with no window and no way to answer a prompt. The macOS build
    # is a normal windowed app; it talks through dialogs instead.
    console=not IS_MAC,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ReviewsAnalyzer",
)

if IS_MAC:
    # What the customer double-clicks on a Mac: dist/ReviewsAnalyzer.app.
    # The plain dist/ReviewsAnalyzer/ folder that COLLECT writes is only a
    # by-product; build_mac.sh removes it.
    _version_file = ROOT / "VERSION"
    _version = (_version_file.read_text(encoding="utf-8").strip()
                if _version_file.exists() else "1.0.0")
    app = BUNDLE(
        coll,
        name="ReviewsAnalyzer.app",
        icon=icon,
        bundle_identifier="com.reviewsanalyzer.desktop",
        version=_version,
        info_plist={
            "CFBundleDisplayName": "ReviewsAnalyzer",
            "CFBundleName": "ReviewsAnalyzer",
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
        },
    )
