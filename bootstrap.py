#!/usr/bin/env python3
"""Installer and launcher for the reviews analyzer.

Why this file exists: batch files cannot report why ``python -m venv`` failed,
and on Windows it fails for many reasons (Microsoft Store build, antivirus,
leftover .venv, read-only folder). All of that logic lives here instead, where
the real error message can be printed and a fallback can be applied.

Usage:
    python bootstrap.py              set up and start the server
    python bootstrap.py --diagnose   print environment details only
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
MIN_VERSION = (3, 10)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BAD_PYTHON = 2


def say(msg: str = "") -> None:
    print(msg, flush=True)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


# Network settings that may be placed in .env to speed up downloads.
MIRROR_KEYS = ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PLAYWRIGHT_DOWNLOAD_HOST")


def net_env() -> dict:
    """Reads optional mirror settings from .env so pip/playwright honour them."""
    env = os.environ.copy()
    env_file = ROOT / ".env"
    if not env_file.exists():
        return env
    try:
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key in MIRROR_KEYS and value.strip():
                env[key] = value.strip()
    except Exception:
        pass
    return env


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=str(ROOT), text=True, errors="replace", env=net_env(),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )


def deps_ok(python: Path | str) -> bool:
    r = run([str(python), "-c", "import fastapi, uvicorn, httpx"])
    return r.returncode == 0


def remove_venv() -> None:
    if VENV.exists():
        say("      removing the existing .venv ...")
        shutil.rmtree(VENV, ignore_errors=True)


def server_port() -> int:
    """Reads PORT from .env so the banner shows the real address."""
    env_file = ROOT / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("PORT="):
                    return int(line.split("=", 1)[1].strip() or 8000)
        except Exception:
            pass
    return 8000


def create_venv() -> bool:
    """Creates .venv, retrying once after wiping a broken folder."""
    last_output = ""
    for attempt in (1, 2):
        if attempt == 2:
            remove_venv()
        say(f"      creating virtual environment (attempt {attempt}) ...")
        r = run([sys.executable, "-m", "venv", str(VENV)])
        if r.returncode == 0 and venv_python().exists():
            return True
        last_output = (r.stdout or "").strip()

    say()
    say("      The venv module reported:")
    if last_output:
        for line in last_output.splitlines()[:15]:
            say("        " + line)
    else:
        say("        (no output at all - the interpreter probably did nothing)")
    return False


def pip_install(python: Path | str, user: bool = False) -> bool:
    cmd = [str(python), "-m", "pip", "install", "--quiet",
           "--disable-pip-version-check"]
    if user:
        cmd.append("--user")
    cmd += ["-r", str(REQUIREMENTS)]

    r = run(cmd)
    if r.returncode == 0:
        return True

    say()
    say("      pip reported:")
    output = (r.stdout or "").strip()
    for line in output.splitlines()[-15:]:
        say("        " + line)
    return False


PARSER_REQ = ROOT / "requirements-parser.txt"
PARSER_MARKER = ROOT / ".parser_ready"


def parser_imports(python: Path | str) -> bool:
    r = run([str(python), "-c", "import playwright"])
    return r.returncode == 0


def chromium_launches(python: Path | str) -> bool:
    """Actually starts the browser once: the only trustworthy check."""
    code = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    b = p.chromium.launch(args=['--no-sandbox'])\n"
        "    b.close()\n"
        "print('CHROMIUM_OK')\n"
    )
    try:
        r = subprocess.run([str(python), "-c", code], cwd=str(ROOT), text=True,
                           errors="replace", env=net_env(), timeout=180,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return False
    return "CHROMIUM_OK" in (r.stdout or "")


def ensure_parser(python: Path | str) -> bool:
    """Installs Playwright + Chromium once, so start.bat is the only entry point.

    Returns False when the parser cannot be installed. That is not fatal: the
    interface still opens and explains what is missing.
    """
    if PARSER_MARKER.exists() and parser_imports(python):
        say("      parser already installed, skipping")
        return True

    if not PARSER_REQ.exists():
        say("      requirements-parser.txt is missing, skipping")
        return False

    say("      installing playwright (a few MB) ...")
    try:
        r = subprocess.run([str(python), "-m", "pip", "install",
                            "--disable-pip-version-check", "-q",
                            "-r", str(PARSER_REQ)],
                           cwd=str(ROOT), text=True, errors="replace",
                           env=net_env(), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
    except OSError as e:
        say(f"      cannot run pip: {e}")
        say("      the interpreter is missing - delete .venv and rerun start.bat")
        return False
    if r.returncode != 0 or not parser_imports(python):
        tail = (r.stdout or "").strip().splitlines()[-3:]
        say("      playwright could not be installed: " + " | ".join(tail))
        say("      run start.bat fast  (uses public mirrors)")
        return False

    if chromium_launches(python):
        PARSER_MARKER.write_text("ready", encoding="utf-8")
        say("      chromium is ready")
        return True

    say("      downloading chromium (about 130 MB, one time) ...")
    try:
        r = subprocess.run([str(python), "-m", "playwright", "install", "chromium"],
                           cwd=str(ROOT), text=True, errors="replace",
                           env=net_env(), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT)
    except OSError as e:
        say(f"      cannot start playwright: {e}")
        return False
    if r.returncode != 0:
        say("      chromium download failed")
        say("      run start.bat fast  (uses public mirrors)")
        return False

    if chromium_launches(python):
        PARSER_MARKER.write_text("ready", encoding="utf-8")
        say("      chromium is ready")
        return True

    say("      chromium installed but does not start on this system")
    say("      the interface will open, the parser will report the reason")
    return False


def diagnose() -> int:
    say("============================================")
    say("  Diagnostics")
    say("============================================")
    say()
    say(f"  platform      : {platform.platform()}")
    say(f"  python        : {sys.version.split()[0]}")
    say(f"  interpreter   : {sys.executable}")
    say(f"  architecture  : {platform.machine()}")
    say(f"  project dir   : {ROOT}")
    say(f"  writable dir  : {os.access(ROOT, os.W_OK)}")
    say(f"  requirements  : {REQUIREMENTS.exists()}")
    say(f"  taxonomy file : {(ROOT / 'app' / 'data' / 'taxonomy.json').exists()}")
    say()

    try:
        usage = shutil.disk_usage(str(ROOT))
        say(f"  free disk     : {usage.free // (1024 * 1024)} MB")
    except Exception as e:
        say(f"  free disk     : unknown ({e})")

    say()
    vp = venv_python()
    say(f"  .venv folder  : {VENV.exists()}")
    say(f"  .venv python  : {vp.exists()}")
    if vp.exists():
        r = run([str(vp), "-c", "import sys; print(sys.version.split()[0])"])
        say(f"  .venv version : {(r.stdout or '').strip()}")
        say(f"  deps installed: {deps_ok(vp)}")
    say()
    say("  Installed modules available to the base interpreter:")
    r = run([sys.executable, "-m", "pip", "list", "--format=columns"])
    for line in (r.stdout or "").splitlines():
        low = line.lower()
        if low.startswith(("fastapi", "uvicorn", "httpx", "pydantic", "dotenv", "python-dotenv")):
            say("        " + line.strip())
    say()
    say("  Send this output together with a description of the problem.")
    return EXIT_OK


def main() -> int:
    if "--diagnose" in sys.argv:
        return diagnose()

    say("============================================")
    say("  Yandex reviews analyzer")
    say("  bootstrap build 2.0")
    say("============================================")
    say()

    if sys.version_info < MIN_VERSION:
        say(f"ERROR: Python {MIN_VERSION[0]}.{MIN_VERSION[1]}+ is required, "
            f"but this is {sys.version.split()[0]}.")
        say(f"       interpreter: {sys.executable}")
        say("       Install a newer Python from https://www.python.org/downloads/")
        return EXIT_BAD_PYTHON

    say(f"  python {sys.version.split()[0]} at {sys.executable}")
    say()

    if not REQUIREMENTS.exists():
        say("ERROR: requirements.txt not found.")
        say("       The archive was extracted incorrectly - extract the whole")
        say("       folder, not just some of its files.")
        return EXIT_FAILED

    say("[1/4] Preparing environment ...")

    python = venv_python()
    used_venv = False

    if python.exists():
        used_venv = True
        if deps_ok(python):
            say("      using the existing .venv")
        else:
            say("      .venv found, dependencies are missing")
    else:
        say("      no .venv yet")
        if create_venv():
            python = venv_python()
            used_venv = True
        else:
            say()
            say("      Could not create a virtual environment.")
            say("      Falling back to a per-user install (no venv).")
            say()
            python = sys.executable

    say()
    say("[2/4] Installing dependencies ...")

    if used_venv:
        ok = pip_install(python)
        if not ok:
            say()
            say("      Retrying inside a freshly created .venv ...")
            remove_venv()
            if create_venv():
                python = venv_python()
                used_venv = True
                ok = pip_install(python)
            if not ok:
                say("      Falling back to a per-user install (no venv).")
                python = sys.executable
                used_venv = False
                ok = pip_install(python, user=True)
    else:
        ok = pip_install(python, user=True)

    if not ok or not deps_ok(python):
        say()
        say("ERROR: dependencies could not be installed.")
        say()
        say("  Most common causes:")
        say("    - no internet access or a proxy is required")
        say("    - antivirus blocking pip")
        say("    - pip is too old: run  python -m pip install --upgrade pip")
        say()
        say("  Run this to see the details:  python bootstrap.py --diagnose")
        return EXIT_FAILED

    if not (ROOT / ".env").exists() and (ROOT / ".env.example").exists():
        shutil.copyfile(ROOT / ".env.example", ROOT / ".env")
        say("      created .env from .env.example")

    say()
    say("[3/4] Checking the parser (Playwright + Chromium) ...")
    if ensure_parser(python):
        say("      real Yandex collection is available")
    else:
        say("      parser is not ready - the interface will explain how to fix it")

    say()
    say("[4/4] Starting the server ...")
    say()
    say(f"      URL   : http://127.0.0.1:{server_port()}")
    say("      Stop  : Ctrl+C")
    say()

    env = net_env()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        return subprocess.call([str(python), str(ROOT / "run.py")], env=env,
                               cwd=str(ROOT))
    except KeyboardInterrupt:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
