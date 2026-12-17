"""Statistics: KPI, dynamics and the praise/complaint breakdown."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .analysis import aspect_labels
from .db import db

MIN_CONFIDENT_SAMPLE = 30


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    s = str(ts).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _bounds(days: int, date_from: str | None, date_to: str | None):
    now = datetime.now(timezone.utc)
    if date_from and date_to:
        start = _parse(date_from) or (now - timedelta(days=30))
        end = _parse(date_to) or now
        if end.hour == 0 and end.minute == 0:
            end = end + timedelta(days=1)
    else:
        end = now
        start = end - timedelta(days=max(1, days))
    prev_start = start - (end - start)
    return start, end, prev_start


def _load_reviews(start: datetime, end: datetime, org_id: int | None,
                  group: str | None = None) -> list[dict]:
    q = """SELECT r.id, r.org_id, r.author, r.rating, r.text, r.published_at,
                  r.likes, r.business_reply, o.group_name
           FROM reviews r
           LEFT JOIN orgs o ON o.id = r.org_id
           WHERE r.is_deleted = 0 AND r.published_at >= ? AND r.published_at <= ?"""
    params: list = [start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")]
    if org_id:
        q += " AND r.org_id = ?"
        params.append(org_id)
    if group:
        q += " AND o.group_name = ?"
        params.append(group)
    q += " ORDER BY r.published_at DESC"
    with db() as conn:
        rows = conn.execute(q, params).fetchall()
    return [dict(r) for r in rows]


def _load_aspects(start: datetime, end: datetime, org_id: int | None,
                  group: str | None = None) -> dict[str, list[dict]]:
    q = """SELECT ra.review_id, ra.aspect, ra.polarity, ra.quote
           FROM review_aspects ra
           JOIN reviews r ON r.id = ra.review_id
           LEFT JOIN orgs o ON o.id = r.org_id
           WHERE r.is_deleted = 0 AND r.published_at >= ? AND r.published_at <= ?"""
    params: list = [start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")]
    if org_id:
        q += " AND r.org_id = ?"
        params.append(org_id)
    if group:
        q += " AND o.group_name = ?"
        params.append(group)
    with db() as conn:
        rows = conn.execute(q, params).fetchall()
    out: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        out[r["review_id"]].append(dict(r))
    return out


def _bucket(reviews: list[dict]) -> dict:
    n = len(reviews)
    ratings = [r["rating"] for r in reviews if r.get("rating")]
    pos = sum(1 for x in ratings if x >= 4)
    neg = sum(1 for x in ratings if x <= 2)
    neu = sum(1 for x in ratings if x == 3)
    avg = round(sum(ratings) / len(ratings), 2) if ratings else None
    return {
        "reviews": n,
        "avg_rating": avg,
        "pos": pos,
        "neu": neu,
        "neg": neg,
        "pos_pct": round(pos / n * 100, 1) if n else 0.0,
        "neg_pct": round(neg / n * 100, 1) if n else 0.0,
        "neu_pct": round(neu / n * 100, 1) if n else 0.0,
    }


def _aspect_block(reviews: list[dict], aspects_by_review: dict[str, list[dict]],
                  polarity: str, limit: int = 6) -> list[dict]:
    labels = aspect_labels()
    counter: dict[str, int] = defaultdict(int)
    quotes: dict[str, list[dict]] = defaultdict(list)
    seen_quotes: set[str] = set()

    for rev in reviews:
        for a in aspects_by_review.get(rev["id"], []):
            if a["polarity"] != polarity:
                continue
            counter[a["aspect"]] += 1
            q = (a.get("quote") or "").strip()
            if 25 <= len(q) <= 170 and q.lower() not in seen_quotes \
                    and len(quotes[a["aspect"]]) < 3:
                seen_quotes.add(q.lower())
                quotes[a["aspect"]].append({
                    "text": q,
                    "org": rev.get("_org_name", ""),
                    "rating": rev.get("rating"),
                    "date": (rev.get("published_at") or "")[:10],
                })

    total_reviews = max(1, len(reviews))
    items = [
        {
            "aspect": k,
            "label": labels.get(k, k),
            "count": v,
            "share": round(v / total_reviews * 100, 1),
            "quotes": quotes.get(k, []),
        }
        for k, v in sorted(counter.items(), key=lambda kv: -kv[1])
    ]
    return items[:limit]


def compute(days: int = 7, org_id: int | None = None, group: str | None = None,
            date_from: str | None = None, date_to: str | None = None) -> dict:
    start, end, prev_start = _bounds(days, date_from, date_to)

    with db() as conn:
        orgs = {r["id"]: dict(r) for r in
                conn.execute("SELECT id, name, rating, reviews_total, group_name, is_own "
                             "FROM orgs").fetchall()}

    reviews = _load_reviews(start, end, org_id, group)
    prev_reviews = _load_reviews(prev_start, start, org_id, group)
    for r in reviews + prev_reviews:
        r["_org_name"] = orgs.get(r["org_id"], {}).get("name", str(r["org_id"]))

    aspects_by_review = _load_aspects(start, end, org_id, group)

    cur = _bucket(reviews)
    prev = _bucket(prev_reviews)

    daily: dict[str, dict] = {}
    cursor = start.date()
    end_date = end.date()
    while cursor <= end_date:
        key = cursor.isoformat()
        daily[key] = {"date": key, "total": 0, "pos": 0, "neu": 0, "neg": 0}
        cursor += timedelta(days=1)

    for r in reviews:
        dt = _parse(r.get("published_at"))
        if not dt:
            continue
        key = dt.date().isoformat()
        if key not in daily:
            daily[key] = {"date": key, "total": 0, "pos": 0, "neu": 0, "neg": 0}
        daily[key]["total"] += 1
        if r.get("rating") and r["rating"] >= 4:
            daily[key]["pos"] += 1
        elif r.get("rating") and r["rating"] <= 2:
            daily[key]["neg"] += 1
        else:
            daily[key]["neu"] += 1

    timeseries = [daily[k] for k in sorted(daily)]

    dist = {i: 0 for i in range(1, 6)}
    for r in reviews:
        if r.get("rating"):
            dist[r["rating"]] = dist.get(r["rating"], 0) + 1
    rating_dist = [{"rating": i, "count": dist.get(i, 0)} for i in range(5, 0, -1)]

    by_org: dict[int, list[dict]] = defaultdict(list)
    for r in reviews:
        by_org[r["org_id"]].append(r)

    prev_by_org: dict[int, list[dict]] = defaultdict(list)
    for r in prev_reviews:
        prev_by_org[r["org_id"]].append(r)

    org_rows = []
    for oid, revs in by_org.items():
        b = _bucket(revs)
        pb = _bucket(prev_by_org.get(oid, []))
        pos_top = _aspect_block(revs, aspects_by_review, "pos", limit=1)
        neg_top = _aspect_block(revs, aspects_by_review, "neg", limit=1)
        delta_rating = None
        if b["avg_rating"] is not None and pb["avg_rating"] is not None:
            delta_rating = round(b["avg_rating"] - pb["avg_rating"], 2)
        org_rows.append({
            "id": oid,
            "name": orgs.get(oid, {}).get("name", str(oid)),
            "group_name": orgs.get(oid, {}).get("group_name"),
            "is_own": bool(orgs.get(oid, {}).get("is_own")),
            "reviews": b["reviews"],
            "avg_rating": b["avg_rating"],
            "pos": b["pos"],
            "neg": b["neg"],
            "neu": b["neu"],
            "pos_pct": b["pos_pct"],
            "neg_pct": b["neg_pct"],
            "delta_reviews": b["reviews"] - pb["reviews"],
            "delta_rating": delta_rating,
            "top_praise": pos_top[0]["label"] if pos_top else None,
            "top_complaint": neg_top[0]["label"] if neg_top else None,
        })
    # Our own company is pinned on top, competitors follow by volume.
    org_rows.sort(key=lambda x: (not x["is_own"], -x["reviews"],
                                 -(x["avg_rating"] or 0)))

    with db() as conn:
        eng_rows = conn.execute(
            "SELECT engine, COUNT(*) c FROM analyzed GROUP BY engine").fetchall()
    engines = {r["engine"]: r["c"] for r in eng_rows}
    if not engines:
        engine_label = "none"
    elif len(engines) == 1:
        engine_label = "llm" if "llm" in engines else "rules"
    else:
        engine_label = "mixed"

    delta_rating = None
    if cur["avg_rating"] is not None and prev["avg_rating"] is not None:
        delta_rating = round(cur["avg_rating"] - prev["avg_rating"], 2)

    return {
        "window": {"from": start.isoformat(), "to": end.isoformat(),
                   "days": max(1, (end - start).days)},
        "prev_window": {"from": prev_start.isoformat(), "to": start.isoformat()},
        "totals": cur,
        "prev": prev,
        "delta": {
            "reviews": cur["reviews"] - prev["reviews"],
            "avg_rating": delta_rating,
            "pos_pct": round(cur["pos_pct"] - prev["pos_pct"], 1),
            "neg_pct": round(cur["neg_pct"] - prev["neg_pct"], 1),
        },
        "rating_dist": rating_dist,
        "timeseries": timeseries,
        "aspects": {
            "pos": _aspect_block(reviews, aspects_by_review, "pos"),
            "neg": _aspect_block(reviews, aspects_by_review, "neg"),
        },
        "orgs": org_rows,
        "engine": engine_label,
        "low_confidence": cur["reviews"] < MIN_CONFIDENT_SAMPLE,
        "min_confident_sample": MIN_CONFIDENT_SAMPLE,
    }
