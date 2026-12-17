"""FastAPI app: JSON API plus the static interface."""
from __future__ import annotations

import csv
import io
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, jobs, llm, stats
from .analysis import aspect_labels, aspects, csv_config

# Static files ship inside the bundle, never in the writable folder.
STATIC_DIR = config.BUNDLE_DIR / "app" / "static"


class ApiError(Exception):
    """Shown to the user as a 400 with a short technical message."""


# ------------------------------ startup ------------------------------
SEEDED_KEY = "SEEDED_ORG_IDS"


def _seed_orgs() -> None:
    """Adds organizations from competitors.json that were never seeded before.

    This used to run only when the database was empty, so an existing install
    never saw organizations added later. Now each id is remembered once it is
    seeded: new entries appear after an update, while an organization the user
    deleted on purpose stays deleted.
    """
    if not config.COMPETITORS_FILE.exists():
        return
    try:
        items = json.loads(config.COMPETITORS_FILE.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"[startup] competitors.json is not valid JSON: {e}")
        return

    raw = db.get_setting(SEEDED_KEY) or ""
    seeded = {int(x) for x in raw.split(",") if x.strip().isdigit()}

    added = 0
    for it in items:
        try:
            org_id = int(it["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if org_id in seeded:
            continue

        group = (it.get("group_name") or "").strip() or None
        db.upsert_org(
            org_id,
            it.get("name") or str(org_id),
            it.get("url"),
            group_name=group,
            is_own=bool(it.get("is_own")),
        )
        if group:
            db.add_group(group)
        seeded.add(org_id)
        added += 1

    if added:
        db.set_setting(SEEDED_KEY, ",".join(str(x) for x in sorted(seeded)))
        print(f"[startup] added {added} organizations from competitors.json")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    _seed_orgs()

    # One-off: reviews stored by the old parser end with the expander label.
    if not db.get_setting("MIGRATED_EXPANDER"):
        fixed = db.clean_expander_labels()
        db.set_setting("MIGRATED_EXPANDER", "1")
        if fixed:
            print(f"[startup] cleaned {fixed} truncated review texts")

    # Databases created by older versions may still hold generated demo reviews.
    purged = db.purge_generated()
    if purged:
        print(f"[startup] removed {purged} non-parser reviews, real data kept")
    yield


app = FastAPI(title="Reviews analyzer", version="1.1.0", lifespan=lifespan)


# ------------------------------- models -------------------------------
class OrgIn(BaseModel):
    url: str | None = None
    id: int | None = None
    name: str | None = None
    group_name: str | None = None
    is_own: bool | None = None


class OrgPatch(BaseModel):
    group_name: str | None = None
    is_own: bool | None = None


class GroupIn(BaseModel):
    name: str = ""


class SettingsIn(BaseModel):
    LLM_ENABLED: bool | None = None
    LLM_BASE_URL: str | None = None
    LLM_MODEL: str | None = None
    LLM_API_KEY: str | None = None
    COLLECTOR: str | None = None


# ------------------------------ utilities -----------------------------
def _prettify(slug: str) -> str:
    s = re.sub(r"[-_]+", " ", slug).strip()
    return " ".join(w.capitalize() for w in s.split()) or slug


def resolve_org(url_or_id: str) -> tuple[int, str | None, str | None]:
    """Returns (org_id, name_guess, canonical_url)."""
    raw = (url_or_id or "").strip()
    if not raw:
        raise ApiError("Empty link")

    if raw.isdigit():
        return int(raw), None, f"https://yandex.ru/maps/org/{raw}/"

    target = raw if raw.startswith("http") else f"https://{raw}"

    if "/maps/-/" in target:
        try:
            r = httpx.get(target, follow_redirects=True, timeout=20,
                          headers={"User-Agent": "Mozilla/5.0"})
            target = str(r.url)
        except Exception:
            raise ApiError("Could not expand the short link")

    m = re.search(r"/maps/org/([^/]+)/(\d{5,})", target)
    if m:
        return int(m.group(2)), _prettify(m.group(1)), target.split("?")[0]

    m = re.search(r"(\d{7,})", target)
    if m:
        return int(m.group(1)), None, target.split("?")[0]

    raise ApiError("No organization id found in the link")


# --------------------------------- API --------------------------------
@app.get("/api/orgs")
def api_orgs():
    return {"orgs": db.list_orgs()}


@app.post("/api/orgs")
def api_add_org(body: OrgIn):
    try:
        if body.id:
            org_id = int(body.id)
            guess, url = None, f"https://yandex.ru/maps/org/{body.id}/"
        else:
            org_id, guess, url = resolve_org(body.url or "")
    except ApiError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})

    name = (body.name or "").strip() or guess or f"Org {org_id}"
    group = (body.group_name or "").strip() or None
    db.upsert_org(org_id, name, url, group_name=group, is_own=body.is_own)
    if group:
        db.add_group(group)
    return {"ok": True, "org": {"id": org_id, "name": name, "url": url,
                                  "group_name": group, "is_own": bool(body.is_own)}}


@app.delete("/api/orgs/{org_id}")
def api_delete_org(org_id: int):
    db.delete_org(org_id)
    return {"ok": True}


@app.patch("/api/orgs/{org_id}")
def api_patch_org(org_id: int, body: OrgPatch):
    group = (body.group_name or "").strip() or None
    db.set_org_group(org_id, group, body.is_own)
    if group:
        db.add_group(group)
    return {"ok": True}


@app.get("/api/groups")
def api_groups():
    return {"groups": db.list_groups()}


@app.post("/api/groups")
def api_add_group(body: GroupIn):
    name = (body.name or "").strip()
    if not name:
        return JSONResponse(status_code=400, content={"detail": "Empty group name"})
    db.add_group(name)
    return {"ok": True, "groups": db.list_groups()}


@app.delete("/api/groups/{name}")
def api_delete_group(name: str):
    db.delete_group(name)
    return {"ok": True, "groups": db.list_groups()}


@app.post("/api/refresh")
def api_refresh():
    res = jobs.start_refresh()
    if not res.get("ok"):
        return JSONResponse(status_code=409, content=res)
    return res


@app.post("/api/reanalyze")
def api_reanalyze():
    res = jobs.start_reanalyze(force_llm=True)
    if not res.get("ok"):
        return JSONResponse(status_code=409, content=res)
    return res


@app.get("/api/status")
def api_status():
    run = None
    rid = jobs.current_run_id()
    if rid:
        run = db.get_run(rid)
    if run is None:
        run = db.last_run()
    return {
        "running": jobs.is_running(),
        "generated_reviews": db.count_generated(),
        # Reviews saved before the expander was fixed hold a cut-off preview.
        "preview_only": db.count_preview_only(),
        "run": run,
        "cooldown": jobs.cooldown_remaining(),
        "collector": config.collector_name(),
        "llm_ready": llm.is_available(),
    }


@app.get("/api/stats")
def api_stats(days: int = Query(7, ge=1, le=365),
              org_id: int | None = None,
              group: str | None = None,
              date_from: str | None = None,
              date_to: str | None = None):
    return stats.compute(days=days, org_id=org_id, group=group,
                         date_from=date_from, date_to=date_to)


@app.get("/api/reviews")
def api_reviews(org_id: int | None = None,
                days: int = Query(7, ge=1, le=365),
                sentiment: str | None = None,
                q: str | None = None,
                group: str | None = None,
                limit: int = Query(50, ge=1, le=500),
                offset: int = 0):
    start = datetime.now(timezone.utc) - timedelta(days=days)
    sql = """SELECT r.*, o.name AS org_name, o.is_own AS is_own FROM reviews r
             LEFT JOIN orgs o ON o.id = r.org_id
             WHERE r.is_deleted = 0 AND r.published_at >= ?"""
    params: list = [start.isoformat(timespec="seconds")]
    if org_id:
        sql += " AND r.org_id = ?"
        params.append(org_id)
    if group:
        sql += " AND o.group_name = ?"
        params.append(group)
    if sentiment == "pos":
        sql += " AND r.rating >= 4"
    elif sentiment == "neg":
        sql += " AND r.rating <= 2"
    elif sentiment == "neu":
        sql += " AND r.rating = 3"
    q = (q or "").strip()
    if q:
        sql += " AND (r.text LIKE ? OR r.author LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]

    with db.db() as conn:
        total = conn.execute("SELECT COUNT(*) c FROM (" + sql + ")",
                             params).fetchone()["c"]
        rows = conn.execute(sql + " ORDER BY r.published_at DESC LIMIT ? OFFSET ?",
                            params + [limit, offset]).fetchall()
        ids = [r["id"] for r in rows]
        found: dict[str, list] = {}
        if ids:
            marks = ",".join("?" * len(ids))
            for a in conn.execute(
                    f"SELECT review_id, aspect, polarity FROM review_aspects "
                    f"WHERE review_id IN ({marks})", ids).fetchall():
                found.setdefault(a["review_id"], []).append(dict(a))

    labels = aspect_labels()
    items = []
    for r in rows:
        d = dict(r)
        d["aspects"] = [
            {"aspect": a["aspect"], "label": labels.get(a["aspect"], a["aspect"]),
             "polarity": a["polarity"]}
            for a in found.get(r["id"], [])
        ]
        items.append(d)
    return {"total": total, "items": items}


@app.get("/api/export.csv")
def api_export(days: int = Query(7, ge=1, le=365), org_id: int | None = None):
    cfg = csv_config()
    start = datetime.now(timezone.utc) - timedelta(days=days)
    sql = """SELECT r.id, o.name AS org, r.author, r.rating, r.published_at, r.text,
                    r.business_reply FROM reviews r
             LEFT JOIN orgs o ON o.id = r.org_id
             WHERE r.is_deleted = 0 AND r.published_at >= ?"""
    params: list = [start.isoformat(timespec="seconds")]
    if org_id:
        sql += " AND r.org_id = ?"
        params.append(org_id)
    sql += " ORDER BY r.published_at DESC"

    with db.db() as conn:
        rows = conn.execute(sql, params).fetchall()
        ids = [r["id"] for r in rows]
        found: dict[str, list] = {}
        if ids:
            marks = ",".join("?" * len(ids))
            for a in conn.execute(
                    f"SELECT review_id, aspect, polarity FROM review_aspects "
                    f"WHERE review_id IN ({marks})", ids).fetchall():
                tag = cfg.get("aspect_pos") if a["polarity"] == "pos" else (
                    cfg.get("aspect_neg") if a["polarity"] == "neg" else cfg.get("aspect_neu"))
                found.setdefault(a["review_id"], []).append(
                    f"{a['aspect']}:{tag}")

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=cfg.get("delimiter", ";"), lineterminator="\n")
    w.writerow(cfg.get("headers", ["Org", "Author", "Rating", "Date", "Tone",
                                   "Aspects", "Text", "Reply"]))
    for r in rows:
        rating = r["rating"] or 0
        if rating >= 4:
            tone = cfg.get("tone_pos", "positive")
        elif rating <= 2:
            tone = cfg.get("tone_neg", "negative")
        else:
            tone = cfg.get("tone_neu", "neutral")
        w.writerow([r["org"], r["author"], rating, (r["published_at"] or "")[:10], tone,
                    " | ".join(found.get(r["id"], [])), r["text"],
                    r["business_reply"] or ""])

    content = "\ufeff" + buf.getvalue()
    fname = f"{cfg.get('filename', 'reviews')}_{days}d.csv"
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/settings")
def api_get_settings():
    c = config.llm_config()
    key = c["api_key"] or ""
    return {
        "LLM_ENABLED": c["enabled"],
        "LLM_BASE_URL": c["base_url"],
        "LLM_MODEL": c["model"],
        "LLM_API_KEY_masked": (key[:6] + "..." + key[-4:]) if len(key) > 12 else "",
        "LLM_API_KEY_set": bool(key),
        "COLLECTOR": config.collector_name(),
        "aspects": aspects(),
    }


@app.post("/api/settings")
def api_set_settings(body: SettingsIn):
    data = body.model_dump(exclude_none=True)
    if "LLM_API_KEY" in data and not data["LLM_API_KEY"].strip():
        data.pop("LLM_API_KEY")
    for k, v in data.items():
        if k == "LLM_ENABLED":
            db.set_setting(k, "true" if v else "false")
        elif k == "COLLECTOR":
            continue  # demo generation removed: the real parser is the only source
        else:
            db.set_setting(k, str(v).strip())
    return {"ok": True, "llm_ready": llm.is_available()}


@app.post("/api/llm/test")
def api_llm_test():
    return llm.probe()


@app.get("/api/health")
def health():
    return {"ok": True, "collector": config.collector_name(), "llm": llm.is_available()}


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
