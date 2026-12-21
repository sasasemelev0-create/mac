#!/usr/bin/env python3
"""Entry point for the packaged build (ReviewsAnalyzer.exe).

On a normal Python install run.py is the entry point. This file exists for the
frozen build, where there is no interpreter to call "python -m ..." with, so a
few things have to be done in-process:

  * Playwright's browser download is driven through its own node driver.
  * The server is started with the app object, not an import string, because
    PyInstaller has no importable module path for it.

Everything else is the same application.
"""
from __future__ import annotations

import os
import sys
import threading
import webbrowser
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))


def _writable_root() -> Path:
    """Folder that holds data, .env and browsers.

    Windows: next to the executable. macOS: the .app is a bundle, so the
    executable is inside it and the writable folder is Application Support.
    """
    if FROZEN:
        try:
            from app.paths import writable_base
            return writable_base()
        except Exception:  # noqa: BLE001
            return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = _writable_root()

# Browsers go next to the program so they survive updates of the .exe and are
# visible to the user. Must be set before Playwright is imported anywhere.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / "browsers"))

BROWSERS_DIR = Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])


def _has_console() -> bool:
    """The macOS .app is windowed: print() goes nowhere, input() fails."""
    return sys.stdout is not None and sys.stderr is not None


def _dialog(text: str, title: str = "ReviewsAnalyzer") -> None:
    """Native message box, used where there is no console to print into."""
    if sys.platform != "darwin":
        return
    script = ('on run argv\n'
              'display dialog (item 1 of argv) with title (item 2 of argv) '
              'buttons {"OK"} default button "OK"\n'
              'end run')
    try:
        import subprocess
        subprocess.run(["osascript", "-e", script, text, title],
                       check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001
        pass


def _driver_paths() -> tuple[str, str] | None:
    """Locates the node binary and cli.js that ship inside the playwright wheel."""
    try:
        import playwright
    except ImportError:
        return None
    base = Path(playwright.__file__).resolve().parent / "driver"
    node = base / "node.exe" if os.name == "nt" else base / "node"
    cli = base / "package" / "cli.js"
    if node.exists() and cli.exists():
        return str(node), str(cli)
    return None


def chromium_present() -> bool:
    if not BROWSERS_DIR.exists():
        return False
    for entry in BROWSERS_DIR.iterdir():
        if entry.is_dir() and entry.name.startswith("chromium"):
            return True
    return False


def install_chromium() -> bool:
    """Downloads Chromium without needing Python on the customer's machine."""
    paths = _driver_paths()
    if not paths:
        print("  [parser] playwright is not bundled, skipping the browser download")
        return False

    node, cli = paths
    print("  [parser] downloading Chromium, about 130 MB, one time")
    print(f"  [parser] destination: {BROWSERS_DIR}")

    # On macOS ROOT is Application Support/ReviewsAnalyzer: on a fresh machine
    # it does not exist yet, and the downloader would fail to start with it as
    # its working directory.
    try:
        ROOT.mkdir(parents=True, exist_ok=True)
        BROWSERS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"  [parser] cannot create {ROOT}: {e}")
        return False

    import subprocess

    sink = {}
    if not _has_console():
        # No terminal: the child must not write into closed descriptors.
        sink = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}

    try:
        proc = subprocess.run([node, cli, "install", "chromium"],
                              cwd=str(ROOT), env=os.environ.copy(), **sink)
    except OSError as e:
        print(f"  [parser] cannot start the downloader: {e}")
        return False

    if proc.returncode != 0:
        print("  [parser] download failed, check the internet connection")
        return False

    print("  [parser] Chromium is ready")
    return True


def ensure_parser(interactive: bool) -> bool:
    if chromium_present():
        return True
    if not interactive:
        if sys.platform == "darwin" and FROZEN:
            # The .app has no terminal to ask in: say it in a dialog and go.
            _dialog("First launch: Chromium will be downloaded now, about "
                    "130 MB. It takes a couple of minutes.")
            ok = install_chromium()
            if not ok:
                _dialog("Could not download Chromium. Check the internet "
                        "connection and open the app again.")
            return ok
        return False

    print("")
    print("  The browser used for collecting reviews is not installed yet.")
    answer = input("  Download it now? [Y/n] ").strip().lower()
    if answer in ("n", "no", "N"):
        print("  Skipped. Reviews cannot be collected until it is installed.")
        return False
    return install_chromium()


def diagnose() -> int:
    """Prints the paths the program actually uses. Support needs this."""
    print("")
    print("  Diagnostics")
    print("  " + "-" * 46)
    print(f"  frozen          : {FROZEN}")
    print(f"  program folder  : {ROOT}")
    print(f"  bundle          : {getattr(sys, '_MEIPASS', ROOT)}")

    try:
        from app import config
        print(f"  data folder     : {config.DATA_DIR}")
        print(f"  database        : {config.DB_PATH}")
        print(f"  static files    : {config.BUNDLE_DIR / 'app' / 'static'}")
    except Exception as e:  # noqa: BLE001
        print(f"  config failed   : {type(e).__name__}: {e}")

    print(f"  browsers folder : {BROWSERS_DIR}")
    print(f"  exists          : {BROWSERS_DIR.exists()}")

    paths = _driver_paths()
    print(f"  node driver     : {paths[0] if paths else 'not found'}")
    print(f"  cli.js          : {paths[1] if paths else 'not found'}")

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            exe = p.chromium.executable_path
        print(f"  chromium binary : {exe}")
        print(f"  binary exists   : {Path(exe).exists()}")
    except Exception as e:  # noqa: BLE001
        print(f"  chromium lookup : {type(e).__name__}: {e}")

    ok = chromium_present()
    print("  " + "-" * 46)
    print(f"  parser ready    : {ok}")
    print("")
    return 0 if ok else 1


def open_browser_later(url: str) -> None:
    if os.getenv("OPEN_BROWSER", "1").strip().lower() not in ("1", "true", "yes", "on"):
        return
    threading.Timer(1.8, lambda: webbrowser.open(url)).start()


def main() -> int:
    if "--diagnose" in sys.argv or "--check" in sys.argv:
        return diagnose()
    if "--install-browser" in sys.argv:
        # Same download the first launch offers, but callable on its own:
        # handy when antivirus blocked it, or for a silent install.
        return 0 if install_chromium() else 1

    from app import config

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)

    url = f"http://{config.HOST}:{config.PORT}"

    print("")
    print("  ============================================")
    print("   Yandex reviews analyzer")
    print("  ============================================")
    print(f"   interface : {url}")
    print(f"   data      : {config.DATA_DIR}")
    stop = ("right-click the Dock icon -> Quit" if sys.platform == "darwin"
            else "Ctrl+C or close this window")
    print(f"   stop      : {stop}")
    print("")

    ensure_parser(interactive=sys.stdin is not None and sys.stdin.isatty())

    if not (ROOT / ".env").exists():
        env_example = config.BUNDLE_DIR / ".env.example"
        if env_example.exists():
            try:
                (ROOT / ".env").write_text(
                    env_example.read_text(encoding="utf-8"), encoding="utf-8")
                print("   created .env next to the program")
            except OSError:
                pass

    # Import the app object directly: in a frozen build uvicorn cannot resolve
    # the "app.main:app" string.
    import uvicorn
    from app.main import app

    open_browser_later(url)
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as exc:  # noqa: BLE001
        print("")
        print(f"  Startup failed: {type(exc).__name__}: {exc}")
        print("")
        if _has_console():
            try:
                input("  Press Enter to close ...")
            except EOFError:
                pass
        else:
            _dialog(f"Startup failed: {type(exc).__name__}: {exc}")
        sys.exit(1)
