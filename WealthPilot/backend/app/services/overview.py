"""One combined picture of the family's investments: mutual funds plus fixed deposits."""

from collections import defaultdict
from decimal import Decimal

from sqlalchemy.orm import Session

from app.domain.projection import money
from app.services import analytics, valuation
from app.services.fd_service import FDService

ZERO = Decimal(0)
SOON_DAYS = 90


def _pct(num: Decimal, den: Decimal) -> str | None:
    return str((num / den * 100).quantize(Decimal("0.01"))) if den else None


def overview(db: Session, family_id, members: frozenset | None = None) -> dict:
    mf = valuation.summary(db, family_id, members)
    fds = FDService(db, family_id, members=members).list_deposits()
    live = [i for i in fds["items"] if i["status"] == "ACTIVE"]
    mf_value, mf_invested, mf_gain = (
        Decimal(mf["market_value"]),
        Decimal(mf["invested"]),
        Decimal(mf["gain"]),
    )
    fd_value, fd_principal = (
        Decimal(fds["totals"]["value_today"]),
        Decimal(fds["totals"]["principal"]),
    )
    fd_interest = fd_value - fd_principal
    total = mf_value + fd_value
    # gain only counts money whose cost is known: funds with a statement cost, and every FD (its cost is what you deposited)
    invested = mf_invested + fd_principal
    gain = mf_gain + fd_interest

    classes = [{"name": c["name"], "value": Decimal(c["value"])} for c in mf["by_asset_class"]]
    if fd_value:
        classes.append({"name": "FIXED_DEPOSIT", "value": fd_value})
    allocation = [
        {"name": c["name"], "value": str(money(c["value"])), "share_pct": _pct(c["value"], total)}
        for c in sorted(classes, key=lambda c: -c["value"])
    ]

    by_member: dict = defaultdict(lambda: {"mf": ZERO, "fd": ZERO})
    for m in mf["by_member"]:
        by_member[m["name"]]["mf"] += Decimal(m["value"])
    for i in live:
        by_member[i["member"]]["fd"] += Decimal(i["value_today"])
    members_out = sorted(
        ({"name": k, "mutual_funds": str(money(v["mf"])), "fixed_deposits": str(money(v["fd"])), "total": str(money(v["mf"] + v["fd"])),
          "share_pct": _pct(v["mf"] + v["fd"], total)} for k, v in by_member.items()),
        key=lambda x: -Decimal(x["total"]),
    )  # fmt: skip

    # time-aware yearly figures: XIRR for the funds, principal-weighted effective rate for the deposits
    mf_xirr = (
        analytics.returns_summary(db, family_id, "family", None, members=members)["xirr_pct"]
        if mf["holdings_open"]
        else None
    )
    live_principal = sum((Decimal(i["principal"]) for i in live), ZERO)
    fd_rate = (
        str(
            (
                sum((Decimal(i["principal"]) * Decimal(i["effective_rate"]) for i in live), ZERO)
                / live_principal
                * 100
            ).quantize(Decimal("0.01"))
        )
        if live_principal
        else None
    )
    upcoming = sorted(live, key=lambda i: i["maturity_date"])[:5]
    return {
        "as_of": mf["as_of"],
        "total": {
            "value": str(money(total)),
            "invested": str(money(invested)),
            "gain": str(money(gain)),
            "gain_pct": _pct(gain, invested),
            "mutual_funds_pct": _pct(mf_value, total),
            "fixed_deposits_pct": _pct(fd_value, total),
        },
        "mutual_funds": {
            "value": mf["market_value"],
            "invested": mf["invested"],
            "gain": mf["gain"],
            "gain_pct": mf["gain_pct"],
            "holdings": mf["holdings_open"],
            "xirr_pct": mf_xirr,
        },
        "fixed_deposits": {
            "count": fds["totals"]["count"],
            "principal": fds["totals"]["principal"],
            "value": fds["totals"]["value_today"],
            "interest_so_far": str(money(fd_interest)),
            "avg_effective_rate_pct": fd_rate,
            "matured_not_closed": fds["totals"]["matured_not_closed"],
            "maturing_90_days": fds["totals"]["maturing_90_days"],
            "next_maturities": [
                {
                    "id": i["id"],
                    "name": i["label"] or i["bank"],
                    "bank": i["bank"],
                    "member": i["member"],
                    "goal": i["goal_name"],
                    "maturity_date": i["maturity_date"],
                    "days_to_maturity": i["days_to_maturity"],
                    "state": i["state"],
                    "value_today": i["value_today"],
                    "maturity_value": i["maturity_value"],
                    "rate": i["interest_rate"],
                }
                for i in upcoming
            ],
        },  # fmt: skip
        "allocation": allocation,
        "by_member": members_out,
    }
