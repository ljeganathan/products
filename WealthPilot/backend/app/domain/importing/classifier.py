"""Description -> canonical transaction type via ordered, data-driven rules. Unknown => UNKNOWN."""

import re
from dataclasses import dataclass

UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Rule:
    regex: re.Pattern
    txn_type: str
    is_cash_flow: bool


def compile_rules(rows: list[tuple[str, str, bool]]) -> list[Rule]:
    """rows: (regex, txn_type, is_cash_flow) already ordered by priority."""
    return [Rule(re.compile(r, re.IGNORECASE), t, cf) for r, t, cf in rows]


def classify(description: str, rules: list[Rule]) -> tuple[str, bool]:
    for rule in rules:
        if rule.regex.search(description):
            return rule.txn_type, rule.is_cash_flow
    return UNKNOWN, False


def description_key(description: str) -> str:
    """Pattern key used to group identical description shapes (digits/ARN/folios collapsed),
    so one user decision maps every row of that shape."""
    s = re.sub(r"ARN-?\s*[A-Za-z0-9/]+", "ARN-#", description, flags=re.IGNORECASE)
    s = re.sub(r"F\.?\s*No\s*:\s*[A-Za-z0-9/]+", "F.No:#", s, flags=re.IGNORECASE)
    s = re.sub(
        r"\(\s*(To|From)\s+.*?\s+F\.No:#\s*\)", r"(\1 <scheme> F.No:#)", s, flags=re.IGNORECASE
    )
    s = re.sub(r"\d+", "#", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


_ARN_RE = re.compile(r"\bARN-?\s*(\d+)", re.IGNORECASE)
_INSTALMENT_RE = re.compile(r"Instalment\s+No\s*-\s*(\d+)(?:\s*/\s*(\d+))?", re.IGNORECASE)
_SWITCH_RE = re.compile(
    r"\(\s*(To|From)\s+(.*?)\s+F\.?\s*No\s*:\s*([A-Za-z0-9/]+)\s*\)", re.IGNORECASE
)


def extract_arn(description: str) -> str | None:
    m = _ARN_RE.search(description)
    return f"ARN-{m.group(1)}" if m else None


def extract_instalment(description: str) -> tuple[int, int | None] | None:
    m = _INSTALMENT_RE.search(description)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)) if m.group(2) else None


@dataclass(frozen=True)
class SwitchRef:
    direction: str  # TO | FROM
    scheme_name: str
    folio: str


def extract_switch_ref(description: str) -> SwitchRef | None:
    m = _SWITCH_RE.search(description)
    if not m:
        return None
    return SwitchRef(m.group(1).upper(), m.group(2).strip(), m.group(3))
