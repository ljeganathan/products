"""Load the AMFI scheme master into amcs / mutual_fund_schemes (idempotent upsert)."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.domain.importing.matching import SchemeMatcher, SchemeRecord
from app.integrations.amfi import AmfiScheme, download_navall, parse_navall
from app.models.ledger import Amc, MutualFundScheme

_CHUNK = 2000
_cache: dict = {"key": None, "matcher": None}


def refresh_master(db: Session, text: str | None = None) -> dict:
    if text is None:
        text = download_navall(get_settings().amfi_navall_url)
    schemes = parse_navall(text)
    if not schemes:
        raise ValueError("AMFI file contained no schemes; nothing was changed")

    amc_names = sorted({s.amc for s in schemes if s.amc})
    for i in range(0, len(amc_names), _CHUNK):
        db.execute(
            insert(Amc)
            .values([{"name": n} for n in amc_names[i : i + _CHUNK]])
            .on_conflict_do_nothing()
        )
    amc_ids = {name: id_ for id_, name in db.execute(select(Amc.id, Amc.name))}

    before = db.scalar(select(func.count()).select_from(MutualFundScheme)) or 0
    rows = [_row(s, amc_ids) for s in schemes if s.amc in amc_ids]
    for i in range(0, len(rows), _CHUNK):
        stmt = insert(MutualFundScheme).values(rows[i : i + _CHUNK])
        stmt = stmt.on_conflict_do_update(
            index_elements=["amfi_code"],
            set_={c: stmt.excluded[c] for c in (
                "amc_id", "name", "display_name", "plan", "option", "isin_growth", "isin_reinvest",
                "amfi_category", "asset_class", "is_active", "latest_nav", "latest_nav_date")},
        )  # fmt: skip
        db.execute(stmt)
    db.commit()
    after = db.scalar(select(func.count()).select_from(MutualFundScheme)) or 0
    _cache["key"] = None
    return {"schemes_in_file": len(schemes), "amcs": len(amc_names), "inserted": after - before,
            "updated": len(rows) - (after - before), "total_schemes": after}  # fmt: skip


def _row(s: AmfiScheme, amc_ids: dict) -> dict:
    return {
        "amc_id": amc_ids[s.amc], "amfi_code": s.amfi_code, "name": s.base_name,
        "display_name": s.display_name, "plan": s.plan, "option": s.option,
        "isin_growth": s.isin_growth, "isin_reinvest": s.isin_reinvest,
        "amfi_category": s.category, "asset_class": s.asset_class, "is_active": True,
        "latest_nav": _nav(s.nav), "latest_nav_date": _date(s.nav_date),
    }  # fmt: skip


def get_matcher(db: Session) -> SchemeMatcher:
    count = db.scalar(select(func.count()).select_from(MutualFundScheme)) or 0
    if _cache["key"] != count:
        recs = [
            SchemeRecord(str(i), dn, name, plan, opt)
            for i, dn, name, plan, opt in db.execute(
                select(MutualFundScheme.id, MutualFundScheme.display_name, MutualFundScheme.name,
                       MutualFundScheme.plan, MutualFundScheme.option)
            )
        ]  # fmt: skip
        _cache.update(key=count, matcher=SchemeMatcher(recs))
    return _cache["matcher"]


def _nav(v: str | None):
    from decimal import Decimal, InvalidOperation

    try:
        return Decimal(v) if v else None
    except InvalidOperation:
        return None  # AMFI uses 'N.A.' for some schemes


def _date(v: str | None):
    from app.domain.importing.normalise import ParseError, parse_date

    try:
        return parse_date(v) if v else None
    except ParseError:
        return None
