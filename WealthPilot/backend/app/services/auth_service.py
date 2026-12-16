"""Sign-in, sessions and who may see what. The first account is the owner of the existing family."""

import ipaddress
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core import security
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.models.foundation import (
    AuditLog,
    AuthSession,
    Family,
    FamilyAccess,
    FamilyAccessMember,
    FamilyMember,
    User,
)

MAX_FAILS = 5
LOCK_MINUTES = 15
TOUCH_EVERY = timedelta(minutes=5)
ROLES = ("OWNER", "EDITOR", "VIEWER")
_attempts: dict[str, deque] = defaultdict(deque)


def _now() -> datetime:
    return datetime.now(UTC)


def _throttle(ip: str | None, limit: int = 10, window: float = 60.0) -> None:
    """Per-address brake on sign-in attempts (in memory: fine for one local process)."""
    q = _attempts[ip or "?"]
    t = monotonic()
    while q and t - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        raise ServiceError(
            "TOO_MANY_ATTEMPTS", "Too many sign-in attempts. Wait a minute and try again.", 429
        )
    q.append(t)


def clear_throttle() -> None:
    _attempts.clear()


@dataclass
class Principal:
    user: User | None  # None only when AUTH_ENABLED=false
    family: Family
    role: str
    members: frozenset | None  # None = every member; otherwise only these member ids

    @property
    def can_write(self) -> bool:
        return self.role in ("OWNER", "EDITOR")

    @property
    def is_owner(self) -> bool:
        return self.role == "OWNER"

    @property
    def scoped(self) -> bool:
        return self.members is not None


def _ip(value: str | None) -> str | None:
    """Only a real IP address is stored; anything else (a proxy name, a test client) is dropped."""
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


def _norm_email(email: str | None) -> str:
    e = (email or "").strip().lower()
    if "@" not in e or len(e) > 254 or " " in e or e.startswith("@") or e.endswith("@"):
        raise ServiceError("BAD_EMAIL", "Enter a valid email address", 422)
    return e


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.cfg = get_settings()

    # ------------------------------------------------------------------ first run
    def user_count(self) -> int:
        return self.db.scalar(select(func.count()).select_from(User)) or 0

    def status(self) -> dict:
        return {
            "auth_enabled": self.cfg.auth_enabled,
            "setup_required": self.cfg.auth_enabled and self.user_count() == 0,
        }

    def setup(self, email, password, ip=None, ua=None) -> tuple[str, User]:
        """Create the owner. Only possible while there are no users at all, and it adopts the existing family."""
        self.db.execute(
            text("SELECT pg_advisory_xact_lock(8675309)")
        )  # two first-run requests cannot both win
        if self.user_count() > 0:
            raise ServiceError("SETUP_DONE", "An account already exists. Sign in instead.", 409)
        em = _norm_email(email)
        security.check_password_policy(password, em)
        fam = self.db.execute(
            select(Family).order_by(Family.created_at).limit(1)
        ).scalar_one_or_none()
        if fam is None:
            fam = Family(name="My Family")
            self.db.add(fam)
            self.db.flush()
        u = User(email=em, password_hash=security.hash_password(password))
        self.db.add(u)
        self.db.flush()
        self.db.add(FamilyAccess(user_id=u.id, family_id=fam.id, role="OWNER", member_scope="ALL"))
        self.db.add(
            AuditLog(
                family_id=fam.id,
                user_id=u.id,
                entity_type="user",
                entity_id=str(u.id),
                action="setup_owner",
            )
        )
        token = self._open_session(u, ip, ua)
        self.db.commit()
        return token, u

    # ------------------------------------------------------------------ sessions
    def _open_session(self, user: User, ip, ua) -> str:
        token = security.new_token()
        self.db.add(
            AuthSession(
                user_id=user.id, token_hash=security.token_hash(token), expires_at=_now() + timedelta(days=self.cfg.session_max_days),
                ip=_ip(ip), user_agent=(ua or "")[:200] or None,
            )
        )  # fmt: skip
        return token

    def login(self, email, password, ip=None, ua=None) -> tuple[str, User]:
        _throttle(ip)
        em = (email or "").strip().lower()
        u = self.db.execute(select(User).where(User.email == em)).scalar_one_or_none()
        if u is not None and u.locked_until and u.locked_until > _now():
            raise ServiceError(
                "ACCOUNT_LOCKED",
                f"Too many wrong passwords. Try again in {LOCK_MINUTES} minutes.",
                429,
            )
        ok = security.verify_password(u.password_hash if u else None, password or "")
        if not ok or u is None or not u.is_active:
            if u is not None and u.is_active:
                u.failed_logins += 1
                if u.failed_logins >= MAX_FAILS:
                    u.locked_until = _now() + timedelta(minutes=LOCK_MINUTES)
                    u.failed_logins = 0
                    self.db.add(
                        AuditLog(
                            user_id=u.id, entity_type="user", entity_id=str(u.id), action="locked"
                        )
                    )
                self.db.commit()
            raise ServiceError("BAD_CREDENTIALS", "The email or password is not right", 401)
        if not self._access_rows(u):
            raise ServiceError(
                "NO_ACCESS", "This account has no access to a family yet. Ask the owner.", 403
            )
        u.failed_logins, u.locked_until, u.last_login_at = 0, None, _now()
        if security.needs_rehash(u.password_hash):
            u.password_hash = security.hash_password(password)
        token = self._open_session(u, ip, ua)
        self.db.add(
            AuditLog(
                user_id=u.id, entity_type="user", entity_id=str(u.id), action="login", ip=_ip(ip)
            )
        )
        self.db.commit()
        return token, u

    def authenticate(self, token: str | None) -> tuple[User, AuthSession] | None:
        if not token:
            return None
        s = self.db.execute(
            select(AuthSession).where(AuthSession.token_hash == security.token_hash(token))
        ).scalar_one_or_none()
        now = _now()
        if (
            s is None
            or s.revoked_at
            or s.expires_at <= now
            or now - s.last_used_at > timedelta(hours=self.cfg.session_idle_hours)
        ):
            return None
        u = self.db.get(User, s.user_id)
        if u is None or not u.is_active:
            return None
        if now - s.last_used_at > TOUCH_EVERY:
            s.last_used_at = now
            self.db.commit()
        return u, s

    def logout(self, token: str | None) -> None:
        if token:
            s = self.db.execute(
                select(AuthSession).where(AuthSession.token_hash == security.token_hash(token))
            ).scalar_one_or_none()
            if s and not s.revoked_at:
                s.revoked_at = _now()
                self.db.commit()

    def revoke_all(self, user_id, except_hash: bytes | None = None) -> None:
        for s in self.db.execute(
            select(AuthSession).where(
                AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
            )
        ).scalars():
            if except_hash is None or s.token_hash != except_hash:
                s.revoked_at = _now()

    def list_sessions(self, user: User, current_hash: bytes | None) -> list[dict]:
        now = _now()
        rows = self.db.execute(
            select(AuthSession)
            .where(
                AuthSession.user_id == user.id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
            .order_by(AuthSession.last_used_at.desc())
        ).scalars()
        idle = timedelta(hours=self.cfg.session_idle_hours)
        return [
            {
                "id": str(x.id), "current": x.token_hash == current_hash, "signed_in": x.created_at.isoformat(),
                "last_used": x.last_used_at.isoformat(), "ip": x.ip, "device": x.user_agent,
            }
            for x in rows
            if now - x.last_used_at <= idle
        ]  # fmt: skip

    def revoke_session(self, user: User, session_id) -> None:
        try:
            s = self.db.get(AuthSession, UUID(str(session_id)))
        except ValueError:
            s = None
        if s is None or s.user_id != user.id:
            raise ServiceError("NOT_FOUND", "No such session", 404)
        if not s.revoked_at:
            s.revoked_at = _now()
            self.db.add(
                AuditLog(
                    user_id=user.id, entity_type="session", entity_id=str(s.id), action="revoke"
                )
            )
            self.db.commit()

    def revoke_others(self, user: User, keep_hash: bytes | None) -> None:
        self.revoke_all(user.id, except_hash=keep_hash)
        self.db.add(
            AuditLog(
                user_id=user.id,
                entity_type="session",
                entity_id=str(user.id),
                action="revoke_others",
            )
        )
        self.db.commit()

    def change_password(self, user: User, current: str, new: str, keep_hash: bytes | None) -> None:
        if not security.verify_password(user.password_hash, current or ""):
            raise ServiceError("BAD_CREDENTIALS", "The current password is not right", 401)
        security.check_password_policy(new, user.email)
        if security.verify_password(user.password_hash, new):
            raise ServiceError("WEAK_PASSWORD", "Choose a password you have not used just now", 422)
        user.password_hash, user.must_change_password = security.hash_password(new), False
        self.revoke_all(user.id, except_hash=keep_hash)  # other devices must sign in again
        self.db.add(
            AuditLog(
                user_id=user.id,
                entity_type="user",
                entity_id=str(user.id),
                action="change_password",
            )
        )
        self.db.commit()

    # ------------------------------------------------------------------ who may see what
    def _access_rows(self, user: User) -> list[FamilyAccess]:
        return list(
            self.db.execute(
                select(FamilyAccess)
                .where(FamilyAccess.user_id == user.id)
                .order_by(FamilyAccess.created_at)
            ).scalars()
        )

    def principal(self, user: User) -> Principal:
        rows = self._access_rows(user)
        if not rows:
            raise ServiceError("NO_ACCESS", "This account has no access to a family", 403)
        a = rows[0]
        members = None
        if a.member_scope == "LISTED":
            members = frozenset(
                self.db.execute(
                    select(FamilyAccessMember.member_id).where(FamilyAccessMember.access_id == a.id)
                ).scalars()
            )
        return Principal(
            user=user, family=self.db.get(Family, a.family_id), role=a.role, members=members
        )

    # ------------------------------------------------------------------ owner: manage access
    def _member_ids(self, family_id, ids) -> list[UUID]:
        out = []
        for i in ids or []:
            try:
                m = self.db.get(FamilyMember, UUID(str(i)))
            except ValueError:
                m = None
            if m is None or m.family_id != family_id:
                raise ServiceError("MEMBER_NOT_FOUND", "Family member not found", 404)
            out.append(m.id)
        return out

    def _check_grant(self, role, scope, member_ids):
        if role not in ROLES:
            raise ServiceError("BAD_VALUE", f"role must be one of {', '.join(ROLES)}", 422)
        if scope not in ("ALL", "LISTED"):
            raise ServiceError("BAD_VALUE", "scope must be ALL or LISTED", 422)
        if scope == "LISTED":
            if role != "VIEWER":
                raise ServiceError(
                    "BAD_VALUE", "Someone limited to chosen members can only be a Viewer", 422
                )
            if not member_ids:
                raise ServiceError(
                    "BAD_VALUE", "Choose at least one family member they may see", 422
                )

    def list_access(self, family: Family) -> list[dict]:
        out = []
        for a, u in self.db.execute(
            select(FamilyAccess, User)
            .join(User, User.id == FamilyAccess.user_id)
            .where(FamilyAccess.family_id == family.id)
            .order_by(User.email)
        ):
            mem = list(
                self.db.execute(
                    select(FamilyAccessMember.member_id).where(FamilyAccessMember.access_id == a.id)
                ).scalars()
            )
            out.append({
                "id": str(a.id), "user_id": str(u.id), "email": u.email, "role": a.role, "scope": a.member_scope, "member_ids": [str(m) for m in mem],
                "is_active": u.is_active, "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
                "must_change_password": u.must_change_password, "locked": bool(u.locked_until and u.locked_until > _now()),
            })  # fmt: skip
        return out

    def _owners_left(self, family_id, excluding_access=None) -> int:
        q = select(func.count()).select_from(FamilyAccess).join(User, User.id == FamilyAccess.user_id).where(
            FamilyAccess.family_id == family_id, FamilyAccess.role == "OWNER", User.is_active
        )  # fmt: skip
        if excluding_access:
            q = q.where(FamilyAccess.id != excluding_access)
        return self.db.scalar(q) or 0

    def _access(self, family: Family, access_id) -> tuple[FamilyAccess, User]:
        try:
            a = self.db.get(FamilyAccess, UUID(str(access_id)))
        except ValueError:
            a = None
        if a is None or a.family_id != family.id:
            raise ServiceError("NOT_FOUND", "Access entry not found", 404)
        return a, self.db.get(User, a.user_id)

    def _set_members(self, a: FamilyAccess, ids):
        for r in self.db.execute(
            select(FamilyAccessMember).where(FamilyAccessMember.access_id == a.id)
        ).scalars():
            self.db.delete(r)
        self.db.flush()
        for m in ids:
            self.db.add(FamilyAccessMember(access_id=a.id, member_id=m))

    def grant(self, actor: Principal, data: dict) -> dict:
        em = _norm_email(data.get("email"))
        role, scope = data.get("role", "VIEWER"), data.get("scope", "ALL")
        ids = self._member_ids(actor.family.id, data.get("member_ids"))
        self._check_grant(role, scope, ids)
        pw = data.get("initial_password")
        u = self.db.execute(select(User).where(User.email == em)).scalar_one_or_none()
        if u is not None:
            if self.db.execute(select(FamilyAccess.id).where(FamilyAccess.user_id == u.id)).first():
                raise ServiceError("ALREADY_HAS_ACCESS", "That person already has access", 409)
        else:
            security.check_password_policy(pw, em)
            u = User(email=em, password_hash=security.hash_password(pw), must_change_password=True)
            self.db.add(u)
            self.db.flush()
        a = FamilyAccess(
            user_id=u.id,
            family_id=actor.family.id,
            role=role,
            member_scope=scope,
            granted_by=actor.user.id if actor.user else None,
        )
        self.db.add(a)
        self.db.flush()
        self._set_members(a, ids if scope == "LISTED" else [])
        self.db.add(AuditLog(family_id=actor.family.id, user_id=actor.user.id if actor.user else None, entity_type="family_access", entity_id=str(a.id),
                             action="grant", after={"email": em, "role": role, "scope": scope, "members": len(ids)}))  # fmt: skip
        self.db.commit()
        return {"id": str(a.id)}

    def update_access(self, actor: Principal, access_id, data: dict) -> dict:
        a, u = self._access(actor.family, access_id)
        role, scope = data.get("role", a.role), data.get("scope", a.member_scope)
        ids = self._member_ids(actor.family.id, data["member_ids"]) if "member_ids" in data else list(
            self.db.execute(select(FamilyAccessMember.member_id).where(FamilyAccessMember.access_id == a.id)).scalars()
        )  # fmt: skip
        self._check_grant(role, scope, ids)
        active = data.get("is_active", u.is_active)
        loses_owner = a.role == "OWNER" and (role != "OWNER" or not active)
        if loses_owner and self._owners_left(actor.family.id, a.id) == 0:
            raise ServiceError("LAST_OWNER", "There must always be at least one active owner", 409)
        a.role, a.member_scope = role, scope
        self._set_members(a, ids if scope == "LISTED" else [])
        if "is_active" in data:
            u.is_active = bool(active)
        if not u.is_active or role != a.role:
            self.revoke_all(u.id)
        self.db.add(AuditLog(family_id=actor.family.id, user_id=actor.user.id if actor.user else None, entity_type="family_access", entity_id=str(a.id),
                             action="update", after={k: str(v) for k, v in data.items()}))  # fmt: skip
        self.db.commit()
        return {"id": str(a.id)}

    def reset_password(self, actor: Principal, access_id, new_password) -> dict:
        a, u = self._access(actor.family, access_id)
        security.check_password_policy(new_password, u.email)
        u.password_hash, u.must_change_password, u.failed_logins, u.locked_until = (
            security.hash_password(new_password),
            True,
            0,
            None,
        )
        self.revoke_all(u.id)
        self.db.add(
            AuditLog(
                family_id=actor.family.id,
                user_id=actor.user.id if actor.user else None,
                entity_type="user",
                entity_id=str(u.id),
                action="reset_password",
            )
        )
        self.db.commit()
        return {"id": str(a.id)}

    def remove_access(self, actor: Principal, access_id) -> dict:
        a, u = self._access(actor.family, access_id)
        if a.role == "OWNER" and self._owners_left(actor.family.id, a.id) == 0:
            raise ServiceError("LAST_OWNER", "There must always be at least one active owner", 409)
        self.revoke_all(u.id)
        self.db.add(AuditLog(family_id=actor.family.id, user_id=actor.user.id if actor.user else None, entity_type="family_access", entity_id=str(a.id), action="remove", before={"email": u.email}))  # fmt: skip
        self.db.delete(a)
        u.is_active = (
            False  # the account stays (audit trail points at it) but can no longer sign in
        )
        self.db.commit()
        return {"removed": True}
