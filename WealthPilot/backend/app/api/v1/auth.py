from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import COOKIE, check_csrf, get_principal, require_owner, session_token
from app.core import security
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import FamilyMember
from app.services.auth_service import AuthService, Principal

router = APIRouter(tags=["auth"])
Db = Annotated[Session, Depends(get_db)]


class Credentials(BaseModel):
    email: str
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class GrantIn(BaseModel):
    email: str | None = None
    role: str | None = None
    scope: str | None = None
    member_ids: list[str] | None = None
    initial_password: str | None = None
    is_active: bool | None = None


class ResetIn(BaseModel):
    new_password: str


def _set_cookie(resp: Response, token: str) -> None:
    cfg = get_settings()
    resp.set_cookie(
        COOKIE, token, max_age=cfg.session_max_days * 86400, httponly=True, samesite="strict",
        secure=cfg.secure_cookies, path="/api",
    )  # fmt: skip


def _me(db: Session, p: Principal) -> dict:
    members = db.execute(
        select(FamilyMember)
        .where(FamilyMember.family_id == p.family.id)
        .order_by(FamilyMember.display_name)
    ).scalars()
    return {
        "auth_enabled": p.user is not None, "email": p.user.email if p.user else None, "role": p.role,
        "scoped": p.scoped, "can_write": p.can_write, "is_owner": p.is_owner,
        "must_change_password": bool(p.user and p.user.must_change_password),
        "family": {"id": str(p.family.id), "name": p.family.name},
        "visible_members": [{"id": str(m.id), "name": m.display_name} for m in members if p.members is None or m.id in p.members],
    }  # fmt: skip


def _client(request: Request) -> tuple[str | None, str | None]:
    return (request.client.host if request.client else None), request.headers.get("user-agent")


@router.get("/auth/status")
def status(db: Db):
    return AuthService(db).status()


@router.post("/auth/setup", status_code=201)
def setup(body: Credentials, request: Request, response: Response, db: Db):
    """First run only: the first person to set a password becomes the owner of the existing family."""
    check_csrf(request)
    token, user = AuthService(db).setup(body.email, body.password, *_client(request))
    _set_cookie(response, token)
    return {"email": user.email}


@router.post("/auth/login")
def login(body: Credentials, request: Request, response: Response, db: Db):
    check_csrf(request)
    token, user = AuthService(db).login(body.email, body.password, *_client(request))
    _set_cookie(response, token)
    return {"email": user.email, "must_change_password": user.must_change_password}


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Db):
    check_csrf(request)
    AuthService(db).logout(session_token(request))
    response.delete_cookie(COOKIE, path="/api")
    return {"signed_out": True}


@router.get("/auth/me")
def me(db: Db, p: Principal = Depends(get_principal)):
    return _me(db, p)


@router.post("/auth/change-password")
def change_password(
    body: PasswordChange, request: Request, db: Db, p: Principal = Depends(get_principal)
):
    if p.user is None:
        raise ServiceError("AUTH_OFF", "Sign-in is turned off", 409)
    tok = session_token(request)
    AuthService(db).change_password(
        p.user, body.current_password, body.new_password, security.token_hash(tok) if tok else None
    )
    return {"changed": True}


@router.get("/auth/sessions")
def sessions(request: Request, db: Db, p: Principal = Depends(get_principal)):
    if p.user is None:
        return {"items": []}
    tok = session_token(request)
    return {
        "items": AuthService(db).list_sessions(p.user, security.token_hash(tok) if tok else None)
    }


@router.post("/auth/sessions/revoke-others")
def revoke_others(request: Request, db: Db, p: Principal = Depends(get_principal)):
    if p.user is None:
        raise ServiceError("AUTH_OFF", "Sign-in is turned off", 409)
    tok = session_token(request)
    AuthService(db).revoke_others(p.user, security.token_hash(tok) if tok else None)
    return {"ok": True}


@router.delete("/auth/sessions/{session_id}")
def revoke_session(session_id: str, db: Db, p: Principal = Depends(get_principal)):
    if p.user is None:
        raise ServiceError("AUTH_OFF", "Sign-in is turned off", 409)
    AuthService(db).revoke_session(p.user, session_id)
    return {"ok": True}


# ---------------------------------------------------------------------- owner: who can sign in
@router.get("/family/access")
def list_access(db: Db, p: Principal = Depends(require_owner)):
    return {"items": AuthService(db).list_access(p.family)}


@router.post("/family/access", status_code=201)
def grant(body: GrantIn, db: Db, p: Principal = Depends(require_owner)):
    return AuthService(db).grant(p, body.model_dump(exclude_unset=True))


@router.patch("/family/access/{access_id}")
def update_access(access_id: str, body: GrantIn, db: Db, p: Principal = Depends(require_owner)):
    return AuthService(db).update_access(p, access_id, body.model_dump(exclude_unset=True))


@router.post("/family/access/{access_id}/reset-password")
def reset_password(access_id: str, body: ResetIn, db: Db, p: Principal = Depends(require_owner)):
    return AuthService(db).reset_password(p, access_id, body.new_password)


@router.delete("/family/access/{access_id}")
def remove_access(access_id: str, db: Db, p: Principal = Depends(require_owner)):
    return AuthService(db).remove_access(p, access_id)
