from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import current_family
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family
from app.services import nav_service

router = APIRouter(prefix="/nav", tags=["nav"])


class UpdateIn(BaseModel):
    kind: Literal["DAILY", "BACKFILL"]
    deep: bool = False  # BACKFILL only: reach back 5 years (for 3Y/5Y trailing returns)


@router.get("/status")
def status(db: Session = Depends(get_db), family: Family = Depends(current_family)) -> dict:
    return nav_service.status(db, family.id)


@router.get("/jobs")
def jobs(db: Session = Depends(get_db)) -> dict:
    return {"items": nav_service.recent_jobs(db)}


@router.post("/update", status_code=202)
def update(
    body: UpdateIn,
    tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    family: Family = Depends(current_family),
) -> dict:
    """Starts a background NAV job (poll GET /nav/status). Only one job runs at a time."""
    if body.kind == "BACKFILL" and not nav_service.held_schemes(db, family.id):
        raise ServiceError(
            "NO_HOLDINGS", "Import a statement first; NAVs are fetched for the funds you hold.", 409
        )
    job = nav_service.start_job(db, body.kind)
    if body.kind == "BACKFILL":
        tasks.add_task(nav_service.run_backfill, job.id, body.deep)
    else:
        tasks.add_task(nav_service.run_daily, job.id)
    return nav_service._job_dict(job)
