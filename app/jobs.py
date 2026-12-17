"""Background jobs: data refresh and analysis re-run.

Plain threads instead of Celery: for a single-user tool that keeps the
install to one command. Both jobs report progress through refresh_runs,
so the UI can poll /api/status.
"""
from __future__ import annotations

import threading
import traceback
from datetime import datetime, timezone

from . import analysis, config, db, llm
from .collectors import CollectorError, get_collector

_lock = threading.Lock()
_state = {"running": False, "run_id": None, "kind": None}


def is_running() -> bool:
    return _state["running"]


def current_run_id() -> int | None:
    return _state["run_id"]


def cooldown_remaining() -> int:
    last = db.last_finished_run("refresh")
    if not last or not last.get("finished_at"):
        return 0
    try:
        finished = datetime.fromisoformat(last["finished_at"])
    except ValueError:
        return 0
    elapsed = (datetime.now(timezone.utc) - finished).total_seconds()
    return max(0, int(config.REFRESH_COOLDOWN - elapsed))


def _summarize_errors(errors: list[str], limit: int = 3) -> str:
    """Groups identical failures so one problem repeated per org reads once."""
    groups: dict[str, list[str]] = {}
    for item in errors:
        org, _, reason = item.partition(": ")
        groups.setdefault(reason or item, []).append(org)

    parts = []
    for reason, orgs in groups.items():
        reason = " ".join(reason.split())[:180]
        if len(orgs) > 1:
            parts.append(f"{len(orgs)} orgs - {reason}")
        else:
            parts.append(f"{orgs[0]} - {reason}")

    parts.sort(key=len)
    shown = parts[:limit]
    rest = len(parts) - len(shown)
    text = " | ".join(shown)
    if rest > 0:
        text += f" (+{rest} more)"
    return text


def start_refresh() -> dict:
    with _lock:
        if _state["running"]:
            return {"ok": False, "error": "busy", "run_id": _state["run_id"]}
        remaining = cooldown_remaining()
        if remaining > 0:
            return {"ok": False, "error": "cooldown", "cooldown": remaining}

        orgs = db.list_orgs()
        if not orgs:
            return {"ok": False, "error": "no_orgs"}

        run_id = db.start_run("refresh", len(orgs))
        _state.update(running=True, run_id=run_id, kind="refresh")

    threading.Thread(target=_refresh_worker, args=(run_id, orgs), daemon=True).start()
    return {"ok": True, "run_id": run_id}


def start_reanalyze(force_llm: bool = True) -> dict:
    with _lock:
        if _state["running"]:
            return {"ok": False, "error": "busy", "run_id": _state["run_id"]}
        run_id = db.start_run("reanalyze", len(db.list_orgs()))
        _state.update(running=True, run_id=run_id, kind="reanalyze")

    threading.Thread(target=_reanalyze_worker, args=(run_id, force_llm), daemon=True).start()
    return {"ok": True, "run_id": run_id}


# Two failed batches in a row mean the provider will not recover this run.
MAX_LLM_FAILURES = 2

# ------------------------------ workers ------------------------------
def _refresh_worker(run_id: int, orgs: list[dict]) -> None:
    try:
        collector = get_collector(config.collector_name())
        cfg = config.llm_config()
        use_llm = cfg["enabled"] and bool(cfg["api_key"])

        total = len(orgs)
        done = 0
        new_cnt = upd_cnt = 0
        errors: list[str] = []

        for i, org in enumerate(orgs, start=1):
            def _prog(frac: float, _i=i):
                base = (_i - 1) / total
                pct = (base + frac / total) * 0.8
                db.update_run(run_id, progress=round(pct, 3))

            try:
                result = collector.fetch_reviews(org, progress=_prog)
            except CollectorError as e:
                errors.append(f"{org['name']}: {e}")
                done += 1
                db.update_run(run_id, orgs_done=done, progress=round(done / total * 0.8, 3))
                continue
            except Exception as e:  # noqa: BLE001
                errors.append(f"{org['name']}: {type(e).__name__}: {str(e)[:200]}")
                done += 1
                db.update_run(run_id, orgs_done=done)
                continue

            upsert_err = 0
            for rev in result.reviews:
                try:
                    status = db.upsert_review(rev, run_id)
                    if status == "new":
                        new_cnt += 1
                    elif status == "updated":
                        upd_cnt += 1
                except Exception as e:  # noqa: BLE001
                    upsert_err += 1
                    if upsert_err == 1:
                        errors.append(f"{org['name']}: store failed "
                                      f"{type(e).__name__}: {e}")
                    continue
            if upsert_err > 1:
                errors[-1] += f" (total {upsert_err})"

            # Guard: an empty result is far more likely a broken parse than a
            # genuinely empty org. Deletions must never be driven by it, or one
            # bad run wipes previously collected data.
            if not result.reviews:
                errors.append(
                    f"{org['name']}: 0 reviews returned. The page structure "
                    f"probably changed - run: python -m app.collectors.debug_yandex "
                    f"{org['id']}"
                )
            elif result.complete:
                db.mark_missing_deleted(int(org["id"]), run_id)

            db.upsert_org(int(org["id"]), org["name"], org.get("url"),
                          result.rating, result.reviews_total)

            done += 1
            db.update_run(run_id, orgs_done=done,
                          reviews_new=new_cnt, reviews_upd=upd_cnt,
                          progress=round(done / total * 0.8, 3))

        analyzed = _run_analysis(run_id, use_llm, progress_from=0.8,
                                 progress_to=0.99, errors=errors)

        status = "done" if not errors else "done_with_errors"
        message = "ok" if not errors else _summarize_errors(errors)

        db.update_run(run_id, status=status, finished_at=db.utcnow(), message=message,
                      reviews_new=new_cnt, reviews_upd=upd_cnt, analyzed=analyzed,
                      progress=1.0)
    except Exception as e:  # noqa: BLE001
        # progress=1.0 matters: the run is over, and a bar left at 87% while
        # the interface says "finished" is exactly what confused the user.
        db.update_run(run_id, status="error", finished_at=db.utcnow(), progress=1.0,
                      message=f"{type(e).__name__}: {e}\n{traceback.format_exc()[:800]}")
    finally:
        _state.update(running=False, run_id=None, kind=None)


def _reanalyze_worker(run_id: int, force_llm: bool) -> None:
    try:
        cfg = config.llm_config()
        use_llm = force_llm and cfg["enabled"] and bool(cfg["api_key"])
        # A manual re-run always starts from scratch, otherwise nothing is pending.
        db.reset_analysis()
        n = _run_analysis(run_id, use_llm, progress_from=0.0, progress_to=0.98)
        db.update_run(run_id, status="done", finished_at=db.utcnow(),
                      analyzed=n, progress=1.0,
                      message=f"{n} reviews, engine {'llm' if use_llm else 'rules'}")
    except Exception as e:  # noqa: BLE001
        db.update_run(run_id, status="error", finished_at=db.utcnow(), progress=1.0,
                      message=f"{type(e).__name__}: {e}")
    finally:
        _state.update(running=False, run_id=None, kind=None)


def _run_analysis(run_id: int, use_llm: bool,
                  progress_from: float = 0.0, progress_to: float = 1.0,
                  errors: list[str] | None = None) -> int:
    """Extracts aspects for every review that has none yet.

    A dead API key used to stall the whole run near 90%: each batch made three
    attempts with a 90s timeout. Now two consecutive failures switch the run to
    the dictionary engine, so the progress bar always reaches the end.
    """
    pending = db.reviews_pending_analysis()
    total = len(pending)
    if total == 0:
        return 0

    done = 0
    batch_size = config.LLM_BATCH_SIZE if use_llm else 50
    failures = 0
    llm_on = use_llm and llm.is_available()

    for start in range(0, total, batch_size):
        chunk = pending[start:start + batch_size]
        handled = False

        if llm_on:
            try:
                results = llm.analyze_batch(
                    [{"id": c["id"], "text": c["text"], "rating": c["rating"]}
                     for c in chunk])
                for c in chunk:
                    found = results.get(c["id"], [])
                    if found:
                        db.save_aspects(c["id"], c["text_hash"], found, "llm")
                    else:
                        analysis.apply_aspects(c["id"], c["text"], c["rating"],
                                               c["text_hash"], use_llm=False)
                handled = True
                failures = 0
            except Exception as e:  # noqa: BLE001
                failures += 1
                if failures >= MAX_LLM_FAILURES:
                    llm_on = False
                    if errors is not None:
                        errors.append(
                            f"LLM switched off after {failures} failures "
                            f"({type(e).__name__}: {str(e)[:120]}); "
                            f"aspects were taken from the dictionary")

        if not handled:
            for c in chunk:
                try:
                    analysis.apply_aspects(c["id"], c["text"], c["rating"],
                                           c["text_hash"], use_llm=False)
                except Exception:
                    continue

        done += len(chunk)
        pct = progress_from + (done / total) * (progress_to - progress_from)
        db.update_run(run_id, progress=round(min(pct, 0.995), 3), analyzed=done)

    return done
