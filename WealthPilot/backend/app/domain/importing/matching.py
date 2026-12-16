"""CAS scheme name -> AMFI scheme. Never merges across Direct/Regular or Growth/IDCW; any tie or
unknown option is returned for user resolution, not guessed."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.domain.importing.normalise import name_key

AUTO_THRESHOLD = 0.93
_PLAN_TOKENS = {"direct", "regular"}
_OPTION_TOKENS = {"growth", "idcw", "dividend", "payout", "reinvestment", "reinvest", "bonus"}
_NOISE = {
    "plan",
    "option",
    "scheme",
    "the",
    "fund",
    "funds",
    "mutual",
    "of",
    "and",
    "a",
    "an",
    "reg",
}


@dataclass(frozen=True)
class SchemeRecord:
    id: str
    display_name: str  # "<name> - <plan> - <option>"
    base_name: str
    plan: str  # DIRECT | REGULAR
    option: str  # GROWTH | IDCW | OTHER
    amc: str = ""


@dataclass(frozen=True)
class Candidate:
    scheme_id: str
    display_name: str
    score: float
    plan: str
    option: str


@dataclass(frozen=True)
class MatchResult:
    status: str  # AUTO | AMBIGUOUS | NONE
    scheme_id: str | None
    candidates: list[Candidate]
    reason: str = ""
    cas_plan: str = ""
    cas_option: str | None = None


def derive_plan(tokens: set[str]) -> str | None:
    """Explicit only. A name that says neither 'Direct' nor 'Regular' is NOT assumed to be either."""
    if "direct" in tokens:
        return "DIRECT"
    if "regular" in tokens or "reg" in tokens:
        return "REGULAR"
    return None


def derive_option(tokens: set[str]) -> str | None:
    if tokens & {"idcw", "dividend", "payout", "reinvestment", "reinvest"}:
        return "IDCW"
    if "growth" in tokens:
        return "GROWTH"
    return None


def _compact_base(name: str) -> str:
    toks = [t for t in name_key(name).split() if t not in _PLAN_TOKENS | _OPTION_TOKENS | _NOISE]
    return "".join(toks)


def _first_token(name: str) -> str:
    toks = name_key(name).split()
    return toks[0] if toks else ""


class SchemeMatcher:
    def __init__(self, schemes: list[SchemeRecord]):
        self._by_first: dict[str, list[tuple[SchemeRecord, str]]] = {}
        for s in schemes:
            self._by_first.setdefault(_first_token(s.base_name), []).append(
                (s, _compact_base(s.base_name))
            )

    def match(self, cas_name: str) -> MatchResult:
        tokens = set(name_key(cas_name).split())
        plan = derive_plan(tokens)
        option = derive_option(tokens)
        compact = _compact_base(cas_name)
        pool = self._by_first.get(_first_token(cas_name), [])
        scored: list[Candidate] = []
        for rec, rec_compact in pool:
            if plan is not None and rec.plan not in (plan, "UNKNOWN"):
                continue  # never cross Direct/Regular
            if option is not None and rec.option not in (option, "UNKNOWN"):
                continue  # never cross Growth/IDCW
            ratio = SequenceMatcher(None, compact, rec_compact, autojunk=False).ratio()
            if ratio >= 0.80:
                scored.append(
                    Candidate(rec.id, rec.display_name, round(ratio, 4), rec.plan, rec.option)
                )
        scored.sort(key=lambda c: (-c.score, c.display_name))
        top = scored[:6]
        p_txt = plan or ""
        if not scored:
            return MatchResult(
                "NONE",
                None,
                [],
                "No AMFI scheme with a similar name and the same plan/option",
                p_txt,
                option,
            )
        if plan is None or option is None:
            missing = " and ".join(
                x for x, v in (("Direct/Regular", plan), ("Growth/IDCW", option)) if v is None
            )
            return MatchResult(
                "AMBIGUOUS",
                None,
                top,
                f"CAS name does not say {missing}; please confirm",
                p_txt,
                option,
            )
        exact = [c for c in scored if c.plan == plan and c.option == option]
        if not exact:
            return MatchResult(
                "AMBIGUOUS",
                None,
                top,
                "AMFI lists this scheme without plan/option details; please confirm",
                p_txt,
                option,
            )
        best = exact[0]
        if best.score < AUTO_THRESHOLD:
            return MatchResult(
                "AMBIGUOUS",
                None,
                top,
                "Name similarity below the auto-match threshold",
                p_txt,
                option,
            )
        tied = [c for c in scored if c.score >= best.score - 0.03]
        if len(tied) > 1:
            return MatchResult(
                "AMBIGUOUS",
                None,
                tied,
                "More than one AMFI scheme matches this name (different codes/ISINs or unlabeled plan/option); please choose",
                p_txt,
                option,
            )
        return MatchResult("AUTO", best.scheme_id, [best], "", p_txt, option)


def display_name(base: str, plan: str, option: str) -> str:
    return re.sub(r"\s+", " ", f"{base} - {plan} - {option}").strip()
