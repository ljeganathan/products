"""CAS import use-cases: upload -> stage (validate/resolve/dedupe/reconcile) -> preview -> confirm / rollback.

Nothing here writes to the ledger (transactions/holdings/folios) until `confirm`, which runs in one
DB transaction. `stage` is deterministic and re-run after every user resolution, so the preview is
always a pure function of (stored raw rows, resolutions, current DB state).
"""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.domain.importing.classifier import (
    UNKNOWN,
    classify,
    compile_rules,
    description_key,
    extract_arn,
    extract_instalment,
    extract_switch_ref,
)
from app.domain.importing.fingerprint import assign_occurrences, fingerprint
from app.domain.importing.normalise import (
    ParseError,
    clean,
    mask_folio_numbers,
    name_key,
    parse_date,
    parse_decimal,
)
from app.domain.importing.parsers.mfcentral_xlsx import (
    PARSER_VERSION,
    CasParseError,
    parse_workbook,
)
from app.domain.importing.switch_pairing import Leg, pair_switches
from app.models.foundation import AuditLog, FamilyMember
from app.models.ledger import (
    CasReportedHolding,
    ClassificationRule,
    Folio,
    Holding,
    ImportBatch,
    ImportRow,
    InvestmentSource,
    MutualFundScheme,
    PlatformArn,
    ReconciliationItem,
    ReconciliationRun,
    SchemeAlias,
    Transaction,
    TransactionLink,
)
from app.services.allocation_service import AllocationService
from app.services.scheme_master import get_matcher

UNIT_TOL = Decimal("0.0005")
MONEY_TOL = Decimal("1.00")
Q2 = Decimal("0.01")
CASH_FLOW_BY_TYPE = {
    "PURCHASE": True, "SIP_PURCHASE": True, "REDEMPTION": True, "SWP": True, "DIVIDEND_PAYOUT": True,
    "SWITCH_IN": False, "SWITCH_OUT": False, "STP_IN": False, "STP_OUT": False, "DIVIDEND_REINVEST": False,
    "BONUS": False, "NON_FINANCIAL": False, "CHARGE": False, "TRANSFER_IN": False, "TRANSFER_OUT": False,
    "OTHER": False,
}  # fmt: skip


def _s(x: Decimal | None) -> str | None:
    return None if x is None else str(x)


def _issue(code: str, severity: str, message: str) -> dict:
    return {"code": code, "severity": severity, "message": message}


# --------------------------------------------------------------------------- in-memory row contexts
@dataclass
class H:  # holding (portfolio sheet) row
    row: ImportRow
    scheme_key: str
    scheme_name: str
    amc: str
    category: str
    folio_raw: str
    folio_hash: bytes
    units: Decimal | None = None
    invested: Decimal | None = None
    current: Decimal | None = None
    returns: Decimal | None = None
    scheme_id: str | None = None
    issues: list[dict] = field(default_factory=list)


@dataclass
class T:  # transaction row
    row: ImportRow
    desc: str
    scheme_key: str
    scheme_name: str
    txn_date: date | None = None
    nav: Decimal | None = None
    units: Decimal | None = None
    amount: Decimal | None = None
    txn_type: str = UNKNOWN
    is_cf: bool = False
    desc_key: str = ""
    folio_hash: bytes | None = None
    folio_last4: str = ""
    scheme_id: str | None = None
    arn: str | None = None
    instalment: tuple[int, int | None] | None = None
    swref: Any = None
    fp: bytes | None = None
    pair_row_id: str | None = None
    issues: list[dict] = field(default_factory=list)
    status: str = "NEW"

    def has(self, sev: str) -> bool:
        return any(i["severity"] == sev for i in self.issues)


class ImportService:
    def __init__(self, db: Session, family_id, user_id=None):
        self.db = db
        self.family_id = family_id
        self.user_id = user_id

    # ------------------------------------------------------------------ upload
    def upload(self, file_name: str, content: bytes) -> ImportBatch:
        if len(content) > get_settings().max_upload_bytes:
            raise ServiceError("UPLOAD_TOO_LARGE", "File exceeds the upload size limit", 413)
        if not file_name.lower().endswith(".xlsx"):
            raise ServiceError("UPLOAD_BAD_TYPE", "Only .xlsx files are accepted", 415)
        try:
            parsed = parse_workbook(content)
        except CasParseError as exc:
            raise ServiceError(exc.code, exc.message, 422) from exc

        pan = crypto.normalise_pan(parsed.header["pan"])
        if not crypto.is_valid_pan(pan):
            raise ServiceError(
                "E_PAN_INVALID", "The PAN in the workbook is not a valid PAN format", 422
            )
        pan_hash = crypto.blind_index(pan)
        member = self.db.execute(
            select(FamilyMember).where(
                FamilyMember.family_id == self.family_id, FamilyMember.pan_hash == pan_hash
            )
        ).scalar_one_or_none()

        source = self.db.execute(
            select(InvestmentSource).where(InvestmentSource.code == "MFCENTRAL_CAS_XLSX")
        ).scalar_one()
        sha = hashlib.sha256(content).hexdigest()
        period_from = period_to = None
        notes: list[str] = []
        for key in ("from_date", "to_date"):
            try:
                val = parse_date(parsed.header.get(key, ""))
            except ParseError:
                val = None
                notes.append(f"Header {key} unreadable")
            if key == "from_date":
                period_from = val
            else:
                period_to = val

        batch = ImportBatch(
            family_id=self.family_id, member_id=member.id if member else None, source_id=source.id,
            file_name=file_name[:300], file_sha256=sha, uploaded_by=self.user_id,
            status="UPLOADED", period_from=period_from, period_to=period_to, parser_version=PARSER_VERSION,
            pan_hash=pan_hash, pan_enc=crypto.encrypt(pan), pan_masked=crypto.mask(pan, 3),
            header_name=parsed.header.get("name"), header_totals=parsed.totals,
            resolutions={}, summary={"notes": notes + parsed.warnings},
        )  # fmt: skip
        self.db.add(batch)
        self.db.flush()

        for r in parsed.holdings:
            v = r.values
            folio = clean(v.get("folio", ""))
            raw = {k: val for k, val in v.items() if k != "folio"}
            raw["folio_masked"] = crypto.mask(folio, 3)
            self.db.add(ImportRow(
                batch_id=batch.id, sheet=parsed.holdings_sheet, row_number=r.row_number, row_kind="HOLDING",
                raw=raw, secret_enc=crypto.encrypt(json.dumps({"folio": folio})),
            ))  # fmt: skip
        for r in parsed.transactions:
            v = r.values
            desc = v.get("description", "")
            raw = {**v, "description": mask_folio_numbers(desc)}
            self.db.add(ImportRow(
                batch_id=batch.id, sheet=parsed.transactions_sheet, row_number=r.row_number,
                row_kind="TRANSACTION", raw=raw, secret_enc=crypto.encrypt(json.dumps({"description": desc})),
            ))  # fmt: skip
        self.db.flush()

        self.stage(batch)
        batch.status = "PREVIEWED"
        self._audit(
            "import_batch",
            batch.id,
            "upload",
            after={"file": file_name, "rows": len(parsed.transactions)},
        )
        self.db.commit()
        return batch

    # ------------------------------------------------------------------ stage
    def stage(self, batch: ImportBatch) -> dict:
        db = self.db
        res: dict = batch.resolutions or {}
        rows = db.execute(
            select(ImportRow).where(ImportRow.batch_id == batch.id).order_by(ImportRow.row_kind, ImportRow.row_number)
        ).scalars().all()  # fmt: skip
        skip_ids = set(res.get("skip_rows", []))
        member_id = str(batch.member_id) if batch.member_id else None

        rules = compile_rules([
            (r.regex, r.txn_type, r.is_cash_flow)
            for r in db.execute(
                select(ClassificationRule).where(ClassificationRule.active).order_by(ClassificationRule.priority)
            ).scalars()
        ])  # fmt: skip
        aliases = {
            a.alias_normalised: str(a.scheme_id)
            for a in db.execute(select(SchemeAlias).where(SchemeAlias.confirmed_by_user)).scalars()
        }
        matcher = get_matcher(db)
        scheme_cache: dict[str, dict] = {}

        def resolve_scheme(raw_name: str) -> dict:
            key = name_key(raw_name)
            if key in scheme_cache:
                return scheme_cache[key]
            if key in res.get("scheme_map", {}):
                out = {
                    "status": "AUTO",
                    "scheme_id": res["scheme_map"][key],
                    "candidates": [],
                    "via": "user",
                }
            elif key in aliases:
                out = {
                    "status": "AUTO",
                    "scheme_id": aliases[key],
                    "candidates": [],
                    "via": "alias",
                }
            else:
                m = matcher.match(raw_name)
                out = {
                    "status": m.status, "scheme_id": m.scheme_id, "via": "auto", "reason": m.reason,
                    "candidates": [
                        {"scheme_id": c.scheme_id, "display_name": c.display_name, "score": c.score}
                        for c in m.candidates
                    ],
                }  # fmt: skip
            scheme_cache[key] = out
            return out

        # ---- holdings sheet rows
        hs: list[H] = []
        for r in (x for x in rows if x.row_kind == "HOLDING"):
            secret = json.loads(crypto.decrypt(r.secret_enc))
            folio_raw = secret["folio"]
            raw = r.raw
            h = H(
                row=r, scheme_key=name_key(raw.get("scheme_name", "")), scheme_name=clean(raw.get("scheme_name", "")),
                amc=clean(raw.get("amc", "")), category=clean(raw.get("category", "")), folio_raw=folio_raw,
                folio_hash=crypto.blind_index(crypto.normalise_folio(folio_raw)),
            )  # fmt: skip
            for attr, key in (
                ("units", "units"),
                ("invested", "invested"),
                ("current", "current"),
                ("returns", "returns"),
            ):
                try:
                    setattr(h, attr, parse_decimal(raw.get(key, ""), key))
                except ParseError as e:
                    h.issues.append(_issue(e.code, "ERROR", e.message))
            if not h.scheme_name:
                h.issues.append(_issue("E_MISSING_FIELD", "ERROR", "Scheme name is empty"))
            if not folio_raw:
                h.issues.append(_issue("E_MISSING_FIELD", "ERROR", "Folio is empty"))
            hs.append(h)

        scheme_to_folios: dict[str, dict[str, H]] = defaultdict(
            dict
        )  # scheme_key -> folio_hash.hex -> H
        for h in hs:
            scheme_to_folios[h.scheme_key].setdefault(h.folio_hash.hex(), h)

        # ---- transaction rows
        ts: list[T] = []
        today = date.today()
        for r in (x for x in rows if x.row_kind == "TRANSACTION"):
            desc = json.loads(crypto.decrypt(r.secret_enc))["description"]
            raw = r.raw
            t = T(row=r, desc=desc, scheme_key=name_key(raw.get("scheme_name", "")),
                  scheme_name=clean(raw.get("scheme_name", "")), desc_key=description_key(desc))  # fmt: skip
            for attr, key, kind in (("txn_date", "date", "date"), ("nav", "nav", "dec"),
                                    ("units", "units", "dec"), ("amount", "amount", "dec")):  # fmt: skip
                try:
                    setattr(
                        t,
                        attr,
                        parse_date(raw.get(key, ""))
                        if kind == "date"
                        else parse_decimal(raw.get(key, ""), key),
                    )
                except ParseError as e:
                    t.issues.append(_issue(e.code, "ERROR", e.message))
            if not t.scheme_name:
                t.issues.append(_issue("E_MISSING_FIELD", "ERROR", "Scheme name is empty"))
            # classify (user mapping only fills UNKNOWN; rules always win)
            t.txn_type, t.is_cf = classify(desc, rules)
            if t.txn_type == UNKNOWN and t.desc_key in res.get("type_map", {}):
                t.txn_type = res["type_map"][t.desc_key]
                t.is_cf = CASH_FLOW_BY_TYPE.get(t.txn_type, False)
            if t.txn_type == UNKNOWN:
                t.issues.append(_issue("E_UNKNOWN_TXN_TYPE", "RESOLVE",
                                       "Transaction description is not recognised; choose its type"))  # fmt: skip
            t.arn = extract_arn(desc)
            t.instalment = extract_instalment(desc)
            t.swref = extract_switch_ref(desc)
            ts.append(t)

        # ---- scheme resolution (holdings + transactions share the same cache)
        for h in hs:
            m = resolve_scheme(h.scheme_name)
            h.scheme_id = m["scheme_id"]
        for t in ts:
            m = (
                resolve_scheme(t.scheme_name)
                if t.scheme_name
                else {"scheme_id": None, "status": "NONE"}
            )
            t.scheme_id = m["scheme_id"]
            if t.scheme_id is None and t.scheme_name:
                t.issues.append(
                    _issue(
                        "E_SCHEME_UNRESOLVED",
                        "RESOLVE",
                        "Scheme could not be matched to an AMFI scheme",
                    )
                )

        # ---- folio resolution for transactions
        for t in ts:
            cands = scheme_to_folios.get(t.scheme_key, {})
            chosen = res.get("folio_map", {}).get(t.scheme_key)
            if chosen and chosen in cands:
                h = cands[chosen]
            elif len(cands) == 1:
                h = next(iter(cands.values()))
            elif len(cands) > 1:
                t.issues.append(
                    _issue(
                        "E_FOLIO_AMBIGUOUS",
                        "RESOLVE",
                        "This scheme appears in more than one folio; choose one",
                    )
                )
                continue
            else:
                if t.scheme_name:
                    t.issues.append(
                        _issue(
                            "E_FOLIO_UNKNOWN",
                            "ERROR",
                            "Scheme is not in the portfolio sheet, so its folio is unknown",
                        )
                    )
                continue
            t.folio_hash = h.folio_hash
            t.folio_last4 = crypto.mask(h.folio_raw, 4)[-4:]

        # ---- field validation
        for t in ts:
            if t.units is not None and t.amount is not None:
                if t.units * t.amount < 0:
                    t.issues.append(
                        _issue("E_SIGN_MISMATCH", "ERROR", "Units and amount have opposite signs")
                    )
                if t.txn_type == "NON_FINANCIAL" and (t.units != 0 or t.amount != 0):
                    t.issues.append(
                        _issue(
                            "E_NON_FINANCIAL_VALUES",
                            "ERROR",
                            "Administrative row carries units/amount",
                        )
                    )
                if t.nav and t.units and t.amount and t.nav != 0:
                    err = abs(t.nav * t.units - t.amount) / abs(t.amount)
                    if err > Decimal("0.05"):
                        t.issues.append(
                            _issue(
                                "E_NAV_AMOUNT_MISMATCH",
                                "ERROR",
                                f"NAV x units differs from amount by {err:.1%}",
                            )
                        )
                    elif err > Decimal("0.01"):
                        t.issues.append(
                            _issue(
                                "W_NAV_AMOUNT_MISMATCH",
                                "WARNING",
                                f"NAV x units differs from amount by {err:.1%}",
                            )
                        )
            if t.txn_date and t.txn_date > today:
                t.issues.append(
                    _issue("E_FUTURE_DATE", "ERROR", "Transaction date is in the future")
                )
            if (
                t.txn_type == "REDEMPTION"
                and t.units is not None
                and t.units != 0
                and abs(t.units) < Decimal("1")
                and abs(t.amount or 0) < Decimal("1000")
                and "Directly credited" in t.desc
            ):
                t.issues.append(_issue("W_POSSIBLE_SWP", "INFO", "Very small redemption; may be a systematic withdrawal (SWP)"))  # fmt: skip

        # ---- switch pairing (only resolved, parseable legs)
        legs: list[Leg] = []
        by_idx: dict[int, T] = {}
        for i, t in enumerate(ts):
            if (
                t.txn_type in ("SWITCH_OUT", "SWITCH_IN")
                and t.folio_hash
                and t.txn_date
                and t.amount is not None
            ):
                cp_folio = (
                    crypto.blind_index(crypto.normalise_folio(t.swref.folio)).hex()
                    if t.swref
                    else ""
                )
                legs.append(Leg(
                    idx=i, is_out=t.txn_type == "SWITCH_OUT", scheme_key=t.scheme_key, folio=t.folio_hash.hex(),
                    txn_date=t.txn_date, amount=abs(t.amount),
                    cp_scheme_key=name_key(t.swref.scheme_name) if t.swref else "", cp_folio=cp_folio,
                ))  # fmt: skip
                by_idx[i] = t
        pairs, unpaired = pair_switches(legs)
        for p in pairs:
            o, i_ = ts[p.out_idx], ts[p.in_idx]
            o.is_cf = i_.is_cf = False
            o.pair_row_id, i_.pair_row_id = str(i_.row.id), str(o.row.id)
        for idx in unpaired:
            t = ts[idx]
            t.is_cf = True
            t.issues.append(
                _issue(
                    "W_SWITCH_UNPAIRED",
                    "WARNING",
                    "Switch leg has no matching counter-leg; treated as an external cash flow",
                )
            )
        for t in ts:
            if t.txn_type in ("SWITCH_OUT", "SWITCH_IN") and t not in by_idx.values():
                t.is_cf = True

        # ---- fingerprints
        ident = []
        for t in ts:
            ok = (
                member_id
                and t.folio_hash
                and t.scheme_id
                and t.txn_date
                and t.units is not None
                and t.amount is not None
            )
            ident.append(
                (t.folio_hash, t.scheme_id, t.txn_date, t.txn_type, t.units, t.nav, t.amount)
                if ok
                else None
            )
        occ = assign_occurrences([k if k else ("__unresolved__", i) for i, k in enumerate(ident)])
        for t, k, o in zip(ts, ident, occ, strict=True):
            if k:
                t.fp = fingerprint(
                    member_id,
                    t.folio_hash,
                    t.scheme_id,
                    t.txn_date,
                    t.txn_type,
                    t.units,
                    t.nav,
                    t.amount,
                    o,
                )

        # ---- duplicate detection against the live ledger
        existing_fp: set[bytes] = set()
        soft_index: dict[tuple, list[bytes]] = defaultdict(list)
        timelines: dict[tuple, list[tuple[date, Decimal]]] = defaultdict(list)
        existing_units: dict[tuple, Decimal] = defaultdict(lambda: Decimal(0))
        if member_id:
            q = (
                select(
                    Transaction.fingerprint,
                    Transaction.txn_date,
                    Transaction.units,
                    Folio.folio_hash,
                    Holding.scheme_id,
                )
                .join(Holding, Holding.id == Transaction.holding_id)
                .join(Folio, Folio.id == Holding.folio_id)
                .where(Transaction.member_id == batch.member_id, Transaction.status == "ACTIVE")
            )
            for fp_, d_, u_, fh_, sid_ in db.execute(q):
                existing_fp.add(bytes(fp_))
                soft_index[(bytes(fh_), str(sid_), d_, u_)].append(bytes(fp_))
                timelines[(bytes(fh_), str(sid_))].append((d_, u_))
                existing_units[(bytes(fh_), str(sid_))] += u_

        soft_keep = set(res.get("soft_keep", []))
        for t in ts:
            if t.fp is None:
                continue
            if t.fp in existing_fp:
                t.status = "DUPLICATE"
                t.issues.append(
                    _issue(
                        "I_DUPLICATE",
                        "INFO",
                        "Already in the ledger (identical fingerprint); skipped",
                    )
                )
            elif t.txn_type != "NON_FINANCIAL" and soft_index.get(
                (t.folio_hash, t.scheme_id, t.txn_date, t.units)
            ):
                if str(t.row.id) not in soft_keep:
                    t.status = "SOFT_DUPLICATE"
                    t.issues.append(_issue("W_SOFT_DUPLICATE", "RESOLVE", "A ledger entry with the same date and units exists but differs in type/NAV/amount; keep both or skip"))  # fmt: skip

        # ---- final per-row status
        for t in ts:
            rid = str(t.row.id)
            if rid in skip_ids:
                t.status = "SKIPPED_BY_USER"
            elif t.has("ERROR"):
                t.status = "ERROR"
            elif t.has("RESOLVE") and t.status != "SOFT_DUPLICATE":
                t.status = "NEEDS_RESOLUTION"
            elif t.status in ("DUPLICATE", "SOFT_DUPLICATE"):
                pass
            elif t.txn_type == "NON_FINANCIAL":
                t.status = "NON_FINANCIAL"
            else:
                t.status = "NEW"

        # ---- negative-balance replay (ledger + new rows)
        by_holding: dict[tuple, list[T]] = defaultdict(list)
        for t in ts:
            if t.status == "NEW" and t.folio_hash and t.scheme_id:
                by_holding[(t.folio_hash, t.scheme_id)].append(t)
        for key, new_rows in by_holding.items():
            events = [(d_, u_, None) for d_, u_ in timelines.get(key, [])] + [
                (t.txn_date, t.units, t) for t in new_rows
            ]
            events.sort(key=lambda e: (e[0], -e[1]))
            running = Decimal(0)
            for _d, u_, t in events:
                running += u_
                if running < -UNIT_TOL and t is not None:
                    t.issues.append(
                        _issue(
                            "E_NEGATIVE_BALANCE", "ERROR", "Running units would go below zero here"
                        )
                    )
                    t.status = "ERROR"
                    break

        # ---- holding rows: status, per-holding reconciliation
        new_units: dict[tuple, Decimal] = defaultdict(lambda: Decimal(0))
        for t in ts:
            if t.status == "NEW" and t.folio_hash:
                new_units[(t.folio_hash, t.scheme_id or t.scheme_key)] += t.units
        holding_preview = []
        for h in hs:
            if h.scheme_id is None:
                h.issues.append(
                    _issue(
                        "E_SCHEME_UNRESOLVED",
                        "RESOLVE",
                        "Scheme could not be matched to an AMFI scheme",
                    )
                )
            key = (h.folio_hash, h.scheme_id)
            base = existing_units.get(key, Decimal(0)) if h.scheme_id else Decimal(0)
            added = new_units.get((h.folio_hash, h.scheme_id or h.scheme_key), Decimal(0))
            derived = base + added
            diff = (derived - h.units) if h.units is not None else None
            ok = diff is not None and abs(diff) <= UNIT_TOL
            if h.units is not None and not ok:
                h.issues.append(
                    _issue(
                        "R_UNITS_MISMATCH",
                        "WARNING",
                        f"Ledger-derived units {derived} differ from CAS units {h.units}",
                    )
                )
            rid = str(h.row.id)
            h.row.status = (
                "SKIPPED_BY_USER" if rid in skip_ids else
                "ERROR" if any(i["severity"] == "ERROR" for i in h.issues) else
                "NEEDS_RESOLUTION" if any(i["severity"] == "RESOLVE" for i in h.issues) else "NEW"
            )  # fmt: skip
            holding_preview.append({
                "row_id": rid, "scheme_name": h.scheme_name, "scheme_id": h.scheme_id, "folio_masked": crypto.mask(h.folio_raw, 3),
                "cas_units": _s(h.units), "ledger_units_before": _s(base), "new_units": _s(added),
                "derived_units": _s(derived), "diff": _s(diff), "ok": ok,
            })  # fmt: skip

        # ---- control totals
        tot = batch.header_totals or {}
        control = {}
        for key, attr in (
            ("invested", "invested"),
            ("current", "current"),
            ("profit_loss", "returns"),
        ):
            try:
                reported = parse_decimal(tot.get(key, ""), key)
            except ParseError:
                control[key] = {"reported": None, "sum_of_rows": None, "ok": None}
                continue
            s_ = sum((getattr(h, attr) or Decimal(0) for h in hs), Decimal(0))
            control[key] = {
                "reported": _s(reported),
                "sum_of_rows": _s(s_),
                "ok": abs(reported - s_) <= MONEY_TOL,
            }

        # ---- ledger rows missing from this file inside its period (informational)
        missing = []
        if member_id and batch.period_from and batch.period_to:
            file_fps = {t.fp for t in ts if t.fp}
            q = (
                select(Transaction.fingerprint, Transaction.txn_date, Transaction.units, Transaction.gross_amount, MutualFundScheme.display_name)
                .join(Holding, Holding.id == Transaction.holding_id)
                .join(MutualFundScheme, MutualFundScheme.id == Holding.scheme_id)
                .where(Transaction.member_id == batch.member_id, Transaction.status == "ACTIVE",
                       Transaction.txn_date >= batch.period_from, Transaction.txn_date <= batch.period_to)
            )  # fmt: skip
            for fp_, d_, u_, a_, dn in db.execute(q):
                if bytes(fp_) not in file_fps:
                    missing.append(
                        {"date": d_.isoformat(), "scheme": dn, "units": _s(u_), "amount": _s(a_)}
                    )

        # ---- persist per-row results
        for t in ts:
            t.row.status = t.status
            t.row.issues = t.issues
            t.row.fingerprint = t.fp
            t.row.normalised = {
                "scheme_key": t.scheme_key, "scheme_id": t.scheme_id, "txn_type": t.txn_type, "is_cash_flow": t.is_cf,
                "txn_date": t.txn_date.isoformat() if t.txn_date else None, "units": _s(t.units), "nav": _s(t.nav),
                "gross_amount": _s(t.amount), "folio_last4": t.folio_last4, "desc_key": t.desc_key, "arn": t.arn,
                "instalment": list(t.instalment) if t.instalment else None, "pair_row_id": t.pair_row_id,
                "folio_hash": t.folio_hash.hex() if t.folio_hash else None,
            }  # fmt: skip
        for h in hs:
            h.row.issues = h.issues
            h.row.normalised = {
                "scheme_key": h.scheme_key, "scheme_id": h.scheme_id, "units": _s(h.units), "invested": _s(h.invested),
                "current": _s(h.current), "returns": _s(h.returns), "folio_hash": h.folio_hash.hex(),
                "folio_masked": crypto.mask(h.folio_raw, 3), "amc": h.amc, "category": h.category,
            }  # fmt: skip

        # ---- resolution tasks for the UI
        tasks = self._tasks(batch, hs, ts, resolve_scheme, scheme_to_folios)
        counts = defaultdict(int)
        for t in ts:
            counts[t.status] += 1
        n_fin = sum(1 for t in ts if t.txn_type != "NON_FINANCIAL")
        blocking = []
        if not batch.member_id:
            blocking.append("PAN is not mapped to a family member")
        if counts["ERROR"] or any(h.row.status == "ERROR" for h in hs):
            blocking.append(
                f"{counts['ERROR']} transaction row(s) have errors (fix, or explicitly skip them)"
            )
        if (
            counts["NEEDS_RESOLUTION"]
            or counts["SOFT_DUPLICATE"]
            or any(h.row.status == "NEEDS_RESOLUTION" for h in hs)
        ):
            blocking.append("Some items need your decision (see resolution tasks)")
        mismatch = [p for p in holding_preview if not p["ok"]]
        mismatch_flag = bool(mismatch) or any(c["ok"] is False for c in control.values())
        summary = {
            "notes": (batch.summary or {}).get("notes", []),
            "counts": {"rows": len(ts), "financial": n_fin, "non_financial": len(ts) - n_fin, **dict(counts)},
            "holdings": {"rows": len(hs), "exited": sum(1 for h in hs if h.units == 0), "units_ok": len(hs) - len(mismatch), "units_mismatch": len(mismatch)},
            "control_totals": control, "switch_pairs": {"paired": len(pairs), "unpaired": len(unpaired)},
            "missing_in_file": {"count": len(missing), "sample": missing[:20]},
            "holding_preview": holding_preview, "tasks": tasks, "blocking": blocking,
            "reconciliation_mismatch": mismatch_flag,
            "can_confirm": not blocking, "identical_file_batches": self._identical_batches(batch),
        }  # fmt: skip
        batch.summary = summary
        self.db.flush()
        self._ctx = {"hs": hs, "ts": ts, "pairs": pairs}  # for confirm in the same call
        return summary

    # ------------------------------------------------------------------ helpers for stage
    def _identical_batches(self, batch: ImportBatch) -> list[str]:
        q = select(ImportBatch.id).where(
            ImportBatch.family_id == self.family_id, ImportBatch.file_sha256 == batch.file_sha256,
            ImportBatch.id != batch.id, ImportBatch.status == "CONFIRMED",
        )  # fmt: skip
        return [str(x) for x in self.db.execute(q).scalars()]

    def _tasks(self, batch, hs, ts, resolve_scheme, scheme_to_folios) -> dict:
        members = [
            {"id": str(m.id), "display_name": m.display_name, "pan_last4": m.pan_last4}
            for m in self.db.execute(select(FamilyMember).where(FamilyMember.family_id == self.family_id, FamilyMember.is_active)).scalars()
        ]  # fmt: skip
        schemes: dict[str, dict] = {}
        for x in [*hs, *ts]:
            if x.scheme_id is None and x.scheme_name:
                d = schemes.setdefault(
                    x.scheme_key, {"scheme_key": x.scheme_key, "raw_name": x.scheme_name, "rows": 0}
                )
                d["rows"] += 1
                m = resolve_scheme(x.scheme_name)
                d["candidates"], d["reason"] = m.get("candidates", []), m.get("reason", "")
        self._enrich_scheme_tasks(schemes, hs)
        types: dict[str, dict] = {}
        for t in ts:
            if t.txn_type == UNKNOWN:
                d = types.setdefault(
                    t.desc_key,
                    {"desc_key": t.desc_key, "example": mask_folio_numbers(t.desc), "rows": 0},
                )
                d["rows"] += 1
        folios = []
        for key, cands in scheme_to_folios.items():
            if len(cands) > 1:
                folios.append({"scheme_key": key, "candidates": [
                    {"folio_hash": fh, "folio_masked": crypto.mask(h.folio_raw, 3)} for fh, h in cands.items()]})  # fmt: skip
        soft = [{"row_id": str(t.row.id), "row_number": t.row.row_number, "scheme": t.scheme_name, "date": t.txn_date.isoformat(), "units": _s(t.units), "amount": _s(t.amount)}
                for t in ts if t.status == "SOFT_DUPLICATE"]  # fmt: skip
        return {
            "member": {"needed": batch.member_id is None, "header_name": batch.header_name, "pan_masked": batch.pan_masked, "family_members": members},
            "schemes": list(schemes.values()), "txn_types": list(types.values()), "folios": folios, "soft_duplicates": soft,
        }  # fmt: skip

    def _enrich_scheme_tasks(self, schemes: dict[str, dict], hs: list) -> None:
        """Give each candidate its AMFI code/ISIN/latest NAV, and rank by NAV evidence.
        Evidence = NAV implied by the statement (current value / units) vs AMFI's latest NAV.
        It orders and *suggests*; it never auto-selects."""
        ids = {c["scheme_id"] for d in schemes.values() for c in d["candidates"]}
        info = {}
        if ids:
            for r in self.db.execute(
                select(
                    MutualFundScheme.id,
                    MutualFundScheme.amfi_code,
                    MutualFundScheme.isin_growth,
                    MutualFundScheme.latest_nav,
                    MutualFundScheme.latest_nav_date,
                    MutualFundScheme.plan,
                    MutualFundScheme.option,
                ).where(MutualFundScheme.id.in_(ids))
            ):
                info[str(r[0])] = r
        derived: dict[str, Decimal] = {}
        for h in hs:
            if h.units and h.current and h.units > 0:
                derived[h.scheme_key] = h.current / h.units
        for key, d in schemes.items():
            dn = derived.get(key)
            d["cas_implied_nav"] = _s(dn.quantize(Decimal("0.0001"))) if dn else None
            for c in d["candidates"]:
                r = info.get(c["scheme_id"])
                if not r:
                    continue
                c.update(amfi_code=r[1], isin=r[2], plan=r[5], option=r[6],
                         latest_nav=_s(r[3]), latest_nav_date=r[4].isoformat() if r[4] else None)  # fmt: skip
                c["nav_gap_pct"] = None
                if dn and r[3]:
                    c["nav_gap_pct"] = round(float(abs(r[3] - dn) / dn * 100), 2)
            d["candidates"].sort(
                key=lambda c: (
                    -round(c["score"], 1),
                    c["nav_gap_pct"] if c.get("nav_gap_pct") is not None else 1e9,
                    -c["score"],
                )
            )
            best = d["candidates"][0] if d["candidates"] else None
            d["suggested_scheme_id"] = (
                best["scheme_id"]
                if best and (best.get("nav_gap_pct") is None or best["nav_gap_pct"] <= 3.0)
                else None
            )

    # ------------------------------------------------------------------ preview / rows / history
    def get_batch(self, batch_id, lock: bool = False) -> ImportBatch:
        q = select(ImportBatch).where(
            ImportBatch.id == batch_id, ImportBatch.family_id == self.family_id
        )
        if lock:
            q = q.with_for_update()
        b = self.db.execute(q).scalar_one_or_none()
        if b is None:
            raise ServiceError("IMPORT_NOT_FOUND", "Import batch not found", 404)
        return b

    def preview(self, batch_id) -> dict:
        b = self.get_batch(batch_id)
        return self.batch_dict(b)

    def batch_dict(self, b: ImportBatch) -> dict:
        return {
            "batch_id": str(b.id), "file_name": b.file_name, "status": b.status, "uploaded_at": b.uploaded_at.isoformat(),
            "confirmed_at": b.confirmed_at.isoformat() if b.confirmed_at else None,
            "rolled_back_at": b.rolled_back_at.isoformat() if b.rolled_back_at else None,
            "rollback_reason": b.rollback_reason,
            "member_id": str(b.member_id) if b.member_id else None, "pan_masked": b.pan_masked, "header_name": b.header_name,
            "period": {"from": b.period_from.isoformat() if b.period_from else None, "to": b.period_to.isoformat() if b.period_to else None},
            "parser_version": b.parser_version, **(b.summary or {}),
        }  # fmt: skip

    def rows(self, batch_id, status: str | None, kind: str | None, limit: int, offset: int) -> dict:
        self.get_batch(batch_id)
        q = select(ImportRow).where(ImportRow.batch_id == batch_id)
        if status:
            q = q.where(ImportRow.status == status)
        if kind:
            q = q.where(ImportRow.row_kind == kind)
        total = self.db.scalar(select(func.count()).select_from(q.subquery())) or 0
        items = (
            self.db.execute(
                q.order_by(ImportRow.row_kind, ImportRow.row_number).limit(limit).offset(offset)
            )
            .scalars()
            .all()
        )
        return {"total": total, "items": [
            {"id": str(r.id), "sheet": r.sheet, "row_number": r.row_number, "kind": r.row_kind, "status": r.status,
             "raw": r.raw, "normalised": r.normalised, "issues": r.issues} for r in items]}  # fmt: skip

    def history(self, limit: int = 50) -> list[dict]:
        bs = self.db.execute(select(ImportBatch).where(ImportBatch.family_id == self.family_id)
                             .order_by(ImportBatch.uploaded_at.desc()).limit(limit)).scalars().all()  # fmt: skip
        out = []
        for b in bs:
            s = b.summary or {}
            out.append({
                "batch_id": str(b.id), "file_name": b.file_name, "status": b.status, "uploaded_at": b.uploaded_at.isoformat(),
                "confirmed_at": b.confirmed_at.isoformat() if b.confirmed_at else None, "pan_masked": b.pan_masked,
                "header_name": b.header_name, "counts": s.get("counts", {}), "member_id": str(b.member_id) if b.member_id else None,
            })  # fmt: skip
        return out

    # ------------------------------------------------------------------ resolutions
    def resolve(self, batch_id, items: list[dict]) -> dict:
        b = self.get_batch(batch_id, lock=True)
        if b.status not in ("UPLOADED", "PREVIEWED"):
            raise ServiceError(
                "IMPORT_STATE", f"Batch is {b.status}; resolutions are no longer possible", 409
            )
        res = json.loads(json.dumps(b.resolutions or {}))
        for it in items:
            kind = it.get("kind")
            if kind == "MAP_MEMBER":
                b.member_id = self._map_member(b, it)
            elif kind == "MAP_SCHEME":
                sid = it["scheme_id"]
                if not self.db.get(MutualFundScheme, sid):
                    raise ServiceError("SCHEME_NOT_FOUND", "Chosen scheme does not exist", 404)
                res.setdefault("scheme_map", {})[it["scheme_key"]] = sid
                if it.get("save_alias", True):
                    self._save_alias(
                        it["scheme_key"], it.get("raw_name") or it["scheme_key"], sid, b.source_id
                    )
            elif kind == "MAP_TXN_TYPE":
                from app.models.ledger import TXN_TYPES

                if it["txn_type"] not in TXN_TYPES:
                    raise ServiceError("TXN_TYPE_INVALID", "Unknown transaction type", 422)
                res.setdefault("type_map", {})[it["desc_key"]] = it["txn_type"]
            elif kind == "CHOOSE_FOLIO":
                res.setdefault("folio_map", {})[it["scheme_key"]] = it["folio_hash"]
            elif kind == "SKIP_ROWS":
                res["skip_rows"] = sorted(set(res.get("skip_rows", [])) | set(it["row_ids"]))
            elif kind == "UNSKIP_ROWS":
                res["skip_rows"] = sorted(set(res.get("skip_rows", [])) - set(it["row_ids"]))
            elif kind == "SOFT_DUP":
                key = "soft_keep" if it["decision"] == "KEEP" else "skip_rows"
                res[key] = sorted(set(res.get(key, [])) | {it["row_id"]})
            else:
                raise ServiceError("RESOLUTION_UNKNOWN", f"Unknown resolution kind {kind!r}", 422)
        b.resolutions = res
        self.stage(b)
        self._audit(
            "import_batch", b.id, "resolve", after={"kinds": [i.get("kind") for i in items]}
        )
        self.db.commit()
        return self.batch_dict(b)

    def _map_member(self, b: ImportBatch, it: dict):
        if it.get("member_id"):
            m = self.db.execute(
                select(FamilyMember).where(
                    FamilyMember.id == it["member_id"], FamilyMember.family_id == self.family_id
                )
            ).scalar_one_or_none()
            if m is None:
                raise ServiceError("MEMBER_NOT_FOUND", "Family member not found", 404)
            if m.pan_hash is not None and m.pan_hash != b.pan_hash:
                raise ServiceError(
                    "MEMBER_PAN_CONFLICT", "That member already has a different PAN", 409
                )
            if m.pan_hash is None:
                pan = crypto.decrypt(b.pan_enc)
                m.pan_enc, m.pan_hash, m.pan_last4 = crypto.encrypt(pan), b.pan_hash, pan[-4:]
            return m.id
        name = clean(it.get("create_display_name", ""))
        if not name:
            raise ServiceError(
                "MEMBER_NAME_REQUIRED", "Provide an existing member or a name for the new one", 422
            )
        pan = crypto.decrypt(b.pan_enc)
        m = FamilyMember(family_id=self.family_id, display_name=name, relationship=it.get("relationship"),
                         pan_enc=crypto.encrypt(pan), pan_hash=b.pan_hash, pan_last4=pan[-4:])  # fmt: skip
        self.db.add(m)
        self.db.flush()
        self._audit(
            "family_member", m.id, "create", after={"display_name": name, "via": "import_mapping"}
        )
        return m.id

    def _save_alias(self, key: str, raw: str, scheme_id: str, source_id):
        existing = self.db.execute(
            select(SchemeAlias).where(SchemeAlias.alias_normalised == key)
        ).scalar_one_or_none()
        if existing:
            existing.scheme_id, existing.confirmed_by_user, existing.confirmed_at = (
                scheme_id,
                True,
                datetime.now(UTC),
            )
        else:
            self.db.add(SchemeAlias(scheme_id=scheme_id, alias_normalised=key, alias_raw=raw[:400], source_id=source_id,
                                    confirmed_by_user=True, confirmed_at=datetime.now(UTC)))  # fmt: skip

    # ------------------------------------------------------------------ confirm
    def confirm(
        self, batch_id, skip_rows: list[str] | None = None, accept_mismatch: bool = False
    ) -> dict:
        db = self.db
        b = self.get_batch(batch_id, lock=True)
        if b.status == "CONFIRMED":
            return self.batch_dict(b)  # idempotent
        if b.status != "PREVIEWED":
            raise ServiceError("IMPORT_STATE", f"Batch is {b.status}; it cannot be confirmed", 409)
        if skip_rows:
            res = json.loads(json.dumps(b.resolutions or {}))
            res["skip_rows"] = sorted(set(res.get("skip_rows", [])) | set(skip_rows))
            b.resolutions = res
        summary = self.stage(
            b
        )  # recompute inside the confirming transaction: never trust a stale preview
        if not summary["can_confirm"]:
            raise ServiceError(
                "IMPORT_BLOCKED", "Import cannot be confirmed yet", 409, details=summary["blocking"]
            )
        if summary["reconciliation_mismatch"] and not accept_mismatch:
            raise ServiceError("IMPORT_RECONCILIATION_MISMATCH",
                               "Ledger-derived units or control totals do not match the CAS. Review, or confirm with accept_mismatch.",
                               409, details=summary["holding_preview"])  # fmt: skip

        hs: list[H] = self._ctx["hs"]
        ts: list[T] = self._ctx["ts"]
        pairs = self._ctx["pairs"]
        member = db.get(FamilyMember, b.member_id)
        arn_platform = {a.arn: a.platform_id for a in db.execute(select(PlatformArn)).scalars()}
        folio_cache: dict[tuple, Folio] = {}
        holding_cache: dict[tuple, Holding] = {}
        folio_raw_by_hash = {h.folio_hash: h.folio_raw for h in hs}
        scheme_cache: dict[str, MutualFundScheme] = {}

        def scheme(sid: str) -> MutualFundScheme:
            if sid not in scheme_cache:
                scheme_cache[sid] = db.get(MutualFundScheme, sid)
            return scheme_cache[sid]

        def holding_for(folio_hash: bytes, scheme_id: str) -> Holding:
            key = (folio_hash, scheme_id)
            if key in holding_cache:
                return holding_cache[key]
            sch = scheme(scheme_id)
            fkey = (folio_hash, sch.amc_id)
            folio = (
                folio_cache.get(fkey)
                or db.execute(
                    select(Folio).where(
                        Folio.member_id == member.id,
                        Folio.amc_id == sch.amc_id,
                        Folio.folio_hash == folio_hash,
                    )
                ).scalar_one_or_none()
            )
            if folio is None:
                raw = folio_raw_by_hash[folio_hash]
                folio = Folio(family_id=member.family_id, member_id=member.id, amc_id=sch.amc_id, folio_enc=crypto.encrypt(raw),
                              folio_hash=folio_hash, folio_last4=crypto.mask(raw, 4)[-4:])  # fmt: skip
                db.add(folio)
                db.flush()
            folio_cache[fkey] = folio
            h = db.execute(
                select(Holding).where(Holding.folio_id == folio.id, Holding.scheme_id == sch.id)
            ).scalar_one_or_none()
            if h is None:
                h = Holding(
                    family_id=member.family_id,
                    member_id=member.id,
                    folio_id=folio.id,
                    scheme_id=sch.id,
                )
                db.add(h)
                db.flush()
            holding_cache[key] = h
            return h

        txn_by_row: dict[str, Transaction] = {}
        created = 0
        for t in ts:
            if t.status not in ("NEW", "NON_FINANCIAL"):
                continue
            hold = holding_for(t.folio_hash, t.scheme_id)
            if (
                t.arn
                and hold.platform_source == "UNSET"
                and t.arn.replace("ARN-", "") in {k.replace("ARN-", "") for k in arn_platform}
            ):
                for k, pid in arn_platform.items():
                    if k.replace("ARN-", "") == t.arn.replace("ARN-", ""):
                        hold.platform_id, hold.platform_source = pid, "SUGGESTED_ARN"
            cash = (Decimal(0) - t.amount) if t.is_cf else Decimal(0)
            txn = Transaction(
                family_id=member.family_id, member_id=member.id, holding_id=hold.id, txn_date=t.txn_date,
                txn_type=t.txn_type, units=t.units, nav=t.nav if t.nav else None, gross_amount=t.amount.quantize(Q2),
                net_cash_flow=cash.quantize(Q2), is_cash_flow=t.is_cf, source_id=b.source_id, import_batch_id=b.id,
                import_row_id=t.row.id, original_description=t.row.raw.get("description", ""), raw_payload=t.row.raw,
                distributor_arn=t.arn, fingerprint=t.fp, status="ACTIVE",
            )  # fmt: skip
            db.add(txn)
            txn_by_row[str(t.row.id)] = txn
            created += 1
        db.flush()

        pair_ids: dict = {}
        for p in pairs:
            o, i_ = (
                txn_by_row.get(str(ts[p.out_idx].row.id)),
                txn_by_row.get(str(ts[p.in_idx].row.id)),
            )
            if o and i_:
                pair_ids[o.id] = i_.id
                db.add(
                    TransactionLink(
                        out_txn_id=o.id,
                        in_txn_id=i_.id,
                        amount_diff=p.amount_diff.quantize(Q2),
                        lag_days=p.lag_days,
                    )
                )

        # CAS-reported holdings (also ensures a holding exists for exited schemes)
        run = ReconciliationRun(family_id=member.family_id, trigger="IMPORT", import_batch_id=b.id)
        db.add(run)
        db.flush()
        touched: set = set()
        cas_rows = []
        for h in hs:
            if h.row.status == "SKIPPED_BY_USER":
                continue
            hold = holding_for(h.folio_hash, h.scheme_id)
            touched.add(hold.id)
            cas_rows.append((h, hold))
        for t in txn_by_row.values():
            touched.add(t.holding_id)
        # new units go to the holding's buckets (split rule or General); redemptions follow the policy
        AllocationService(db, member.family_id, self.user_id).apply_new_transactions(
            list(txn_by_row.values()), pair_ids
        )
        self._recompute_units(touched)
        db.flush()

        items = 0
        for h, hold in cas_rows:
            db.add(CasReportedHolding(batch_id=b.id, holding_id=hold.id, scheme_name_raw=h.scheme_name, category_raw=h.category or None,
                                      units=h.units, invested_value=h.invested, current_value=h.current,
                                      reported_returns=h.returns, as_of_date=b.period_to))  # fmt: skip
            db.refresh(hold)
            diff = hold.units - h.units
            ok = abs(diff) <= UNIT_TOL
            db.add(ReconciliationItem(run_id=run.id, holding_id=hold.id, check="UNITS_TXN_VS_CAS", label=h.scheme_name[:400],
                                      expected=h.units, actual=hold.units, diff=diff,
                                      severity="INFO" if ok else "ERROR", status="OK" if ok else "OPEN"))  # fmt: skip
            items += 1
        for key, c in summary["control_totals"].items():
            if c["reported"] is None:
                continue
            ok = bool(c["ok"])
            db.add(ReconciliationItem(run_id=run.id, check="CONTROL_TOTAL", label=key, expected=Decimal(c["reported"]),
                                      actual=Decimal(c["sum_of_rows"]), diff=Decimal(c["sum_of_rows"]) - Decimal(c["reported"]),
                                      severity="INFO" if ok else "ERROR", status="OK" if ok else "OPEN"))  # fmt: skip
        run.summary = {
            "holdings_checked": len(cas_rows),
            "accepted_mismatch": bool(accept_mismatch and summary["reconciliation_mismatch"]),
        }

        b.status, b.confirmed_at = "CONFIRMED", datetime.now(UTC)
        b.summary = {
            **summary,
            "created_transactions": created,
            "reconciliation_run_id": str(run.id),
        }
        self._audit(
            "import_batch",
            b.id,
            "confirm",
            after={
                "created": created,
                "accepted_mismatch": accept_mismatch and summary["reconciliation_mismatch"],
            },
        )
        db.commit()
        return self.batch_dict(b)

    def _recompute_units(self, holding_ids) -> None:
        if not holding_ids:
            return
        sums = {
            r[0]: (r[1], r[2])
            for r in self.db.execute(
                select(
                    Transaction.holding_id,
                    func.coalesce(func.sum(Transaction.units), 0),
                    func.min(Transaction.txn_date),
                )
                .where(Transaction.holding_id.in_(holding_ids), Transaction.status == "ACTIVE")
                .group_by(Transaction.holding_id)
            )
        }
        for hid in holding_ids:
            units, first = sums.get(hid, (Decimal(0), None))
            units = Decimal(units)
            self.db.execute(update(Holding).where(Holding.id == hid).values(
                units=units, first_txn_date=first, status="EXITED" if units == 0 else "ACTIVE"))  # fmt: skip

    # ------------------------------------------------------------------ rollback
    def rollback(self, batch_id, reason: str) -> dict:
        db = self.db
        b = self.get_batch(batch_id, lock=True)
        if b.status != "CONFIRMED":
            raise ServiceError(
                "IMPORT_STATE",
                f"Only a confirmed batch can be rolled back (status is {b.status})",
                409,
            )
        if not reason.strip():
            raise ServiceError("ROLLBACK_REASON_REQUIRED", "A reason is required", 422)
        holdings = set(
            db.execute(
                select(Transaction.holding_id)
                .where(Transaction.import_batch_id == b.id, Transaction.status == "ACTIVE")
                .distinct()
            ).scalars()
        )
        later = db.execute(
            select(ImportBatch.id, ImportBatch.file_name).join(Transaction, Transaction.import_batch_id == ImportBatch.id)
            .where(ImportBatch.member_id == b.member_id, ImportBatch.status == "CONFIRMED", ImportBatch.confirmed_at > b.confirmed_at,
                   Transaction.holding_id.in_(holdings), Transaction.status == "ACTIVE").distinct()
        ).all()  # fmt: skip
        if later:
            raise ServiceError("ROLLBACK_BLOCKED", "Later imports changed the same holdings; roll those back first.", 409,
                               details=[{"batch_id": str(i), "file_name": n} for i, n in later])  # fmt: skip
        ids = list(
            db.execute(
                select(Transaction.id).where(
                    Transaction.import_batch_id == b.id, Transaction.status == "ACTIVE"
                )
            ).scalars()
        )
        now = datetime.now(UTC)
        # undo this batch's allocation effects first; refuses (409) if goals now depend on those units
        AllocationService(db, b.family_id, self.user_id).reverse_for_transactions(ids)
        if ids:
            db.execute(
                delete(TransactionLink).where(
                    or_(TransactionLink.out_txn_id.in_(ids), TransactionLink.in_txn_id.in_(ids))
                )
            )
            db.execute(
                update(Transaction)
                .where(Transaction.id.in_(ids))
                .values(
                    status="VOIDED",
                    voided_at=now,
                    voided_by_batch_id=b.id,
                    void_reason=reason[:500],
                )
            )
        self._recompute_units(holdings)
        db.execute(
            update(ReconciliationItem)
            .where(
                ReconciliationItem.run_id.in_(
                    select(ReconciliationRun.id).where(ReconciliationRun.import_batch_id == b.id)
                ),
                ReconciliationItem.status == "OPEN",
            )
            .values(status="RESOLVED", note="Batch rolled back")
        )
        b.status, b.rolled_back_at, b.rollback_reason = "ROLLED_BACK", now, reason[:500]
        self._audit(
            "import_batch", b.id, "rollback", after={"voided": len(ids), "reason": reason[:200]}
        )
        db.commit()
        return self.batch_dict(b)

    # ------------------------------------------------------------------ reconciliation report
    def reconciliation(self, batch_id) -> dict:
        b = self.get_batch(batch_id)
        run = (
            self.db.execute(
                select(ReconciliationRun)
                .where(ReconciliationRun.import_batch_id == b.id)
                .order_by(ReconciliationRun.started_at.desc())
            )
            .scalars()
            .first()
        )
        if not run:
            return {
                "batch_id": str(b.id),
                "status": b.status,
                "items": [],
                "holding_preview": (b.summary or {}).get("holding_preview", []),
                "control_totals": (b.summary or {}).get("control_totals", {}),
            }
        items = (
            self.db.execute(
                select(ReconciliationItem)
                .where(ReconciliationItem.run_id == run.id)
                .order_by(ReconciliationItem.check, ReconciliationItem.label)
            )
            .scalars()
            .all()
        )
        return {"batch_id": str(b.id), "status": b.status, "run_id": str(run.id), "summary": run.summary,
                "items": [{"check": i.check, "label": i.label, "expected": _s(i.expected), "actual": _s(i.actual), "diff": _s(i.diff),
                           "severity": i.severity, "status": i.status} for i in items]}  # fmt: skip

    # ------------------------------------------------------------------ audit
    def _audit(self, entity: str, entity_id, action: str, after: dict | None = None) -> None:
        self.db.add(
            AuditLog(
                user_id=self.user_id,
                family_id=self.family_id,
                entity_type=entity,
                entity_id=str(entity_id),
                action=action,
                after=after,
            )
        )
