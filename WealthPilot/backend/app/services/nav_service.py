"""NAV ingestion (official AMFI feeds only) for the schemes the family actually holds.

* backfill: AMFI's history portal, one AMC at a time, <=89-day windows, streamed (nothing is
  stored on disk) and filtered to held scheme codes, from the first transaction date to today.
* daily: NAVAll.txt (also refreshes the scheme master's latest NAV).
Idempotent: re-running inserts only missing days; a *changed* published NAV becomes a new
version (old row retired, never deleted) and is counted in rows_corrected."""

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ServiceError
from app.integrations import amfi
from app.models.ledger import Amc, Holding, MutualFundScheme, Transaction
from app.models.market import NavHistory, NavUpdateLog
from app.services import scheme_master

log = logging.getLogger("wealthpilot.nav")
MAX_PORTAL_ID = 140
STALE_AFTER_DAYS = 5
_BATCH = 2000


def _now() -> datetime:
    return datetime.now(UTC)


def held_schemes(db: Session, family_id) -> dict[str, dict]:
    """amfi_code -> {id, amc_id, since} for every scheme with ledger history in this family."""
    rows = db.execute(
        select(
            MutualFundScheme.amfi_code,
            MutualFundScheme.id,
            MutualFundScheme.amc_id,
            func.min(Transaction.txn_date),
        )
        .join(Holding, Holding.scheme_id == MutualFundScheme.id)
        .join(Transaction, Transaction.holding_id == Holding.id)
        .where(Holding.family_id == family_id, Transaction.status == "ACTIVE")
        .group_by(MutualFundScheme.amfi_code, MutualFundScheme.id, MutualFundScheme.amc_id)
    ).all()
    return {c: {"id": i, "amc_id": a, "since": d} for c, i, a, d in rows}


# ------------------------------------------------------------------------------- job control
def fail_interrupted(db: Session) -> int:
    rows = db.execute(select(NavUpdateLog).where(NavUpdateLog.status == "RUNNING")).scalars().all()
    for r in rows:
        r.status, r.finished_at, r.error = "FAILED", _now(), "Interrupted by a server restart"
    db.commit()
    return len(rows)


def start_job(db: Session, kind: str) -> NavUpdateLog:
    running = (
        db.execute(select(NavUpdateLog).where(NavUpdateLog.status == "RUNNING")).scalars().all()
    )
    for r in running:
        if _now() - r.started_at < timedelta(hours=1):
            raise ServiceError("NAV_JOB_RUNNING", "A NAV update is already running.", 409)
        r.status, r.finished_at, r.error = "FAILED", _now(), "Interrupted (server restarted?)"
    job = NavUpdateLog(kind=kind, progress={"message": "Starting…", "done": 0, "total": 0})
    db.add(job)
    db.commit()
    return job


def _progress(db: Session, job: NavUpdateLog, message: str, done: int, total: int) -> None:
    job.progress = {"message": message, "done": done, "total": total}
    db.commit()


def _finish(db: Session, job: NavUpdateLog, error: str | None = None) -> None:
    job.status = "FAILED" if error else "SUCCEEDED"
    job.error, job.finished_at = error, _now()
    if not error:
        job.progress = {**job.progress, "message": "Done", "done": job.progress.get("total", 0)}
    db.commit()


def _to_date(s: str) -> date:
    return datetime.strptime(s, "%d-%b-%Y").date()


# ------------------------------------------------------------------------------- store
def store_points(db: Session, job: NavUpdateLog, points: list[tuple]) -> None:
    """points: (scheme_id, nav_date, Decimal). Insert new, leave equal, version-up changed."""
    if not points:
        return
    by_scheme: dict = {}
    for sid, d, v in points:
        by_scheme.setdefault(sid, []).append((d, v))
    for sid, items in by_scheme.items():
        lo, hi = min(d for d, _ in items), max(d for d, _ in items)
        existing = {
            d: (v, ver, row_id)
            for d, v, ver, row_id in db.execute(
                select(
                    NavHistory.nav_date, NavHistory.nav, NavHistory.version, NavHistory.id
                ).where(
                    NavHistory.scheme_id == sid,
                    NavHistory.is_current,
                    NavHistory.nav_date.between(lo, hi),
                )
            )
        }
        fresh: list[dict] = []
        for d, v in items:
            cur = existing.get(d)
            if cur is None:
                fresh.append({"scheme_id": sid, "nav_date": d, "nav": v, "log_id": job.id})
            elif cur[0] == v:
                job.rows_unchanged += 1
            else:
                db.execute(
                    update(NavHistory).where(NavHistory.id == cur[2]).values(is_current=False)
                )
                fresh.append(
                    {
                        "scheme_id": sid,
                        "nav_date": d,
                        "nav": v,
                        "log_id": job.id,
                        "version": cur[1] + 1,
                    }
                )
                job.rows_corrected += 1
        for i in range(0, len(fresh), _BATCH):
            db.execute(insert(NavHistory).values(fresh[i : i + _BATCH]).on_conflict_do_nothing())
        job.rows_inserted += len(fresh)
        job.rows_total += len(items)


# ------------------------------------------------------------------------------- portal ids
def _discover_portal_ids(db: Session, job: NavUpdateLog, need: dict, held: dict) -> None:
    """Find AMFI's portal id for each held scheme's AMC by probing small recent windows."""
    todo = {amc_id for amc_id in need if db.get(Amc, amc_id).amfi_portal_id is None}
    if not todo:
        return
    code_amc = {c: v["amc_id"] for c, v in held.items()}
    end = date.today()
    for pid in range(1, MAX_PORTAL_ID + 1):
        if not todo:
            break
        _progress(db, job, f"Locating fund houses on AMFI ({pid}/{MAX_PORTAL_ID})", 0, 0)
        try:
            for p in amfi.iter_nav_points(amfi.stream_history(pid, end - timedelta(days=10), end)):
                amc_id = code_amc.get(p.amfi_code)
                if amc_id in todo:
                    db.execute(update(Amc).where(Amc.id == amc_id).values(amfi_portal_id=pid))
                    todo.discard(amc_id)
                    db.commit()
                    break
        except Exception as exc:  # noqa: BLE001  a failing probe must not abort discovery
            log.warning("portal id probe %s failed: %s", pid, exc)
    if todo:
        names = [db.get(Amc, a).name for a in todo]
        raise RuntimeError(
            f"Could not locate these fund houses on the AMFI portal: {', '.join(names)}"
        )


# ------------------------------------------------------------------------------- jobs
def run_backfill(job_id, deep: bool = False) -> None:
    """Background job: its own session. Never raises; failures are recorded on the log."""
    from app.db.session import SessionLocal

    db = SessionLocal()
    job = db.get(NavUpdateLog, job_id)
    try:
        family_id = db.execute(select(Holding.family_id).limit(1)).scalar_one_or_none()
        held = held_schemes(db, family_id) if family_id else {}
        if not held:
            raise RuntimeError("No holdings yet. Import a statement first.")
        by_amc: dict = {}
        for code, v in held.items():
            by_amc.setdefault(v["amc_id"], []).append(code)
        _discover_portal_ids(db, job, by_amc, held)

        today = date.today()
        windows_by_amc = {}
        for amc_id, codes in by_amc.items():
            start = min(held[c]["since"] for c in codes) - timedelta(days=10)
            if deep:  # 5 years back so 3Y/5Y trailing returns can be computed
                start = min(start, today - timedelta(days=1826 + 15))
            ws, cur = [], start
            while cur <= today:
                ws.append((cur, min(cur + timedelta(days=amfi.MAX_SPAN_DAYS), today)))
                cur += timedelta(days=amfi.MAX_SPAN_DAYS + 1)
            windows_by_amc[amc_id] = ws
        total = sum(len(w) for w in windows_by_amc.values())
        done = 0
        for amc_id, ws in windows_by_amc.items():
            amc = db.get(Amc, amc_id)
            code_to_id = {c: held[c]["id"] for c in by_amc[amc_id]}
            for a, b in ws:
                _progress(db, job, f"{amc.name}: {a:%d %b %Y} to {b:%d %b %Y}", done, total)
                pts = [
                    (code_to_id[p.amfi_code], _to_date(p.nav_date), Decimal(p.nav))
                    for p in amfi.iter_nav_points(amfi.stream_history(amc.amfi_portal_id, a, b))
                    if p.amfi_code in code_to_id
                ]
                store_points(db, job, pts)
                done += 1
                db.commit()
        _progress(db, job, "Updating latest NAVs", done, total)
        _daily_into(db, job, held)
        _finish(db, job)
    except Exception as exc:  # noqa: BLE001
        log.exception("NAV backfill failed")
        db.rollback()
        job = db.get(NavUpdateLog, job_id)
        _finish(db, job, f"{type(exc).__name__}: {exc}")
    finally:
        db.close()


def _daily_into(db: Session, job: NavUpdateLog, held: dict) -> None:
    text = amfi.download_navall(get_settings().amfi_navall_url)
    scheme_master.refresh_master(db, text)  # also refreshes latest_nav on every scheme
    pts = []
    for s in amfi.parse_navall(text):
        v = held.get(s.amfi_code)
        if v and s.nav and s.nav_date:
            try:
                pts.append((v["id"], _to_date(s.nav_date), Decimal(s.nav)))
            except (ValueError, ArithmeticError):
                continue
    store_points(db, job, pts)
    db.commit()


def run_daily(job_id) -> None:
    from app.db.session import SessionLocal

    db = SessionLocal()
    job = db.get(NavUpdateLog, job_id)
    try:
        family_id = db.execute(select(Holding.family_id).limit(1)).scalar_one_or_none()
        held = held_schemes(db, family_id) if family_id else {}
        _progress(db, job, "Downloading today's NAVs from AMFI", 0, 1)
        _daily_into(db, job, held)
        _finish(db, job)
    except Exception as exc:  # noqa: BLE001
        log.exception("NAV daily update failed")
        db.rollback()
        job = db.get(NavUpdateLog, job_id)
        _finish(db, job, f"{type(exc).__name__}: {exc}")
    finally:
        db.close()


def status(db: Session, family_id) -> dict:
    held = held_schemes(db, family_id)
    ids = [v["id"] for v in held.values()]
    cover = {}
    if ids:
        for sid, lo, hi, n in db.execute(
            select(
                NavHistory.scheme_id,
                func.min(NavHistory.nav_date),
                func.max(NavHistory.nav_date),
                func.count(),
            )
            .where(NavHistory.scheme_id.in_(ids), NavHistory.is_current)
            .group_by(NavHistory.scheme_id)
        ):
            cover[sid] = (lo, hi, n)
    latest_dates = [c[1] for c in cover.values()]
    last = db.execute(
        select(NavUpdateLog).order_by(NavUpdateLog.started_at.desc()).limit(1)
    ).scalar_one_or_none()
    return {
        "held_schemes": len(held),
        "schemes_with_history": len(cover),
        "history_from": min((c[0] for c in cover.values()), default=None),
        "latest_nav_date": max(latest_dates, default=None),
        "oldest_latest_nav_date": min(latest_dates, default=None),
        "last_job": _job_dict(last) if last else None,
    }


def _job_dict(j: NavUpdateLog) -> dict:
    return {
        "id": str(j.id), "kind": j.kind, "status": j.status, "started_at": j.started_at.isoformat(),
        "finished_at": j.finished_at.isoformat() if j.finished_at else None, "progress": j.progress,
        "rows_total": j.rows_total, "rows_inserted": j.rows_inserted, "rows_unchanged": j.rows_unchanged,
        "rows_corrected": j.rows_corrected, "error": j.error,
    }  # fmt: skip


def recent_jobs(db: Session, limit: int = 10) -> list[dict]:
    return [
        _job_dict(j)
        for j in db.execute(
            select(NavUpdateLog).order_by(NavUpdateLog.started_at.desc()).limit(limit)
        ).scalars()
    ]
