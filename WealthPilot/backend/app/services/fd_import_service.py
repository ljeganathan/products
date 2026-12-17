"""Import fixed deposits from a bank summary file, with an explicit decision for every row.

Two steps and nothing stored in between: preview reads the file and says what each row is; commit reads the
same file again and applies only the decisions given. The account number is never stored, only its last 4
digits and a keyed hash used to recognise the same deposit in a later file. Every row ends up as exactly
one outcome (added, updated, linked, skipped), and nothing is silently dropped or overwritten."""

import re
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.domain.importing.parsers.fd_summary import FdFileError, FdRow, parse_grid, read_grid
from app.models.foundation import AuditLog, FamilyMember
from app.models.projections import FixedDeposit
from app.services.fd_service import FDService

ZERO = Decimal(0)
ACTIONS = {
    "NEW": ("ADD", "SKIP"),
    "CHANGED": ("UPDATE", "SKIP"),
    "MATCHES_MANUAL": ("LINK", "ADD", "SKIP"),
}
DEFAULT = {
    "NEW": "ADD",
    "CHANGED": "UPDATE",
    "MATCHES_MANUAL": "LINK",
}  # what the screen pre-selects
# Only NEW is applied without an explicit choice; every other change needs the user to confirm it.
IMPLICIT = {"NEW": "ADD"}
NOTE = "Imported from a bank file"


def _bank_norm(b: str) -> str:
    return re.sub(r"[^a-z0-9]", "", b.lower())


def _pct(r: Decimal | None) -> str | None:
    return str((r * 100).quantize(Decimal("0.01"))) if r is not None else None


def _tokens(name: str | None) -> set[str]:
    return {t for t in re.split(r"[^a-z]+", (name or "").lower()) if len(t) >= 3}


class FdImportService:
    def __init__(self, db: Session, family_id, user_id=None):
        self.db, self.family_id, self.user_id = db, family_id, user_id
        self.fds = FDService(db, family_id, user_id)

    # ------------------------------------------------------------------ reading
    def _read(self, filename: str, content: bytes, bank: str | None):
        if len(content) > get_settings().max_upload_bytes:
            raise ServiceError("UPLOAD_TOO_LARGE", "File exceeds the upload size limit", 413)
        try:
            f = parse_grid(read_grid(content, filename))
        except FdFileError as e:
            raise ServiceError("FD_FILE_UNREADABLE", str(e), 422) from None
        name = (bank or f.bank or "").strip()
        if not name:
            raise ServiceError(
                "BANK_REQUIRED", "The bank name could not be found in the file. Type it in.", 422
            )
        return f, name

    def _key(self, bank: str, r: FdRow) -> str | None:
        if not (r.account and r.start_date):
            return None
        return crypto.blind_index(
            f"fd|{_bank_norm(bank)}|{r.account}|{r.start_date.isoformat()}"
        ).hex()

    def _suggest_member(self, owner: str | None):
        want = _tokens(owner)
        if not want:
            return None
        hits = [
            m for m in self.db.execute(select(FamilyMember).where(FamilyMember.family_id == self.family_id)).scalars()
            if want & _tokens(m.display_name)
        ]  # fmt: skip
        return str(hits[0].id) if len(hits) == 1 else None

    # ------------------------------------------------------------------ classification
    def _existing(self, keys: list[str]) -> dict[str, FixedDeposit]:
        if not keys:
            return {}
        q = select(FixedDeposit).where(
            FixedDeposit.family_id == self.family_id, FixedDeposit.import_key.in_(keys)
        )
        return {fd.import_key: fd for fd in self.db.execute(q).scalars()}

    def _manual(self, bank: str) -> list[FixedDeposit]:
        q = select(FixedDeposit).where(
            FixedDeposit.family_id == self.family_id,
            FixedDeposit.import_key.is_(None),
            FixedDeposit.status == "ACTIVE",
        )
        return [
            fd for fd in self.db.execute(q).scalars() if _bank_norm(fd.bank) == _bank_norm(bank)
        ]

    @staticmethod
    def _diffs(fd: FixedDeposit, r: FdRow) -> list[dict]:
        out = []
        for label, old, new in (
            ("Amount deposited", fd.principal, r.principal), ("Maturity amount", fd.maturity_amount, r.maturity_amount),
            ("Maturity date", fd.maturity_date, r.maturity_date),
        ):  # fmt: skip
            if (old.quantize(Decimal("0.01")) if isinstance(old, Decimal) else old) != (
                new.quantize(Decimal("0.01")) if isinstance(new, Decimal) else new
            ):
                out.append(
                    {
                        "field": label,
                        "old": str(old) if old is not None else None,
                        "new": str(new) if new is not None else None,
                    }
                )
        if fd.interest_rate.quantize(Decimal("0.0001")) != (r.rate or ZERO).quantize(
            Decimal("0.0001")
        ):
            out.append(
                {"field": "Interest rate", "old": _pct(fd.interest_rate), "new": _pct(r.rate)}
            )
        return out

    def _classify(self, f, bank: str) -> list[dict]:
        keys = [k for k in (self._key(bank, r) for r in f.rows) if k]
        existing = self._existing(keys)
        manual = self._manual(bank)
        used_manual: set = set()
        seen: dict[str, int] = {}
        out = []
        for r in f.rows:
            key = self._key(bank, r)
            row = {
                "key": key, "sr": r.sr, "account_masked": f"XXXXXXXXXX{r.last4}" if r.last4 else None, "branch": r.branch, "owner": r.owner,
                "principal": str(r.principal) if r.principal is not None else None,
                "maturity_amount": str(r.maturity_amount) if r.maturity_amount is not None else None,
                "maturity_date": r.maturity_date.isoformat() if r.maturity_date else None,
                "start_date": r.start_date.isoformat() if r.start_date else None, "interest_rate_pct": _pct(r.rate),
                "issues": list(r.issues), "diffs": [], "existing": None, "note": None,
            }  # fmt: skip
            if r.issues or not key:
                row.update(status="INVALID", allowed=["SKIP"], default="SKIP")
            elif key in seen:
                row.update(
                    status="DUPLICATE_IN_FILE",
                    allowed=["SKIP"],
                    default="SKIP",
                    note=f"Same deposit as row {seen[key]} of this file.",
                )
            elif key in existing:
                fd = existing[key]
                row["existing"] = {"id": str(fd.id), "label": fd.label or fd.bank}
                diffs = self._diffs(fd, r)
                if fd.status == "CLOSED":
                    row.update(
                        status="ALREADY_CLOSED",
                        allowed=["SKIP"],
                        default="SKIP",
                        note="You closed this deposit here earlier.",
                    )
                elif not diffs:
                    row.update(
                        status="DUPLICATE",
                        allowed=["SKIP"],
                        default="SKIP",
                        note="Already imported, nothing has changed.",
                    )
                else:
                    row.update(status="CHANGED", diffs=diffs, allowed=list(ACTIONS["CHANGED"]), default=DEFAULT["CHANGED"],
                               note="Already imported, but the bank now shows different figures.")  # fmt: skip
            else:
                twin = next(
                    (m for m in manual if m.id not in used_manual and m.start_date == r.start_date and m.maturity_date == r.maturity_date
                     and abs(m.principal - r.principal) <= 1),
                    None,
                )  # fmt: skip
                if twin:
                    used_manual.add(twin.id)
                    row.update(status="MATCHES_MANUAL", existing={"id": str(twin.id), "label": twin.label or twin.bank}, allowed=list(ACTIONS["MATCHES_MANUAL"]),
                               default=DEFAULT["MATCHES_MANUAL"], note="Looks like a deposit you added by hand.")  # fmt: skip
                else:
                    row.update(status="NEW", allowed=list(ACTIONS["NEW"]), default=DEFAULT["NEW"])
            if key and key not in seen:
                seen[key] = r.sr
            out.append(row)
        return out

    # ------------------------------------------------------------------ preview
    def preview(
        self, filename: str, content: bytes, member_id: str | None = None, bank: str | None = None
    ) -> dict:
        f, bank_name = self._read(filename, content, bank)
        rows = self._classify(f, bank_name)
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        total = sum((r.principal or ZERO for r in f.rows), ZERO)
        in_file = {r["key"] for r in rows if r["key"]}
        gone = [
            {"id": str(fd.id), "label": fd.label or fd.bank, "account_last4": fd.account_last4, "principal": str(fd.principal), "maturity_date": fd.maturity_date.isoformat()}
            for fd in self.db.execute(
                select(FixedDeposit).where(FixedDeposit.family_id == self.family_id, FixedDeposit.source == "IMPORT", FixedDeposit.status == "ACTIVE")
            ).scalars()
            if _bank_norm(fd.bank) == _bank_norm(bank_name) and fd.import_key not in in_file
        ]  # fmt: skip
        return {
            "file": {"name": filename, "bank": bank_name, "bank_found": bool(f.bank), "owner_name": f.owner_name, "rows": len(f.rows)},
            "suggested_member_id": self._suggest_member(f.owner_name), "member_id": member_id,
            "rows": rows, "counts": counts,
            "totals": {
                "principal": str(total), "stated_principal": str(f.stated_total_principal) if f.stated_total_principal is not None else None,
                "matches_stated": f.stated_total_principal is None or f.stated_total_principal == total,
            },
            "not_in_file": gone,
        }  # fmt: skip

    # ------------------------------------------------------------------ commit
    def commit(
        self,
        filename: str,
        content: bytes,
        member_id: str,
        bank: str | None,
        decisions: dict[str, str],
    ) -> dict:
        if not member_id:
            raise ServiceError("MEMBER_REQUIRED", "Choose whose deposits these are.", 422)
        member = self.fds._member(member_id)
        f, bank_name = self._read(filename, content, bank)
        rows = self._classify(f, bank_name)
        by_sr = {r.sr: r for r in f.rows}
        unknown = set(decisions) - {r["key"] for r in rows if r["key"]}
        if unknown:
            raise ServiceError(
                "DECISION_UNKNOWN",
                "A decision refers to a deposit that is not in this file. Preview the file again.",
                409,
            )
        results, counts = [], {"added": 0, "updated": 0, "linked": 0, "skipped": 0}
        for row in rows:
            r = by_sr[row["sr"]]
            action = decisions.get(row["key"]) if row["key"] else None
            if action is None:
                action = IMPLICIT.get(row["status"], "SKIP")
            if action not in row["allowed"]:
                raise ServiceError(
                    "DECISION_NOT_ALLOWED",
                    f"Row {row['sr']} is {row['status'].lower().replace('_', ' ')}; it cannot be {action.lower()}ed.",
                    422,
                )
            outcome = {
                "sr": row["sr"],
                "account_masked": row["account_masked"],
                "status": row["status"],
                "action": action,
                "fd_id": None,
            }
            if action == "ADD":
                fd = FixedDeposit(
                    family_id=self.family_id, member_id=member.id, bank="-", principal=Decimal(1), interest_rate=ZERO, compounding="quarterly",
                    start_date=r.start_date, maturity_date=r.maturity_date,
                )  # fmt: skip
                self.fds._apply(fd, {
                    "bank": bank_name, "principal": r.principal, "interest_rate": r.rate, "maturity_amount": r.maturity_amount,
                    "notes": f"{NOTE} (account ending {r.last4})",
                })  # fmt: skip
                fd.source, fd.account_last4, fd.import_key = "IMPORT", r.last4, row["key"]
                self.db.add(fd)
                self.db.flush()
                self.fds._audit(
                    fd,
                    "import_add",
                    {"bank": bank_name, "principal": str(fd.principal), "account_last4": r.last4},
                )
                outcome["fd_id"] = str(fd.id)
                counts["added"] += 1
            elif action == "UPDATE":
                fd = self.fds.get(row["existing"]["id"])
                before = {d["field"]: d["old"] for d in row["diffs"]}
                self.fds._apply(
                    fd,
                    {
                        "principal": r.principal,
                        "interest_rate": r.rate,
                        "maturity_amount": r.maturity_amount,
                        "maturity_date": r.maturity_date,
                    },
                )
                self.fds._audit(
                    fd,
                    "import_update",
                    {"before": before, "after": {d["field"]: d["new"] for d in row["diffs"]}},
                )
                outcome["fd_id"] = str(fd.id)
                counts["updated"] += 1
            elif action == "LINK":
                fd = self.fds.get(row["existing"]["id"])
                fd.source, fd.account_last4, fd.import_key = "IMPORT", r.last4, row["key"]
                filled = fd.maturity_amount is None and r.maturity_amount is not None
                if filled:  # only a blank is filled in; figures you entered are left as they are
                    fd.maturity_amount = r.maturity_amount
                self.fds._audit(
                    fd, "import_link", {"account_last4": r.last4, "maturity_amount_filled": filled}
                )
                outcome["fd_id"] = str(fd.id)
                counts["linked"] += 1
            else:
                counts["skipped"] += 1
            results.append(outcome)
        self.db.add(
            AuditLog(
                family_id=self.family_id, user_id=self.user_id, entity_type="fd_import", entity_id=filename[:100], action="import",
                after={"bank": bank_name, "rows": len(rows), **counts, "on": date.today().isoformat()},
            )
        )  # fmt: skip
        self.db.commit()
        return {"counts": counts, "results": results, "bank": bank_name}
