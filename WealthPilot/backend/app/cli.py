"""Local admin commands, run on the machine that hosts WealthPilot:

    docker compose exec api python -m app.cli reset-password you@example.com
    docker compose exec api python -m app.cli list-users

The password is typed at a prompt (never on the command line, so it stays out of shell history)."""

import sys
from getpass import getpass

from sqlalchemy import select

from app.core import security
from app.core.errors import ServiceError
from app.db.session import SessionLocal
from app.models.foundation import AuditLog, AuthSession, FamilyAccess, User
from app.services.auth_service import AuthService


def reset_password(email: str) -> int:
    with SessionLocal() as db:
        u = db.execute(select(User).where(User.email == email.strip().lower())).scalar_one_or_none()
        if u is None:
            print("No account with that email.")
            return 1
        pw = getpass("New password: ")
        if pw != getpass("Again: "):
            print("The two entries differ.")
            return 1
        try:
            security.check_password_policy(pw, u.email)
        except ServiceError as e:
            print(e.message)
            return 1
        u.password_hash, u.must_change_password, u.failed_logins, u.locked_until, u.is_active = (
            security.hash_password(pw),
            False,
            0,
            None,
            True,
        )
        AuthService(db).revoke_all(u.id)
        db.add(
            AuditLog(
                user_id=None,
                entity_type="user",
                entity_id=str(u.id),
                action="reset_password_cli",
                note="from the command line",
            )
        )
        db.commit()
        print("Password changed. Every device was signed out.")
        return 0


def list_users() -> int:
    with SessionLocal() as db:
        for u in db.execute(select(User).order_by(User.email)).scalars():
            role = db.scalar(select(FamilyAccess.role).where(FamilyAccess.user_id == u.id))
            live = db.scalar(
                select(AuthSession.id)
                .where(AuthSession.user_id == u.id, AuthSession.revoked_at.is_(None))
                .limit(1)
            )
            print(
                f"{u.email}\t{role}\t{'active' if u.is_active else 'off'}\t{'signed in' if live else ''}"
            )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "reset-password":
        return reset_password(argv[2])
    if len(argv) == 2 and argv[1] == "list-users":
        return list_users()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
