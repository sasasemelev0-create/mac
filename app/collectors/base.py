"""Base interface for review collectors."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class FetchResult:
    reviews: list[dict] = field(default_factory=list)
    complete: bool = True          # full dump? otherwise do not mark deletions
    rating: float | None = None
    reviews_total: int | None = None
    error: str | None = None


class CollectorError(RuntimeError):
    pass


def make_review_id(org_id: int, author: str, published_at: str, text: str) -> str:
    h = hashlib.sha1(f"{org_id}|{author}|{published_at}|{text}".encode("utf-8")).hexdigest()
    return f"gen_{h[:20]}"


def text_hash(text: str | None) -> str:
    return hashlib.sha1((text or "").strip().encode("utf-8")).hexdigest()[:16]
