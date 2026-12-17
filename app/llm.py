"""LLM client for any OpenAI-compatible chat completions API.

Works with Groq, Google AI Studio, OpenRouter, Cerebras, Mistral,
Together and local Ollama/LM Studio: only BASE_URL, MODEL and API_KEY
change. See README, section "Free LLM".
"""
from __future__ import annotations

import json
import re

import httpx

from . import config
from .analysis import aspect_keys, aspects

SYSTEM_PROMPT = (
    "You are an analyst of customer reviews about airport parking lots. "
    "For every review you identify the aspects that were mentioned and the "
    "polarity of each. Reply with valid JSON only, no markdown, no comments."
)


def _cfg() -> dict:
    return config.llm_config()


def is_available() -> bool:
    c = _cfg()
    return bool(c["enabled"] and c["api_key"] and c["base_url"] and c["model"])


def _aspects_desc() -> str:
    lines = []
    for a in aspects():
        lines.append(f'- "{a["key"]}": {a.get("hint", "")}')
    return "\n".join(lines)


def _extract_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        return json.loads(raw[start:end + 1])
    raise ValueError("LLM returned no JSON")


# Statuses that mean "this key will not work": retrying wastes minutes.
FATAL_STATUS = {401, 402, 403, 404}


class LLMError(RuntimeError):
    """HTTP failure from the provider, keeping the status for the caller."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _post(payload: dict, timeout: float) -> str:
    c = _cfg()
    headers = {
        "Authorization": f"Bearer {c['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout) as client:
        r = client.post(f"{c['base_url']}/chat/completions", json=payload, headers=headers)
    if r.status_code >= 400:
        raise LLMError(f"LLM API {r.status_code}: {r.text[:300]}", r.status_code)
    return r.json()["choices"][0]["message"]["content"]


def _build_payload(messages: list[dict], json_mode: bool) -> dict:
    payload = {
        "model": _cfg()["model"],
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 1500,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


def analyze_one(text: str, rating) -> list[dict]:
    return analyze_batch([{"id": "0", "text": text, "rating": rating}]).get("0", [])


def analyze_batch(items: list[dict]) -> dict[str, list[dict]]:
    """items: [{id, text, rating}] -> {id: [{aspect, polarity, quote}]}"""
    if not items:
        return {}

    timeout = float(_cfg()["timeout"])
    valid_keys = set(aspect_keys())

    numbered = []
    for i, it in enumerate(items):
        star = it.get("rating")
        numbered.append(
            f'[{i}] rating: {star if star is not None else "?"}/5\n'
            f'text: """{(it.get("text") or "").strip()[:1200]}"""'
        )

    user_prompt = (
        "Allowed aspects (use these exact keys in the field \"a\"):\n"
        f"{_aspects_desc()}\n\n"
        "Reviews are written in Russian. Quoted fragments must be copied from "
        "the review text verbatim, in Russian, up to 120 characters.\n\n"
        "Return JSON of this shape:\n"
        '{"results":[{"i":0,"aspects":[{"a":"price","s":"neg",'
        '"q":"short verbatim quote from the review"}]}]}\n\n'
        'Rules: s is "pos" | "neg" | "neu". Include an aspect only if it is '
        "actually mentioned. If nothing is mentioned, return an empty aspects list.\n\n"
        "REVIEWS:\n" + "\n\n".join(numbered)
    )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    # Some providers reject response_format with HTTP 400 (Cloudflare Workers AI
    # among them), others just answer with prose. Two attempts with JSON mode,
    # then one without it - by then the instruction is already in the prompt.
    raw = ""
    parsed: dict = {}
    for json_mode, stage in ((True, "first"), (True, "retry"), (False, "plain")):
        try:
            raw = _post(_build_payload(messages, json_mode=json_mode), timeout)
            parsed = _extract_json(raw)
            break
        except LLMError as e:
            # Bad key or empty balance: no point retrying, the next batch will
            # fail the same way. 400 is kept retryable - it is how providers
            # reject response_format, and the next attempt drops it.
            if e.status in FATAL_STATUS:
                raise
            if stage == "plain":
                raise
            if stage == "retry":
                messages.append({"role": "assistant", "content": raw[:800] or "..."})
            messages.append({"role": "user",
                             "content": "Return strictly valid JSON by the schema, nothing else."})
        except Exception:
            if stage == "plain":
                raise
            if stage == "retry":
                messages.append({"role": "assistant", "content": raw[:800] or "..."})
            messages.append({"role": "user",
                             "content": "Return strictly valid JSON by the schema, nothing else."})

    result: dict[str, list[dict]] = {}
    for row in parsed.get("results", []):
        try:
            idx = int(row.get("i"))
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(items):
            continue
        rid = items[idx]["id"]
        found = []
        for a in row.get("aspects") or []:
            key = (a.get("a") or "").strip().lower()
            pol = (a.get("s") or "").strip().lower()
            if key in valid_keys and pol in ("pos", "neg", "neu"):
                found.append({
                    "aspect": key,
                    "polarity": pol,
                    "quote": (a.get("q") or "")[:200],
                })
        result[rid] = found
    return result


def probe() -> dict:
    """Cheap call that verifies the key."""
    if not is_available():
        return {"ok": False, "code": "not_configured",
                "message": "LLM is disabled or the API key is missing"}
    try:
        out = _post(_build_payload(
            [{"role": "user", "content": "Reply with a single word: ok"}],
            json_mode=False,
        ), timeout=30)
        return {"ok": True, "message": f"OK: {(out or '').strip()[:80]}",
                "model": _cfg()["model"]}
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "402" in msg or "insufficient" in low or "balance" in low:
            code = "no_balance"
        elif "401" in msg or "403" in msg or "unauthorized" in low or "invalid api key" in low:
            code = "bad_key"
        elif "429" in msg or "rate limit" in low or "quota" in low:
            code = "rate_limit"
        elif "404" in msg or "model" in low and "not found" in low:
            code = "bad_model"
        else:
            code = "request_failed"
        return {"ok": False, "code": code, "message": msg[:300]}
