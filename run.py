#!/usr/bin/env python3
"""Entry point: python run.py"""
import os
import threading
import webbrowser

import uvicorn
from dotenv import load_dotenv

load_dotenv()

HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
OPEN_BROWSER = os.getenv("OPEN_BROWSER", "1").strip().lower() in ("1", "true", "yes", "on")

if __name__ == "__main__":
    url = f"http://{HOST}:{PORT}"
    print("")
    print(f"  Yandex reviews analyzer -> {url}")
    print("  Stop with Ctrl+C")
    print("")
    if OPEN_BROWSER:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="info")
