"""Realised gains per sale, from the FIFO lots, with holding-period terms and an informational tax
estimate from the family's own tax rules. Read-only except for the rules."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ServiceError
from app.domain.finance.lots import build_lots, financial_year, quant
from app.domain.tax import Rule, estimate, pick_rule, term
from app.models.foundation import FamilyMember
from app.models.ledger import MutualFundScheme
from app.models.projections import TaxRule
from app.services.analytics import Ledger, scope_holdings

ZERO = Decimal(0)
CLASSES = ("EQUITY", "DEBT", "HYBRID", "GOLD", "OTHER")
NOTE = (
    "Informational, not tax advice. Gains are FIFO and before tax. A switch counts as a sale and a fresh purchase. "
    "Terms and tax come only from the rules you entered under Tax rules; losses are not carried forward or set off "
    "between buckets, and surcharge, cess and indexation are not applied. Check with a tax professional."
)


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(quant(v))


def rule_dict(r: TaxRule) -> dict:
    return {
        "id": str(r.id),
        "asset_class": r.asset_class,
        "effective_from": r.effective_from.isoformat(),
        "long_term_months": r.long_term_months,
        "stcg_rate": None if r.stcg_rate is None else str(r.stcg_rate),
        "ltcg_rate": None if r.ltcg_rate is None else str(r.ltcg_rate),
        "ltcg_exempt_per_fy": _s(r.ltcg_exempt_per_fy),
        "note": r.note,
    }


class CapitalGainsService:
    def __init__(self, db: Session, family_id, user_id=None, members: frozenset | None = None):
        self.db, self.family_id, self.user_id, self.members = db, family_id, user_id, members

    # ---- rules -------------------------------------------------------------------------------
    def _rules(self) -> list[TaxRule]:
        return list(
            self.db.execute(
                select(TaxRule)
                .where(TaxRule.family_id == self.family_id)
                .order_by(TaxRule.asset_class, TaxRule.effective_from)
            ).scalars()
        )

    def list_rules(self) -> list[dict]:
        return [rule_dict(r) for r in self._rules()]

    def save_rule(self, data: dict) -> dict:
        cls = data.get("asset_class")
        if cls not in CLASSES:
            raise ServiceError("BAD_RULE", "Pick an asset class", 422)
        try:
            eff = date.fromisoformat(str(data.get("effective_from")))
            months = int(data["long_term_months"])
        except (ValueError, KeyError, TypeError):
            raise ServiceError(
                "BAD_RULE", "Give the effective date and the long-term months", 422
            ) from None
        if not 0 <= months <= 120:
            raise ServiceError("BAD_RULE", "Long-term months must be between 0 and 120", 422)

        def dec(key, hi=None):
            v = data.get(key)
            if v in (None, ""):
                return None
            try:
                d = Decimal(str(v))
            except Exception:
                raise ServiceError("BAD_RULE", f"{key} is not a number", 422) from None
            if d < 0 or (hi is not None and d > hi):
                raise ServiceError(
                    "BAD_RULE", f"{key} is out of range (rates are fractions, 0.125 = 12.5%)", 422
                )
            return d

        vals = dict(
            long_term_months=months,
            stcg_rate=dec("stcg_rate", Decimal(1)),
            ltcg_rate=dec("ltcg_rate", Decimal(1)),
            ltcg_exempt_per_fy=dec("ltcg_exempt_per_fy"),
            note=(data.get("note") or None),
        )
        row = self.db.execute(
            select(TaxRule).where(
                TaxRule.family_id == self.family_id,
                TaxRule.asset_class == cls,
                TaxRule.effective_from == eff,
            )
        ).scalar_one_or_none()
        from app.models.foundation import AuditLog  # local: keeps the import list short

        before = rule_dict(row) if row else None
        if row is None:
            row = TaxRule(family_id=self.family_id, asset_class=cls, effective_from=eff, **vals)
            self.db.add(row)
        else:
            for k, v in vals.items():
                setattr(row, k, v)
        self.db.flush()
        self.db.add(
            AuditLog(
                family_id=self.family_id, user_id=self.user_id, entity_type="tax_rule", entity_id=str(row.id),
                action="update" if before else "create", before=before, after=rule_dict(row),
            )
        )  # fmt: skip
        self.db.commit()
        return rule_dict(row)

    def delete_rule(self, rule_id) -> None:
        from app.models.foundation import AuditLog

        row = self.db.get(TaxRule, rule_id)
        if row is None or row.family_id != self.family_id:
            raise ServiceError("NOT_FOUND", "No such rule", 404)
        self.db.add(
            AuditLog(
                family_id=self.family_id, user_id=self.user_id, entity_type="tax_rule", entity_id=str(row.id),
                action="delete", before=rule_dict(row),
            )
        )  # fmt: skip
        self.db.delete(row)
        self.db.commit()

    # ---- report ------------------------------------------------------------------------------
    def report(self, fy: str | None = None) -> dict:
        rules = [
            Rule(
                r.asset_class,
                r.effective_from,
                r.long_term_months,
                r.stcg_rate,
                r.ltcg_rate,
                r.ltcg_exempt_per_fy,
            )
            for r in self._rules()
        ]
        try:
            holdings = scope_holdings(self.db, self.family_id, "family", None, self.members)
        except ServiceError:
            holdings = []
        if not holdings:
            return self._empty(rules)
        led = Ledger(self.db, holdings)
        schemes = {
            s.id: s
            for s in self.db.execute(
                select(MutualFundScheme).where(
                    MutualFundScheme.id.in_({h.scheme_id for h in holdings})
                )
            ).scalars()
        }
        member = {
            m.id: m.display_name
            for m in self.db.execute(
                select(FamilyMember).where(FamilyMember.family_id == self.family_id)
            ).scalars()
        }
        by_h = defaultdict(list)
        for t in led.txns:
            by_h[t.holding_id].append((t.txn_date, t.txn_type, t.units, t.gross_amount))

        rows, warnings = [], []
        for h in holdings:
            book = build_lots(by_h.get(h.id, []))
            sch = schemes[h.scheme_id]
            warnings += [f"{sch.display_name}: {e}" for e in book.errors]
            for r in book.realised:
                f = financial_year(r.date)
                rule = pick_rule(rules, sch.asset_class, r.date)
                left_p = quant(r.proceeds)
                n = len(r.pieces)
                for k, (opened, units, cost) in enumerate(r.pieces):
                    proceeds = left_p if k == n - 1 else quant(r.proceeds * units / r.units)
                    left_p -= proceeds
                    c = quant(cost)
                    rows.append(
                        {
                            "fy": f, "sold": r.date, "bought": opened, "scheme": sch.display_name,
                            "member": member.get(h.member_id, "?"), "asset_class": sch.asset_class,
                            "units": units, "proceeds": proceeds, "cost": c, "gain": proceeds - c,
                            "days": (r.date - opened).days, "term": term(opened, r.date, rule),
                            "rule": rule,
                        }
                    )  # fmt: skip
        fys = sorted({r["fy"] for r in rows}, reverse=True)
        if fy:
            rows = [r for r in rows if r["fy"] == fy]
        buckets: dict = defaultdict(
            lambda: {"proceeds": ZERO, "cost": ZERO, "gain": ZERO, "rule": None}
        )
        for r in rows:
            b = buckets[
                (
                    r["fy"],
                    r["asset_class"],
                    r["term"],
                    r["rule"].effective_from if r["rule"] else None,
                )
            ]
            b["proceeds"] += r["proceeds"]
            b["cost"] += r["cost"]
            b["gain"] += r["gain"]
            b["rule"] = r["rule"]
        summary, tax_total, any_tax = [], ZERO, False
        for (f, cls, t, _eff), b in sorted(
            buckets.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2]), reverse=False
        ):
            taxable, tax = estimate(b["gain"], t, b["rule"])
            if tax is not None:
                tax_total += quant(tax)
                any_tax = True
            summary.append(
                {
                    "fy": f, "asset_class": cls, "term": t, "proceeds": _s(b["proceeds"]), "cost": _s(b["cost"]),
                    "gain": _s(b["gain"]), "taxable_gain": _s(taxable), "tax_estimate": _s(tax),
                }
            )  # fmt: skip
        tot = {k: sum((r[k] for r in rows), ZERO) for k in ("proceeds", "cost", "gain")}
        used = {r["asset_class"] for r in rows}
        have = {x.asset_class for x in rules}
        return {
            "fy": fy,
            "fy_options": fys,
            "totals": {
                "proceeds": _s(tot["proceeds"]), "cost": _s(tot["cost"]), "gain": _s(tot["gain"]),
                "tax_estimate": _s(tax_total) if any_tax else None,
            },
            "summary": summary,
            "rows": [
                {
                    "fy": r["fy"], "sold": r["sold"].isoformat(), "bought": r["bought"].isoformat(), "days": r["days"],
                    "scheme": r["scheme"], "member": r["member"], "asset_class": r["asset_class"],
                    "units": str(r["units"].quantize(Decimal("0.001"))), "proceeds": _s(r["proceeds"]),
                    "cost": _s(r["cost"]), "gain": _s(r["gain"]), "term": r["term"],
                }
                for r in sorted(rows, key=lambda r: (r["sold"], r["scheme"]), reverse=True)
            ],
            "missing_rules": sorted(used - have),
            "warnings": warnings,
            "note": NOTE,
        }  # fmt: skip

    def _empty(self, rules) -> dict:
        return {
            "fy": None, "fy_options": [], "totals": {"proceeds": "0.00", "cost": "0.00", "gain": "0.00", "tax_estimate": None},
            "summary": [], "rows": [], "missing_rules": [], "warnings": [], "note": NOTE,
        }  # fmt: skip
