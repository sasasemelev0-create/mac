"""SQLite storage: schema and basic operations."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH

_init_lock = threading.Lock()
_initialized = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    url           TEXT,
    rating        REAL,
    reviews_total INTEGER,
    added_at      TEXT NOT NULL,
    group_name    TEXT,
    is_own        INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS groups (
    name TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS reviews (
    id             TEXT PRIMARY KEY,
    org_id         INTEGER NOT NULL,
    author         TEXT,
    rating         INTEGER,
    text           TEXT,
    published_at   TEXT,
    likes          INTEGER DEFAULT 0,
    business_reply TEXT,
    text_hash      TEXT,
    first_seen_at  TEXT,
    last_seen_at   TEXT,
    is_deleted     INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reviews_org_date ON reviews(org_id, published_at);
CREATE INDEX IF NOT EXISTS idx_reviews_date     ON reviews(published_at);

CREATE TABLE IF NOT EXISTS review_aspects (
    review_id TEXT NOT NULL,
    aspect    TEXT NOT NULL,
    polarity  TEXT NOT NULL,
    quote     TEXT,
    source    TEXT,
    PRIMARY KEY (review_id, aspect, polarity)
);
CREATE INDEX IF NOT EXISTS idx_aspects_aspect ON review_aspects(aspect, polarity);

CREATE TABLE IF NOT EXISTS analyzed (
    review_id   TEXT PRIMARY KEY,
    text_hash   TEXT NOT NULL,
    analyzed_at TEXT NOT NULL,
    engine      TEXT
);

CREATE TABLE IF NOT EXISTS refresh_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL DEFAULT 'refresh',
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    status       TEXT NOT NULL,
    message      TEXT,
    orgs_total   INTEGER DEFAULT 0,
    orgs_done    INTEGER DEFAULT 0,
    reviews_new  INTEGER DEFAULT 0,
    reviews_upd  INTEGER DEFAULT 0,
    analyzed     INTEGER DEFAULT 0,
    progress     REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS seen_log (
    org_id    INTEGER NOT NULL,
    review_id TEXT NOT NULL,
    run_id    INTEGER NOT NULL,
    PRIMARY KEY (org_id, review_id, run_id)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_dt(value) -> str | None:
    """Normalizes any date to ISO UTC so text comparison works in SQL."""
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return s
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    global _initialized
    with _init_lock:
        if _initialized:
            return
        with db() as conn:
            conn.executescript(SCHEMA)
            _migrate(conn)
        _initialized = True


def _migrate(conn: sqlite3.Connection) -> None:
    """Adds columns introduced after the first release to existing databases."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(orgs)").fetchall()}
    if "group_name" not in cols:
        conn.execute("ALTER TABLE orgs ADD COLUMN group_name TEXT")
    if "is_own" not in cols:
        conn.execute("ALTER TABLE orgs ADD COLUMN is_own INTEGER DEFAULT 0")


# ----------------------------- settings -----------------------------
def get_setting(key: str) -> str | None:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# ------------------------------- orgs -------------------------------
def upsert_org(org_id: int, name: str, url: str | None = None,
               rating: float | None = None, reviews_total: int | None = None,
               group_name: str | None = None, is_own: bool | None = None) -> None:
    with db() as conn:
        conn.execute(
            """INSERT INTO orgs(id, name, url, rating, reviews_total, added_at,
                                group_name, is_own)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 name          = COALESCE(NULLIF(excluded.name,''), orgs.name),
                 url           = COALESCE(excluded.url, orgs.url),
                 rating        = COALESCE(excluded.rating, orgs.rating),
                 reviews_total = COALESCE(excluded.reviews_total, orgs.reviews_total),
                 group_name    = COALESCE(excluded.group_name, orgs.group_name),
                 is_own        = COALESCE(excluded.is_own, orgs.is_own)""",
            (org_id, name or f"Org {org_id}", url, rating, reviews_total, utcnow(),
             group_name, None if is_own is None else int(bool(is_own))),
        )


def list_orgs() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT o.*, COUNT(r.id) AS collected
               FROM orgs o
               LEFT JOIN reviews r ON r.org_id = o.id AND r.is_deleted = 0
               GROUP BY o.id
               ORDER BY o.name COLLATE NOCASE"""
        ).fetchall()
    return [dict(r) for r in rows]


def set_org_group(org_id: int, group_name: str | None,
                  is_own: bool | None = None) -> None:
    """Assigns an organization to a group and optionally marks it as ours."""
    with db() as conn:
        if is_own is None:
            conn.execute("UPDATE orgs SET group_name = ? WHERE id = ?",
                         (group_name, org_id))
        else:
            conn.execute("UPDATE orgs SET group_name = ?, is_own = ? WHERE id = ?",
                         (group_name, int(bool(is_own)), org_id))


def list_groups() -> list[dict]:
    """Groups from the groups table plus any group already assigned to an org."""
    sql = """
        SELECT g.name AS name,
               (SELECT COUNT(*) FROM orgs o WHERE o.group_name = g.name) AS orgs,
               (SELECT COUNT(*) FROM orgs o
                 WHERE o.group_name = g.name AND o.is_own = 1) AS own
          FROM groups g
        UNION
        SELECT o.group_name AS name,
               COUNT(*) AS orgs,
               SUM(CASE WHEN o.is_own = 1 THEN 1 ELSE 0 END) AS own
          FROM orgs o
         WHERE o.group_name IS NOT NULL AND o.group_name != ''
         GROUP BY o.group_name
    """
    with db() as conn:
        rows = conn.execute(sql).fetchall()

    merged: dict[str, dict] = {}
    for r in rows:
        name = r["name"]
        if not name:
            continue
        cur = merged.setdefault(name, {"name": name, "orgs": 0, "own": 0})
        cur["orgs"] = max(cur["orgs"], r["orgs"] or 0)
        cur["own"] = max(cur["own"], r["own"] or 0)
    return sorted(merged.values(), key=lambda x: x["name"].lower())


def add_group(name: str) -> None:
    name = (name or "").strip()
    if not name:
        return
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO groups(name) VALUES(?)", (name,))


def delete_group(name: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM groups WHERE name = ?", (name,))
        conn.execute("UPDATE orgs SET group_name = NULL WHERE group_name = ?", (name,))


def count_preview_only() -> int:
    """Reviews stored as a cut-off preview, i.e. before the expander was fixed.

    A review that Yandex collapsed and the collector failed to open ends with an
    ellipsis and stops mid-sentence. Such rows are not lost: the next collection
    overwrites them, because upsert_review rewrites the text and the changed hash
    re-queues the analysis. This count only tells the user that a refresh is
    worth running.
    """
    with db() as conn:
        # Only the typographic ellipsis: that is the character Yandex appends
        # when it cuts a review, while a real author is far more likely to type
        # three dots. Counting "..." too made the hint fire on complete reviews.
        row = conn.execute(
            "SELECT COUNT(*) c FROM reviews WHERE substr(text, -1) = ?",
            ("\u2026",),
        ).fetchone()
    return row["c"]


def clean_expander_labels() -> int:
    """Strips the "more" label the collector used to store with the text.

    Reviews saved before the parser learned to open collapsed reviews end with
    the expander label glued on, and their text is cut short. The label can be
    removed here; the missing tail cannot, it was never captured. Changing the
    hash makes those rows pending again, so their aspects are recomputed and a
    later collection replaces the text with the full version.
    """
    from .collectors.base import text_hash
    from .collectors.yandex import _clean_text

    updated = 0
    with db() as conn:
        # Narrowed in SQL to rows that end with a Cyrillic letter, then checked
        # in Python: the exact suffix matters and SQL LIKE is literal here.
        rows = conn.execute(
            "SELECT id, text FROM reviews WHERE text IS NOT NULL AND text != ''"
        ).fetchall()
        for row in rows:
            cleaned = _clean_text(row["text"])
            if cleaned == row["text"]:
                continue
            conn.execute(
                "UPDATE reviews SET text = ?, text_hash = ? WHERE id = ?",
                (cleaned, text_hash(cleaned), row["id"]),
            )
            updated += 1
    return updated


def count_generated() -> int:
    """Counts rows that were not produced by the real Yandex collector.

    Real reviews always carry the ya_ prefix; the removed demo generator used
    gen_. Anything else is foreign and must not be shown to the user.
    """
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) c FROM reviews WHERE substr(id, 1, 3) != 'ya_'"
        ).fetchone()
    return row["c"] if row else 0


def purge_generated() -> int:
    """Deletes every review that did not come from the real parser.

    Runs on each start. Real reviews are stored with a ya_ prefix, so the rule
    is unambiguous; this keeps a database that once held demo data clean and
    guarantees the interface only ever shows collected data.
    """
    with db() as conn:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM reviews WHERE substr(id, 1, 3) != 'ya_'").fetchall()]
        if not ids:
            return 0
        for chunk_start in range(0, len(ids), 400):
            part = ids[chunk_start:chunk_start + 400]
            marks = ",".join("?" * len(part))
            conn.execute(f"DELETE FROM review_aspects WHERE review_id IN ({marks})", part)
            conn.execute(f"DELETE FROM analyzed WHERE review_id IN ({marks})", part)
            conn.execute(f"DELETE FROM seen_log WHERE review_id IN ({marks})", part)
            conn.execute(f"DELETE FROM reviews WHERE id IN ({marks})", part)
        return len(ids)


# Kept as an alias so older call sites keep working.
purge_legacy_demo = purge_generated


def delete_org(org_id: int) -> None:
    with db() as conn:
        conn.execute("DELETE FROM review_aspects WHERE review_id IN "
                     "(SELECT id FROM reviews WHERE org_id = ?)", (org_id,))
        conn.execute("DELETE FROM analyzed WHERE review_id IN "
                     "(SELECT id FROM reviews WHERE org_id = ?)", (org_id,))
        conn.execute("DELETE FROM reviews WHERE org_id = ?", (org_id,))
        conn.execute("DELETE FROM orgs WHERE id = ?", (org_id,))


# ------------------------------ reviews -----------------------------
def upsert_review(rev: dict, run_id: int) -> str:
    """Returns 'new' | 'updated' | 'same'."""
    now = utcnow()
    pub = norm_dt(rev.get("published_at"))
    with db() as conn:
        row = conn.execute(
            "SELECT text_hash, rating, is_deleted FROM reviews WHERE id = ?",
            (rev["id"],)).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO reviews(id, org_id, author, rating, text, published_at,
                                       likes, business_reply, text_hash, first_seen_at, last_seen_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (rev["id"], rev["org_id"], rev.get("author"), rev.get("rating"),
                 rev.get("text"), pub, rev.get("likes", 0),
                 rev.get("business_reply"), rev.get("text_hash"), now, now),
            )
            conn.execute("INSERT OR IGNORE INTO seen_log(org_id, review_id, run_id) VALUES(?,?,?)",
                         (rev["org_id"], rev["id"], run_id))
            return "new"

        changed = row["text_hash"] != rev.get("text_hash") or row["rating"] != rev.get("rating")
        conn.execute(
            """UPDATE reviews SET author = ?, rating = ?, text = ?, published_at = ?,
                                  likes = ?, business_reply = ?, text_hash = ?,
                                  last_seen_at = ?, is_deleted = 0
               WHERE id = ?""",
            (rev.get("author"), rev.get("rating"), rev.get("text"), pub,
             rev.get("likes", 0), rev.get("business_reply"), rev.get("text_hash"),
             now, rev["id"]),
        )
        conn.execute("INSERT OR IGNORE INTO seen_log(org_id, review_id, run_id) VALUES(?,?,?)",
                     (rev["org_id"], rev["id"], run_id))
        if changed:
            conn.execute("DELETE FROM analyzed WHERE review_id = ?", (rev["id"],))
            conn.execute("DELETE FROM review_aspects WHERE review_id = ?", (rev["id"],))
            return "updated"
        return "same"


def mark_missing_deleted(org_id: int, run_id: int) -> int:
    with db() as conn:
        cur = conn.execute(
            """UPDATE reviews SET is_deleted = 1
               WHERE org_id = ? AND is_deleted = 0 AND id NOT IN
                     (SELECT review_id FROM seen_log WHERE org_id = ? AND run_id = ?)""",
            (org_id, org_id, run_id),
        )
        return cur.rowcount


def reviews_pending_analysis(limit: int | None = None) -> list[dict]:
    q = """SELECT r.id, r.text, r.rating, r.text_hash
           FROM reviews r
           LEFT JOIN analyzed a ON a.review_id = r.id
           WHERE r.is_deleted = 0
             AND r.text IS NOT NULL AND length(trim(r.text)) > 40
             AND (a.review_id IS NULL OR a.text_hash != r.text_hash)
           ORDER BY r.published_at DESC"""
    if limit:
        q += f" LIMIT {int(limit)}"
    with db() as conn:
        rows = conn.execute(q).fetchall()
    return [dict(r) for r in rows]


def save_aspects(review_id: str, text_hash: str, aspects: list[dict], engine: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM review_aspects WHERE review_id = ?", (review_id,))
        for a in aspects:
            conn.execute(
                "INSERT OR IGNORE INTO review_aspects(review_id, aspect, polarity, quote, source) "
                "VALUES(?,?,?,?,?)",
                (review_id, a["aspect"], a["polarity"], a.get("quote", ""), engine),
            )
        conn.execute(
            "INSERT INTO analyzed(review_id, text_hash, analyzed_at, engine) VALUES(?,?,?,?) "
            "ON CONFLICT(review_id) DO UPDATE SET text_hash = excluded.text_hash, "
            "analyzed_at = excluded.analyzed_at, engine = excluded.engine",
            (review_id, text_hash, utcnow(), engine),
        )


def reset_analysis() -> int:
    with db() as conn:
        conn.execute("DELETE FROM analyzed")
        conn.execute("DELETE FROM review_aspects")
        return conn.execute("SELECT COUNT(*) c FROM reviews").fetchone()["c"]


# -------------------------------- runs -------------------------------
def start_run(kind: str, orgs_total: int) -> int:
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO refresh_runs(kind, started_at, status, orgs_total) VALUES(?,?,?,?)",
            (kind, utcnow(), "running", orgs_total),
        )
        return cur.lastrowid


def update_run(run_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with db() as conn:
        conn.execute(f"UPDATE refresh_runs SET {cols} WHERE id = ?",
                     (*fields.values(), run_id))


def get_run(run_id: int) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM refresh_runs WHERE id = ?", (run_id,)).fetchone()
    return dict(row) if row else None


def last_run() -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM refresh_runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def last_finished_run(kind: str = "refresh") -> dict | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM refresh_runs WHERE kind = ? AND status LIKE 'done%' "
            "ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    return dict(row) if row else None
