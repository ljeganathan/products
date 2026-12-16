from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import current_family
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family
from app.services.import_service import ImportService

router = APIRouter(prefix="/imports", tags=["imports"])


def svc(db: Session = Depends(get_db), family: Family = Depends(current_family)) -> ImportService:
    return ImportService(db, family.id)


class ConfirmRequest(BaseModel):
    skip_rows: list[str] = Field(
        default_factory=list, description="Row ids to skip explicitly (e.g. rows with errors)"
    )
    accept_mismatch: bool = Field(
        False, description="Proceed although units/control totals differ from the CAS"
    )


class RollbackRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ResolutionItem(BaseModel):
    kind: Literal[
        "MAP_MEMBER",
        "MAP_SCHEME",
        "MAP_TXN_TYPE",
        "CHOOSE_FOLIO",
        "SKIP_ROWS",
        "UNSKIP_ROWS",
        "SOFT_DUP",
    ]
    member_id: str | None = None
    create_display_name: str | None = None
    relationship: str | None = None
    scheme_key: str | None = None
    raw_name: str | None = None
    scheme_id: str | None = None
    save_alias: bool = True
    desc_key: str | None = None
    txn_type: str | None = None
    folio_hash: str | None = None
    row_ids: list[str] = Field(default_factory=list)
    row_id: str | None = None
    decision: Literal["KEEP", "SKIP"] | None = None


class ResolutionRequest(BaseModel):
    items: list[ResolutionItem] = Field(min_length=1)


@router.post("/cas/upload", status_code=201)
async def upload_cas(file: UploadFile = File(...), s: ImportService = Depends(svc)) -> dict:
    content = await file.read()
    batch = s.upload(file.filename or "upload.xlsx", content)
    return s.batch_dict(batch)


@router.get("/history")
def history(s: ImportService = Depends(svc)) -> dict:
    return {"items": s.history()}


@router.get("/{batch_id}/preview")
def preview(batch_id: str, s: ImportService = Depends(svc)) -> dict:
    return s.preview(batch_id)


@router.get("/{batch_id}/rows")
def rows(
    batch_id: str, status: str | None = None, kind: Literal["HOLDING", "TRANSACTION"] | None = None,
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), s: ImportService = Depends(svc),
) -> dict:  # fmt: skip
    return s.rows(batch_id, status, kind, limit, offset)


@router.post("/{batch_id}/resolutions")
def resolutions(batch_id: str, body: ResolutionRequest, s: ImportService = Depends(svc)) -> dict:
    items = [i.model_dump(exclude_none=True) for i in body.items]
    for i in items:
        needed = {"MAP_SCHEME": ("scheme_key", "scheme_id"), "MAP_TXN_TYPE": ("desc_key", "txn_type"),
                  "CHOOSE_FOLIO": ("scheme_key", "folio_hash"), "SKIP_ROWS": ("row_ids",),
                  "UNSKIP_ROWS": ("row_ids",), "SOFT_DUP": ("row_id", "decision")}.get(i["kind"], ())  # fmt: skip
        missing = [k for k in needed if not i.get(k)]
        if missing:
            raise ServiceError(
                "RESOLUTION_INVALID", f"{i['kind']} requires {', '.join(missing)}", 422
            )
    return s.resolve(batch_id, items)


@router.post("/{batch_id}/confirm")
def confirm(
    batch_id: str, body: ConfirmRequest | None = None, s: ImportService = Depends(svc)
) -> dict:
    body = body or ConfirmRequest()
    return s.confirm(batch_id, body.skip_rows, body.accept_mismatch)


@router.post("/{batch_id}/rollback")
def rollback(batch_id: str, body: RollbackRequest, s: ImportService = Depends(svc)) -> dict:
    return s.rollback(batch_id, body.reason)


@router.get("/{batch_id}/reconciliation")
def reconciliation(batch_id: str, s: ImportService = Depends(svc)) -> dict:
    return s.reconciliation(batch_id)
