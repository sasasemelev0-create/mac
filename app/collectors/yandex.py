"""Real Yandex Maps review collector.

How it works
  Yandex renders the reviews page server-side and marks every review up with
  schema.org microdata (itemprop="review"). There is no separate JSON endpoint
  for reviews any more: /maps/api/business/fetchReviews answers with a CSRF
  token only, and the page does not issue any XHR that carries the reviews.
  So the reviews are read straight from the DOM, using the microdata that the
  page itself publishes for search engines. That markup is far more stable than
  CSS class names, which change every few weeks.

  Verified against a real page: [itemprop="review"] matched 50 nodes on
  https://yandex.by/maps/org/v_park/1514067834/reviews/ (page 1).

WARNING
  * Scraping violates the Yandex Maps terms of service. Compliance with the ToS
    and local law (personal data of review authors) is the operator's duty.
  * Data-centre IPs usually trigger SmartCaptcha. Use a residential proxy
    (PROXY_URL) or solve it once with HEADLESS=false.
  * The collector fails loudly instead of silently returning zero reviews.

Requires: pip install -r requirements-parser.txt
          python -m playwright install chromium
"""
from __future__ import annotations

import re

from .. import config
from .base import CollectorError, FetchResult, text_hash

ORG_REVIEWS_URL = "https://yandex.ru/maps/org/{org_id}/reviews/"

# Reads every review block on the current page. Values come either from a
# `content` attribute (meta tags) or from the visible text, whichever exists.
PARSE_JS = r"""
() => {
  const txt = (el) => (el ? (el.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const val = (el) => {
    if (!el) return '';
    const c = el.getAttribute && el.getAttribute('content');
    return (c !== null && c !== '') ? c.trim() : txt(el);
  };
  const nodes = Array.from(document.querySelectorAll('[itemprop="review"]'));
  return nodes.map((n) => {
    const authorEl = n.querySelector('[itemprop="author"]');
    const nameEl = (authorEl && authorEl.querySelector('[itemprop="name"]')) ||
                   n.querySelector('[itemprop="name"]');
    // A long review is wrapped in .spoiler-view__text and only the four-line
    // preview is rendered; the container inside it is the element that holds
    // the whole text once expanded. Reading reviewBody instead would glue the
    // "more" label onto the cut sentence.
    const boxEl = n.querySelector('[class*="spoiler-view__text"]');
    const bodyEl = n.querySelector('[class*="spoiler-view__text-container"]') ||
                   n.querySelector('[itemprop="reviewBody"]') ||
                   n.querySelector('[itemprop="description"]') ||
                   n.querySelector('[class*="reviewer-view"]') ||
                   n.querySelector('[class*="review-text"]');
    // Still folded after the expand pass: the text below is a preview only.
    // The class alone is not enough: short reviews keep _collapsed on a box
    // that has nothing to fold and no "more" control at all (see P3 parking,
    // 4 reviews of 19 characters each). A real preview always has the control.
    const expander = n.querySelector('.business-review-view__expand') ||
                     (boxEl && boxEl.querySelector('[role="button"]'));
    const truncated = !!(boxEl && boxEl.className.indexOf('_collapsed') !== -1 && expander);
    const ratingEl = n.querySelector('[itemprop="ratingValue"]') ||
                     n.querySelector('[class*="rating-value"]');
    const dateEl = n.querySelector('[itemprop="datePublished"]') ||
                   n.querySelector('meta[itemprop="datePublished"]');

    let rid = n.getAttribute('data-review-id') || n.getAttribute('id') || '';
    rid = rid.replace(/^review-/, '');

    // <meta itemprop="author" content="..."> has no children, so val() is used.
    let author = val(nameEl);
    if (!author) author = val(authorEl);

    return {
      id: rid,
      rating: val(ratingEl),
      text: txt(bodyEl),
      author: author,
      date: val(dateEl),
      truncated: truncated
    };
  });
}
"""

# Presses the "show more" control if present. Returns true when it clicked.
# Yandex collapses long reviews behind a "more" link and, worse, the collapsed
# text is what ends up in reviewBody - the stored review would end mid-sentence
# with that label glued to it. Clicking the link first fixes it at the source.
EXPAND_JS = r"""
() => {
  const LABELS = ['\u0435\u0449\u0451', '\u0435\u0449\u0435',
                  '\u043f\u043e\u043a\u0430\u0437\u0430\u0442\u044c \u043f\u043e\u043b\u043d\u043e\u0441\u0442\u044c\u044e'];
  const labelOf = (el) => {
    const text = (el.textContent || '').trim().toLowerCase();
    if (LABELS.indexOf(text) !== -1) return text;
    const aria = (el.getAttribute('aria-label') || '').trim().toLowerCase();
    if (LABELS.indexOf(aria) !== -1) return aria;
    return '';
  };

  let clicked = 0;
  for (const node of document.querySelectorAll('[itemprop="review"]')) {
    const body = node.querySelector('[itemprop="reviewBody"]') || node;
    const cands = Array.from(body.querySelectorAll('button, [role="button"], span, a'))
      .filter((el) => labelOf(el));
    if (!cands.length) continue;

    // Yandex nests the real control inside a wrapper that repeats the same
    // label: clicking the wrapper does nothing at all. The innermost element
    // - the one with no labelled child - is the clickable one.
    const leaves = cands.filter((el) => !Array.from(el.children)
      .some((c) => labelOf(c)));
    (leaves.pop() || cands.pop()).click();
    clicked++;
  }
  return clicked;
}
"""

# The click above may still miss a newer markup: cut the label out of the text.
TAIL_MORE_RE = re.compile(
    r"\s*(?:\.{2,}|\u2026)?\s*"
    r"(?:\u0415\u0449\u0451|\u0435\u0449\u0451|\u0415\u0449\u0435|\u0435\u0449\u0435)"
    r"\s*$",
    re.IGNORECASE,
)


def _clean_text(text: str) -> str:
    """Drops the trailing expander label left by a collapsed review."""
    out = TAIL_MORE_RE.sub("", text or "").strip()
    return re.sub(r"[\s\u00a0]{2,}", " ", out)


SHOW_MORE_JS = r"""
() => {
  // Cyrillic kept as escapes so this file stays pure ASCII.
  // Narrow on purpose: a bare "\u0435\u0449\u0451" is the review expander, not a pager,
  // and "\u041d\u0430\u043f\u0438\u0441\u0430\u0442\u044c \u043e\u0442\u0437\u044b\u0432" would open a form.
  const words = /\u043f\u043e\u043a\u0430\u0437\u0430\u0442\u044c \u0435\u0449\u0451|\u043f\u043e\u043a\u0430\u0437\u0430\u0442\u044c \u0435\u0449\u0435|\u0435\u0449\u0451 \u043e\u0442\u0437\u044b\u0432|\u0435\u0449\u0435 \u043e\u0442\u0437\u044b\u0432|load more/i;
  const skip = /\u043d\u0430\u043f\u0438\u0441\u0430\u0442\u044c|\u043e\u0442\u0432\u0435\u0442\u0438\u0442\u044c/i;
  const candidates = Array.from(document.querySelectorAll('button, a[role="button"], [class*="show-more"]'));
  for (const el of candidates) {
    const text = el.textContent || '';
    if (el.disabled || skip.test(text)) continue;
    if (words.test(text)) { el.click(); return true; }
  }
  return false;
}
"""

# Falls back to scrolling: the reviews list also loads on reaching the bottom.
BOUNCE_JS = r"""
() => {
  // A stalled list resumes after going back to the top and down again: the
  // panel re-checks its virtual window and asks for the next batch.
  const scrollers = new Set();
  for (const node of document.querySelectorAll('[itemprop="review"]')) {
    let el = node.parentElement;
    while (el && el !== document.body) {
      const cs = getComputedStyle(el);
      if (/(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 20) scrollers.add(el);
      el = el.parentElement;
    }
  }
  for (const el of scrollers) el.scrollTop = 0;
  window.scrollTo(0, 0);
  return scrollers.size;
}
"""

SCROLL_JS = r"""
() => {
  // Yandex keeps the review list in its own scrollable panel and loads the next
  // batch only when that panel reaches the bottom. Scrolling the window does
  // nothing to it: the panel keeps its scrollTop, no request goes out, and the
  // collector stops at the first 50 reviews - one page.
  const scrollers = new Set();
  for (const node of document.querySelectorAll('[itemprop="review"]')) {
    let el = node.parentElement;
    while (el && el !== document.body) {
      const cs = getComputedStyle(el);
      if (/(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 20) {
        scrollers.add(el);
      }
      el = el.parentElement;
    }
  }
  for (const el of scrollers) el.scrollTop = el.scrollHeight;
  // Harmless on layouts that do scroll the page itself.
  window.scrollTo(0, document.body.scrollHeight);
  return scrollers.size;
}
"""

COUNT_JS = '() => document.querySelectorAll(\'[itemprop="review"]\').length'

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")

# Safety net only: the loop normally ends when the list stops growing.
MAX_PAGES = 500

# How many consecutive rounds without new reviews count as "the end".
MAX_STALLS = 3  # stalled rounds before the list counts as finished


def _dig(obj, *paths, default=None):
    """Returns the first non-empty value along the given dotted paths."""
    for path in paths:
        cur = obj
        ok = True
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                ok = False
                break
        if ok and cur not in (None, "", [], {}):
            return cur
    return default


def _parse_rating(raw) -> int | None:
    try:
        value = int(round(float(str(raw).replace(",", ".").strip())))
    except (TypeError, ValueError):
        return None
    return max(1, min(5, value))


def _normalize_review(raw: dict, org_id: int) -> dict | None:
    """Converts one DOM-scraped review into our storage shape."""
    text = _clean_text(raw.get("text") or "")
    author = (raw.get("author") or "").strip()
    date = (raw.get("date") or "").strip()
    rating = _parse_rating(raw.get("rating"))

    rid = str(raw.get("id") or "").strip()
    if not rid:
        # No stable id in the markup: derive one so repeat runs update, not duplicate.
        rid = "h" + text_hash(f"{author}|{date}|{text}")[:20]
    if not rid:
        return None

    return {
        "id": f"ya_{rid}",
        "org_id": org_id,
        "author": author[:120],
        "rating": rating,
        "text": text,
        "published_at": date,
        "likes": 0,
        "business_reply": None,
        "text_hash": text_hash(text),
    }


REVIEW_COUNT_JS = "() => document.querySelectorAll('[itemprop=\"review\"]').length"

# The page header states the real number: "547 \u043e\u0442\u0437\u044b\u0432\u043e\u0432".
# Cyrillic stays as escapes so this file is pure ASCII.
TOTAL_JS = r"""
() => {
  const rx = /(\d[\d\s\u00a0]{0,8})\s*\u043e\u0442\u0437\u044b\u0432/i;
  const nodes = document.querySelectorAll('h2, [class*="card-section-header__title"]');
  let best = 0;
  for (const el of nodes) {
    const text = (el.textContent || '').replace(/\u00a0/g, ' ');
    if (text.length > 60) continue;
    const m = rx.exec(text);
    if (!m) continue;
    const n = parseInt(m[1].replace(/\D/g, ''), 10);
    if (n > best) best = n;
  }
  return best;
}
"""


def _read_total(page) -> int:
    """Total review count shown in the page header, 0 when it is not there."""
    try:
        return int(page.evaluate(TOTAL_JS) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _review_count(page) -> int:
    """How many review cards the page currently holds."""
    try:
        return int(page.evaluate(REVIEW_COUNT_JS) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _scroll_and_wait(page, before: int, timeout_ms: int = 10000) -> bool:
    """Scrolls the list panel and waits for the next batch to arrive.

    Returns True when new cards appeared. The wait is a poll rather than a
    fixed sleep: one batch can take anywhere from half a second to several
    seconds, and a fixed pause either wastes time or, when it is too short,
    ends the collection far before the list does.
    """
    try:
        page.evaluate(SCROLL_JS)
    except Exception:  # noqa: BLE001
        return False
    waited = 0
    while waited < timeout_ms:
        page.wait_for_timeout(400)
        waited += 400
        if _review_count(page) > before:
            page.wait_for_timeout(400)  # let the batch finish rendering
            return True
    return False


def _expand_all(page, rounds: int = 6) -> int:
    """Opens every collapsed review, including ones rendered late."""
    total = 0
    for _ in range(rounds):
        opened = _expand_collapsed(page)
        total += opened
        if not opened:
            break
        page.wait_for_timeout(900)  # the text arrives a moment later
    return total


def _expand_collapsed(page) -> int:
    """Clicks every "more" control on the page; returns how many were found."""
    try:
        return int(page.evaluate(EXPAND_JS) or 0)
    except Exception:  # noqa: BLE001
        # A markup change must not abort the whole run: the text is then
        # stored as the preview it is, and the warning below says so.
        return 0


class YandexCollector:
    name = "yandex"

    def __init__(self) -> None:
        self.headless = config.HEADLESS
        self.proxy = config.PROXY_URL
        self.max_reviews = config.MAX_REVIEWS_PER_ORG
        self.delay = config.PAGE_DELAY_SEC

    def fetch_reviews(self, org: dict, progress=None) -> FetchResult:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise CollectorError(
                "Playwright is not installed for this environment. "
                "Run install_parser.bat in the project folder."
            )

        org_id = int(org["id"])
        collected: dict[str, dict] = {}
        folded_ids: set[str] = set()  # reviews whose text is only a preview

        with sync_playwright() as p:
            launch_kwargs = {"headless": self.headless,
                             "args": ["--disable-blink-features=AutomationControlled"]}
            if self.proxy:
                launch_kwargs["proxy"] = {"server": self.proxy}

            try:
                browser = p.chromium.launch(**launch_kwargs)
            except Exception as e:  # noqa: BLE001
                # The raw Playwright log is thousands of characters of Chromium
                # arguments; users need the cause, not the command line.
                text = str(e).lower()
                if "executable doesn't exist" in text or "not found" in text:
                    reason = "Chromium is not installed: run start.bat"
                elif "libnspr4" in text or "shared libraries" in text:
                    reason = "Chromium is missing system libraries"
                elif "target closed" in text or "has been closed" in text:
                    reason = ("Chromium could not start: run start.bat, "
                              "or antivirus is blocking it")
                else:
                    reason = f"Chromium failed to start ({type(e).__name__})"
                raise CollectorError(reason)

            ctx = browser.new_context(
                locale="ru-RU",
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
                timezone_id="Europe/Moscow",
            )
            ctx.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
            page = ctx.new_page()

            try:
                page.goto(ORG_REVIEWS_URL.format(org_id=org_id),
                          wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3000)

                body = page.content().lower()
                if "smartcaptcha" in body or "captcha" in page.url.lower():
                    raise CollectorError(
                        "Yandex served a SmartCaptcha. Options: set PROXY_URL to a "
                        "residential proxy, set HEADLESS=false and solve it manually, "
                        "or wait and retry later."
                    )
                if "404" in page.title():
                    raise CollectorError(f"Organization {org_id} not found on Yandex Maps")

                # How many reviews the page says there are. Without it the bar
                # could only creep towards the end, and the loop had no way to
                # tell "all loaded" from "stalled".
                total = _read_total(page)

                stalls = 0
                for page_num in range(1, MAX_PAGES + 1):
                    # Open the reviews that arrived with this batch: each is a
                    # four-line preview until its "more" control is clicked.
                    # Only new cards carry the control, so this costs about one
                    # click per review overall - not one per review per round.
                    _expand_all(page, rounds=2)

                    for raw in page.evaluate(PARSE_JS) or []:
                        rev = _normalize_review(raw, org_id)
                        if not rev:
                            continue
                        collected[rev["id"]] = rev
                        if raw.get("truncated"):
                            # Keyed by the stored id, not the DOM one: the two
                            # differ when the page carries no review id at all.
                            folded_ids.add(rev["id"])
                        else:
                            folded_ids.discard(rev["id"])

                    if progress:
                        if total:
                            # The page said how many there are, so the bar is
                            # proportional to what is actually left.
                            progress(min(0.97, 0.95 * len(collected) / total))
                        else:
                            # Without a known total the bar can only approach
                            # the end asymptotically: 50% at 200 reviews,
                            # 75% at 600, 90% at 1800.
                            frac = 1.0 - 1.0 / (1.0 + len(collected) / 200.0)
                            progress(min(0.97, frac))

                    if self.max_reviews and len(collected) >= self.max_reviews:
                        break
                    # Everything the page promised is here: no point scrolling
                    # into the void for three more rounds.
                    if total and len(collected) >= total:
                        break

                    # A pager button first, for layouts that still have one.
                    try:
                        page.evaluate(SHOW_MORE_JS)
                    except Exception:  # noqa: BLE001
                        pass

                    # Scrolling is what matters: the current layout has no
                    # button at all and appends the next 50 reviews only when
                    # the list panel reaches its bottom.
                    if _scroll_and_wait(page, _review_count(page)):
                        stalls = 0
                        page.wait_for_timeout(int(max(self.delay, 0.5) * 1000))
                        continue

                    # Nothing arrived. It is too early to call the list finished:
                    # Yandex routinely pauses for a batch or two and then keeps
                    # going. Bounce to the top and try again before giving up.
                    stalls += 1
                    if stalls >= MAX_STALLS:
                        break
                    try:
                        page.evaluate(BOUNCE_JS)
                    except Exception:  # noqa: BLE001
                        pass
                    page.wait_for_timeout(1200)

                # Final sweep. The last batch is parsed the moment it lands,
                # and the text of a review clicked open arrives a little later,
                # so a few entries would keep the preview. Re-open and re-read
                # once the whole list is in place - that is also what makes the
                # "preview only" warning trustworthy.
                if _expand_all(page, rounds=3):
                    page.wait_for_timeout(1200)
                for raw in page.evaluate(PARSE_JS) or []:
                    rev = _normalize_review(raw, org_id)
                    if not rev:
                        continue
                    collected[rev["id"]] = rev
                    if raw.get("truncated"):
                        folded_ids.add(rev["id"])
                    else:
                        folded_ids.discard(rev["id"])
                if progress:
                    progress(0.99)

                reviews = list(collected.values())
                if self.max_reviews:
                    reviews = reviews[: self.max_reviews]

                if not reviews:
                    self._dump_failure(page, org_id)

                # A review that stayed folded holds a cut-off sentence. Say it
                # out loud: otherwise the loss is invisible until someone reads
                # the stored text and finds it ends mid-word.
                cut = [r for r in reviews if r["id"] in folded_ids]
                if cut:
                    print(f"[collector] org {org_id}: {len(cut)} reviews kept a "
                          f"preview only - the expander did not open")

                # The page says there are more reviews than the list gave up.
                # Yandex stops the default list at 600 cards (twelve batches of
                # fifty): the rest are reachable only through the aspect filters,
                # which are a separate list with their own order. Say it out
                # loud, and do not call the dump full - a partial dump must not
                # drive deletions.
                short = bool(total and len(reviews) < total)
                if short:
                    print(f"[collector] org {org_id}: {len(reviews)} of {total} "
                          f"reviews - the list stopped before the end")

                return FetchResult(reviews=reviews, complete=not short,
                                   reviews_total=total or len(reviews))
            finally:
                try:
                    ctx.close()
                    browser.close()
                except Exception:
                    pass

    @staticmethod
    def _dump_failure(page, org_id: int) -> None:
        """Keeps the evidence when a page yields nothing, instead of a bare zero."""
        try:
            import json
            out_dir = config.BASE_DIR / "debug"
            out_dir.mkdir(exist_ok=True)
            try:
                (out_dir / f"auto_{org_id}.html").write_text(
                    page.content(), encoding="utf-8")
            except Exception:
                pass
            probe = page.evaluate(
                "() => ({title: document.title, url: location.href, "
                "reviews: document.querySelectorAll('[itemprop=\"review\"]').length, "
                "bodyLen: document.body ? document.body.innerHTML.length : 0})")
            (out_dir / f"auto_{org_id}.json").write_text(
                json.dumps(probe, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[yandex] nothing parsed for {org_id}, "
                  f"evidence saved to debug/auto_{org_id}.*")
        except Exception:
            pass
