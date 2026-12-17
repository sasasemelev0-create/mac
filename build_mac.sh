#!/usr/bin/env bash
# ASCII only on purpose: avoids encoding problems in shells with non-UTF8 locales.
#
# Builds the standalone macOS application (ReviewsAnalyzer.app) from source.
# Run this ONCE on a Mac; the result in dist/ is what you hand to the customer.
#
#   bash build_mac.sh
#
# Needs: macOS with the Xcode command line tools (codesign ships with macOS),
# and Python 3.10+.
set -e
cd "$(dirname "$0")"

BUILD="1.0"

echo "============================================"
echo "  Build the macOS application"
echo "  build script $BUILD"
echo "============================================"
echo
echo "  Run this ONCE on a Mac. The result in dist/ is what you hand"
echo "  to the customer."
echo

if [ "$(uname)" != "Darwin" ]; then
  echo "ERROR: this script builds the macOS app and must run on macOS."
  echo "       On Windows use build_exe.bat instead."
  echo "       Without a Mac, use the GitHub Actions workflow:"
  echo "       .github/workflows/build-macos.yml"
  exit 1
fi

echo "[1/5] Checking Python and the virtual environment..."
if [ ! -x ".venv/bin/python" ]; then
  if command -v python3 >/dev/null 2>&1; then
    BASE=python3
  elif command -v python >/dev/null 2>&1; then
    BASE=python
  else
    echo "ERROR: Python 3.10+ is required to BUILD the app."
    echo "       The customer does not need it - only this machine does."
    echo "       https://www.python.org/downloads/"
    exit 1
  fi
  "$BASE" -m venv .venv
  echo "      virtual environment created"
else
  echo "      virtual environment found"
fi

PYEXE=".venv/bin/python"
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

echo "[2/5] Checking the build tools..."
if ! "$PYEXE" -c "import PyInstaller" >/dev/null 2>&1; then
  echo "      installing pyinstaller ..."
  "$PYEXE" -m pip install --quiet --disable-pip-version-check pyinstaller
fi
"$PYEXE" -c "import PyInstaller; print('      pyinstaller', PyInstaller.__version__)"

echo "[3/5] Checking the runtime dependencies..."
if ! "$PYEXE" -c "import app.main" >/dev/null 2>&1; then
  echo "      installing requirements ..."
  "$PYEXE" -m pip install --quiet --disable-pip-version-check -r requirements.txt
  "$PYEXE" -m pip install --quiet --disable-pip-version-check -r requirements-parser.txt
fi
echo "      dependencies are in place"

echo "[4/5] Building ..."
rm -rf build dist
"$PYEXE" -m PyInstaller app.spec --noconfirm --clean

APP="dist/ReviewsAnalyzer.app"
if [ ! -d "$APP" ]; then
  echo "ERROR: the build failed: $APP was not created."
  echo "       Scroll up for the PyInstaller message."
  exit 1
fi

# COLLECT also writes a plain onedir folder next to the bundle. The .app
# carries its own copy of everything, so the folder is only a by-product.
rm -rf "dist/ReviewsAnalyzer"

echo "[5/5] Checking the result ..."
BIN="$APP/Contents/MacOS/ReviewsAnalyzer"
if [ ! -x "$BIN" ]; then
  echo "ERROR: the executable is missing inside the bundle."
  exit 1
fi

echo
echo "  ============================================"
echo "   Done."
echo "  ============================================"
echo
echo "   App    : $APP"
echo "   Start  : double-click ReviewsAnalyzer.app"
echo
echo "   Ship ReviewsAnalyzer.app as it is (zip it, or copy it)."
echo "   Data, settings and the browser live in:"
echo "     ~/Library/Application Support/ReviewsAnalyzer"
echo "   so the .app can be moved to Applications and stays one file."
echo
echo "   The first launch asks once and downloads Chromium (about 130 MB)."
