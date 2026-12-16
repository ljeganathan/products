"""AMFI scheme master (NAVAll.txt). Phase 3 uses it ONLY for scheme/ISIN/AMC/category mapping;
NAV values are ingested in Phase 4. Columns are located by header label (the file format has
changed before: newer files carry separate Plan/Option columns)."""

import re
from dataclasses import dataclass

import httpx

from app.domain.importing.matching import derive_option, derive_plan, display_name
from app.domain.importing.normalise import clean, name_key


@dataclass(frozen=True)
class AmfiScheme:
    amfi_code: str
    isin_growth: str | None
    isin_reinvest: str | None
    base_name: str
    plan: str  # DIRECT | REGULAR
    option: str  # GROWTH | IDCW | OTHER
    amc: str
    category: str | None
    asset_class: str
    nav: str | None = None
    nav_date: str | None = None

    @property
    def display_name(self) -> str:
        return display_name(self.base_name, self.plan, self.option)


_HEADER_ALIASES = {
    "scheme code": "code",
    "isin div payout/ isin growth": "isin1",
    "isin div payout/isin growth": "isin1",
    "isin div reinvestment": "isin2",
    "scheme name": "name",
    "plan": "plan",
    "option": "option",
    "net asset value": "nav",
    "date": "date",
}
_CATEGORY_PREFIXES = ("open ended", "close ended", "closed ended", "interval fund")


def asset_class_for(category: str | None, name: str) -> str:
    """Our taxonomy from the AMFI category (+ name for gold/commodity funds)."""
    c = (category or "").casefold()
    n = name.casefold()
    if "gold" in n or "silver" in n:
        return "GOLD"
    if "hybrid" in c or "arbitrage" in c or "balanced" in n or "asset allocation" in n:
        return "HYBRID"
    if "equity" in c or "elss" in c:
        return "EQUITY"
    if "debt" in c or "liquid" in c or "money market" in c or "gilt" in c:
        return "DEBT"
    return "OTHER"


def _isin(value: str) -> str | None:
    v = clean(value)
    return v if re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", v) else None


def parse_navall(text: str) -> list[AmfiScheme]:
    lines = text.splitlines()
    col: dict[str, int] | None = None
    amc = ""
    category: str | None = None
    out: list[AmfiScheme] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if ";" not in line:
            if line.casefold().startswith(_CATEGORY_PREFIXES):
                category = line
            else:
                amc = line
            continue
        parts = [clean(p) for p in line.split(";")]
        if col is None or parts[0].casefold() == "scheme code":
            if parts[0].casefold() == "scheme code":
                col = {}
                for i, p in enumerate(parts):
                    key = _HEADER_ALIASES.get(p.casefold())
                    if key:
                        col[key] = i
            continue
        if not parts[0].isdigit() or "name" not in col:
            continue

        def get(key: str, parts=parts, col=col) -> str:
            i = col.get(key)
            return parts[i] if i is not None and i < len(parts) else ""

        name = get("name")
        tokens = set(name_key(" ".join([name, get("plan"), get("option")])).split())
        plan = derive_plan(tokens) or "UNKNOWN"  # blank in ~40% of AMFI rows: never guessed
        option = derive_option(tokens) or "UNKNOWN"
        out.append(
            AmfiScheme(
                amfi_code=parts[0],
                isin_growth=_isin(get("isin1")),
                isin_reinvest=_isin(get("isin2")),
                base_name=name,
                plan=plan,
                option=option,
                amc=amc,
                category=category,
                asset_class=asset_class_for(category, name),
                nav=get("nav") or None,
                nav_date=get("date") or None,
            )
        )
    return out


def download_navall(url: str, timeout: float = 90.0) -> str:
    resp = httpx.get(
        url, timeout=timeout, follow_redirects=True, headers={"User-Agent": "wealthpilot-local/0.1"}
    )
    resp.raise_for_status()
    return resp.text


# ---------------------------------------------------------------- historical NAV (official portal)
HISTORY_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
MAX_SPAN_DAYS = 89  # AMFI rejects/redirects ranges longer than ~90 days


@dataclass(frozen=True)
class NavPoint:
    amfi_code: str
    nav: str
    nav_date: str  # dd-Mmm-yyyy as published


def iter_nav_points(lines):
    """Yield NavPoint from AMFI history lines (`code;name;plan;option;isin;isin;nav;date`).
    Section/AMC heading lines and blanks are skipped; `N.A.`/blank NAVs are skipped, never zeroed."""
    for raw in lines:
        parts = raw.strip().split(";")
        if len(parts) < 8 or not parts[0].strip().isdigit():
            continue
        nav, day = parts[6].strip(), parts[7].strip()
        if not nav or not day or not re.fullmatch(r"\d+(\.\d+)?", nav):
            continue
        yield NavPoint(parts[0].strip(), nav, day)


def stream_history(portal_id: int, start, end, timeout: float = 180.0):
    """Stream one <=90-day window for one AMC (`mf` id) from AMFI; yields text lines.
    A redirect means AMFI rejected the request: raised, never treated as 'no data'."""
    params = {
        "mf": portal_id,
        "frmdt": start.strftime("%d-%b-%Y"),
        "todt": end.strftime("%d-%b-%Y"),
    }
    with httpx.stream(
        "GET", HISTORY_URL, params=params, timeout=timeout, follow_redirects=False
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"AMFI history returned HTTP {r.status_code} for mf={portal_id}")
        yield from r.iter_lines()
