"""Who is calling, and what they may touch. Every family endpoint uses `current_family`, which now
requires a signed-in user, makes writes need Owner/Editor rights, and keeps member-limited viewers
to the read-only endpoints that filter by member."""

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ServiceError
from app.db.session import get_db
from app.models.foundation import Family
from app.services.auth_service import AuthService, Principal

COOKIE = "wp_session"
SAFE = {"GET", "HEAD", "OPTIONS"}
# Read-only endpoints that filter by the caller's members. Everything else is closed to a member-limited viewer.
SCOPED_OK = {
    "/api/v1/family", "/api/v1/family/members", "/api/v1/platforms",
    "/api/v1/portfolio/holdings", "/api/v1/portfolio/valuation", "/api/v1/portfolio/summary",
    "/api/v1/portfolio/value-history", "/api/v1/portfolio/overview", "/api/v1/portfolio/transactions",
    "/api/v1/analytics/returns-summary", "/api/v1/analytics/fd-comparison", "/api/v1/analytics/holdings",
    "/api/v1/analytics/trailing", "/api/v1/analytics/concentration", "/api/v1/analytics/realised",
    "/api/v1/sip", "/api/v1/sip/upcoming", "/api/v1/reports/capital-gains",
    "/api/v1/reports/export/holdings", "/api/v1/reports/export/transactions", "/api/v1/reports/export/capital-gains",
}  # fmt: skip


def check_csrf(request: Request) -> None:
    """The cookie is SameSite=Strict; on top of that, changes must carry a header a foreign site cannot add."""
    if request.method not in SAFE and request.headers.get("x-wp-client") != "web":
        raise ServiceError("CSRF", "Request not allowed from this origin", 403)


def session_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE)


def get_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    if not get_settings().auth_enabled:
        fam = db.execute(select(Family).order_by(Family.created_at).limit(1)).scalar_one_or_none()
        if fam is None:
            fam = Family(name="My Family")
            db.add(fam)
            db.commit()
        return Principal(user=None, family=fam, role="OWNER", members=None)
    check_csrf(request)
    svc = AuthService(db)
    found = svc.authenticate(session_token(request))
    if found is None:
        raise ServiceError("NOT_AUTHENTICATED", "Please sign in", 401)
    user, _ = found
    if user.must_change_password and request.url.path not in (
        "/api/v1/auth/me",
        "/api/v1/auth/change-password",
        "/api/v1/auth/logout",
    ):
        raise ServiceError("PASSWORD_CHANGE_REQUIRED", "Choose a new password to continue", 403)
    p = svc.principal(user)
    db.info["user_id"] = (
        user.id
    )  # audit rows written during this request are attributed to the caller
    return p


def current_family(request: Request, p: Principal = Depends(get_principal)) -> Family:
    if request.method not in SAFE and not p.can_write:
        raise ServiceError("READ_ONLY", "Your access is read-only", 403)
    if p.scoped:
        # none of the allow-listed paths has a path parameter, so the literal request path is an exact match
        if request.method != "GET" or request.url.path.rstrip("/") not in SCOPED_OK:
            raise ServiceError("NOT_PERMITTED", "Your access does not include this page", 403)
    return p.family


def member_scope(p: Principal = Depends(get_principal)) -> frozenset | None:
    """None = may see every member; otherwise the only member ids this caller may see."""
    return p.members


def require_owner(request: Request, p: Principal = Depends(get_principal)) -> Principal:
    if not p.is_owner:
        raise ServiceError("OWNER_ONLY", "Only an owner can do this", 403)
    return p
