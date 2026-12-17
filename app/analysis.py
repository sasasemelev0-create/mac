"""Aspect taxonomy and rule-based extraction.

This file is plain ASCII on purpose; all Russian wording lives in
app/data/taxonomy.json.

Polarity is taken from the review rating (1-2 negative, 3 neutral,
4-5 positive): free, deterministic and immune to sarcasm. The LLM is
used only to assign aspects ("what people praise / complain about").
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "taxonomy.json"

# Cyrillic letter ranges written as escapes so the source stays ASCII.
_WORD_START = r"(?<![0-9a-z\u0430-\u044f\u0451])"
_QUOTES_RE = re.compile("[\u00ab\u00bb\"']+")

POLARITIES = ("pos", "neg", "neu")


# Used when taxonomy.json is missing or damaged: the interface keeps working
# with plain keys instead of answering every request with a bare 500.
_FALLBACK = {
    "aspects": [],
    "negators": [],
    "csv": {},
}


@lru_cache(maxsize=1)
def _data() -> dict:
    try:
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"[analysis] {DATA_FILE} is missing - using built-in defaults")
        return dict(_FALLBACK)
    except json.JSONDecodeError as e:
        print(f"[analysis] {DATA_FILE} is damaged ({e}) - using built-in defaults")
        return dict(_FALLBACK)


@lru_cache(maxsize=1)
def _negator_re() -> re.Pattern:
    words = sorted(_data().get("negators", []), key=len, reverse=True)
    if not words:
        return re.compile(r"$^")
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b")


def aspects() -> list[dict]:
    return _data().get("aspects", [])


def aspect_keys() -> list[str]:
    return [a["key"] for a in aspects()]


@lru_cache(maxsize=1)
def aspect_labels() -> dict[str, str]:
    return {a["key"]: a["label"] for a in aspects()}


def csv_config() -> dict:
    return _data().get("csv", {})


def rating_polarity(rating) -> str:
    if rating is None:
        return "neu"
    if rating >= 4:
        return "pos"
    if rating <= 2:
        return "neg"
    return "neu"


def clean_text(text: str) -> str:
    """Drops quotes and unifies yo/ye so keyword matching stays stable."""
    s = _QUOTES_RE.sub("", text or "")
    return s.replace("\u0451", "\u0435").replace("\u0401", "\u0415")


@lru_cache(maxsize=512)
def _word_re(word: str) -> re.Pattern:
    return re.compile(_WORD_START + re.escape(word))


def _hits(text: str, words) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for w in words:
        for m in _word_re(w).finditer(text):
            out.append((w, m.start()))
    return out


def _is_negated(text: str, idx: int) -> bool:
    window = text[max(0, idx - 24):idx]
    return bool(_negator_re().search(window))


def _sentence_polarity(sentence: str, fallback: str) -> str:
    """Marker words win over the overall rating.

    A negator before a marker flips it: "no scratches" is praise,
    "did not like it" is criticism.
    """
    s = " " + sentence.lower().replace("\u0451", "\u0435") + " "
    neg = pos = 0

    for _w, i in _hits(s, _data().get("neg_words", [])):
        if _is_negated(s, i):
            pos += 1
        else:
            neg += 1

    for _w, i in _hits(s, _data().get("pos_words", [])):
        if _is_negated(s, i):
            neg += 1
        else:
            pos += 1

    if neg > pos:
        return "neg"
    if pos > neg:
        return "pos"
    return fallback


def extract_aspects_rules(text: str, rating) -> list[dict]:
    """Dictionary-based extraction. Returns [{aspect, polarity, quote}].

    One aspect per sentence, picking the keyword that occurs earliest so
    that "transfer waited 40 minutes" lands on transfer, not on speed.
    """
    if not text:
        return []

    base = rating_polarity(rating)
    norm = clean_text(text)
    sentences = [x.strip() for x in re.split(r"[.!?;\n]+", norm) if x.strip()]
    if not sentences:
        return []

    found: dict[str, dict] = {}

    for sent in sentences:
        low = " " + sent.lower() + " "
        matches: list[tuple[int, str]] = []
        for aspect in aspects():
            positions = [low.find(kw) for kw in aspect["keywords"] if kw in low]
            if positions:
                matches.append((min(positions), aspect["key"]))

        matches.sort()
        for _pos, key in matches:
            if key in found:
                continue
            quote = sent.strip()
            if len(quote) > 220:
                quote = quote[:217].rsplit(" ", 1)[0] + "..."
            if len(quote) < 12:
                break
            found[key] = {
                "aspect": key,
                "polarity": _sentence_polarity(sent, base),
                "quote": quote,
            }
            break

    return list(found.values())


def apply_aspects(review_id: str, text: str, rating, text_hash: str,
                  use_llm: bool) -> str:
    """Analyzes one review and stores the result. Returns the engine used."""
    from . import db, llm

    valid_keys = set(aspect_keys())
    found: list[dict] = []
    engine = "rules"

    if use_llm and llm.is_available():
        try:
            found = llm.analyze_one(text, rating)
            engine = "llm"
        except Exception:
            found = []

    if not found:
        found = extract_aspects_rules(text, rating)
        engine = "rules"

    clean = [
        a for a in found
        if a.get("aspect") in valid_keys and a.get("polarity") in POLARITIES
    ]
    db.save_aspects(review_id, text_hash, clean, engine)
    return engine
