"""Debug helper: captures the REAL Yandex Maps reviews request.

The collector guesses the internal endpoint. When Yandex changes it, the guess
returns JSON without reviews and the run silently stores nothing. This script
does not guess: it opens the reviews page, records every JSON response the page
itself makes, replays them, and dumps everything to debug/.

Usage:
    python -m app.collectors.debug_yandex 1122975097
    python -m app.collectors.debug_yandex 1122975097 --headless
    python -m app.collectors.debug_yandex 1122975097 --html

All output is ASCII so it survives any Windows console code page.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .. import config
from .yandex import ORG_REVIEWS_URL, USER_AGENT

OUT_DIR = config.BASE_DIR / "debug"

# Responses whose URL looks like this are worth replaying and dumping.
HINTS = ("review", "business", "ugc", "api/")

DOM_PROBE = """
() => {
  const sels = ['[itemprop="review"]', '[class*="review"]',
                '[class*="Review"]', 'article'];
  const out = {};
  for (const s of sels) out[s] = document.querySelectorAll(s).length;
  out.title = document.title;
  out.url = location.href;
  return out;
}
"""


def describe(obj, prefix: str = "", depth: int = 0) -> list[str]:
    """Flattens JSON into readable 'path: value' lines."""
    lines: list[str] = []
    pad = "  " * depth
    if isinstance(obj, dict):
        for key, value in list(obj.items())[:40]:
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                lines.append(f"{pad}{path}: object ({len(value)} keys)")
                if depth < 2:
                    lines.extend(describe(value, path, depth + 1))
            elif isinstance(value, list):
                lines.append(f"{pad}{path}: list of {len(value)}")
                if value and depth < 2:
                    lines.extend(describe(value[0], f"{path}[0]", depth + 1))
            else:
                shown = repr(value)
                if len(shown) > 70:
                    shown = shown[:67] + "..."
                lines.append(f"{pad}{path}: {shown}")
    return lines


def find_reviews(data) -> list | None:
    """Looks for a non-empty list of review-like objects anywhere in the tree."""
    if isinstance(data, dict):
        for key in ("reviews", "items", "results"):
            value = data.get(key)
            if isinstance(value, list) and value:
                return value
        for value in data.values():
            found = find_reviews(value)
            if found:
                return found
    elif isinstance(data, list):
        for value in data[:5]:
            found = find_reviews(value)
            if found:
                return found
    return None


def replay(page, url: str) -> dict | None:
    """Re-requests a recorded URL from inside the page and parses JSON."""
    js = """
    async (u) => {
      try {
        const r = await fetch(u, {credentials: 'include',
                                  headers: {'accept': 'application/json'}});
        const t = await r.text();
        return {status: r.status, body: t};
      } catch (e) { return {status: 0, body: String(e)}; }
    }
    """
    try:
        got = page.evaluate(js, url)
    except Exception as e:
        print(f"    replay failed: {e}")
        return None
    body = got.get("body") or ""
    try:
        return {"status": got.get("status"), "json": json.loads(body)}
    except json.JSONDecodeError:
        return {"status": got.get("status"), "json": None, "text": body[:400]}


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print("usage: python -m app.collectors.debug_yandex <org_id> [--headless] [--html]")
        return 2
    try:
        org_id = int(args[0])
    except ValueError:
        print(f"not a number: {args[0]}")
        return 2

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is not installed. Run install_parser.bat first.")
        return 2

    headless = "--headless" in argv or config.HEADLESS
    save_html = "--html" in argv

    OUT_DIR.mkdir(exist_ok=True)
    seen: list[dict] = []

    print(f"org id   : {org_id}")
    print(f"headless : {headless}")
    print(f"proxy    : {config.PROXY_URL or 'none'}")
    print()

    url = ORG_REVIEWS_URL.format(org_id=org_id)
    print(f"opening  : {url}")

    with sync_playwright() as p:
        launch = {"headless": headless,
                  "args": ["--disable-blink-features=AutomationControlled"]}
        if config.PROXY_URL:
            launch["proxy"] = {"server": config.PROXY_URL}

        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(locale="ru-RU", user_agent=USER_AGENT,
                                  viewport={"width": 1440, "height": 900},
                                  timezone_id="Europe/Moscow")
        ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")

        page = ctx.new_page()

        def on_response(resp):
            try:
                u = resp.url
                ctype = (resp.headers or {}).get("content-type", "")
                if "json" not in ctype.lower():
                    return
                if not any(h in u.lower() for h in HINTS):
                    return
                seen.append({"url": u, "status": resp.status})
            except Exception:
                pass

        page.on("response", on_response)

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)

            # Scroll so the page loads its own reviews instead of us guessing.
            for _ in range(3):
                page.mouse.wheel(0, 2500)
                page.wait_for_timeout(1200)

            probe = page.evaluate(DOM_PROBE)
            print(f"page title : {str(probe.get('title'))[:90]}")
            print(f"final url  : {str(probe.get('url'))[:110]}")
            print("dom nodes  : " + ", ".join(
                f"{k}={v}" for k, v in probe.items() if k not in ("title", "url")))
            print()

            body = page.content().lower()
            if "smartcaptcha" in body or "captcha" in page.url.lower():
                print("CAPTCHA detected - the parser cannot pass it automatically.")
                print("Set HEADLESS=false in .env and solve it once manually,")
                print("or set PROXY_URL to a residential proxy.")
                return 1

            if save_html:
                html_file = OUT_DIR / f"page_{org_id}.html"
                html_file.write_text(page.content(), encoding="utf-8")
                print(f"saved html : {html_file}")
                print()

            unique = []
            seen_urls = set()
            for item in seen:
                if item["url"] not in seen_urls:
                    seen_urls.add(item["url"])
                    unique.append(item)

            print(f"json responses captured: {len(unique)}")
            for i, item in enumerate(unique, 1):
                print(f"  [{i}] {item['status']} {item['url'][:130]}")
            print()

            ok_any = False
            for i, item in enumerate(unique, 1):
                print(f"--- replay [{i}] {item['url'][:110]}")
                got = replay(page, item["url"])
                if got is None:
                    continue
                if got.get("json") is None:
                    print(f"    status {got.get('status')}, not JSON: "
                          f"{str(got.get('text'))[:150]}")
                    continue

                data = got["json"]
                out_file = OUT_DIR / f"api_{org_id}_{i}.json"
                out_file.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
                print(f"    saved: {out_file}")

                for line in describe(data)[:14]:
                    print("    " + line)

                reviews = find_reviews(data)
                if reviews:
                    ok_any = True
                    print(f"    >> {len(reviews)} review objects found here")
                    for line in describe(reviews[0], "review", 2)[:14]:
                        print("    " + line)
                else:
                    print("    >> no review array in this response")
                print()

            # What the collector itself relies on: schema.org microdata in the DOM.
            print("--- DOM microdata (what the collector parses)")
            js_counts = """() => ({
              reviews: document.querySelectorAll('[itemprop="review"]').length,
              bodies: document.querySelectorAll('[itemprop="reviewBody"]').length,
              ratings: document.querySelectorAll('[itemprop="ratingValue"]').length
            })"""
            counts = page.evaluate(js_counts)
            print(f"    itemprop=review     : {counts.get('reviews')}")
            print(f"    itemprop=reviewBody : {counts.get('bodies')}")
            print(f"    itemprop=ratingValue: {counts.get('ratings')}")
            dom_file = OUT_DIR / f"dom_{org_id}.json"
            dom_file.write_text(json.dumps(counts, ensure_ascii=False, indent=2),
                                encoding="utf-8")
            print(f"    saved: {dom_file}")
            if counts.get("reviews"):
                ok_any = True
            print()

            print("=" * 60)
            if ok_any:
                print("RESULT: reviews are present on the page.")
                print("        DOM microdata is available, the collector should work.")
                print("        If it still returns 0, send debug/dom_<id>.json.")
            else:
                print("RESULT: no reviews found in the DOM either.")
                print("        Either the page needs a different flow, or this IP")
                print("        is being served a stripped version. Try again with")
                print("        HEADLESS=false to watch what happens.")
            print(f"all files are in: {OUT_DIR}")
            return 0
        finally:
            try:
                ctx.close()
                browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
