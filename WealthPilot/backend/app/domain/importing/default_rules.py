"""Default classification rules for the MF Central CAS source (seeded into `classification_rules`).
Ordered; first match wins. (regex, txn_type, is_cash_flow, note). Keep in sync with the seed migration."""

DEFAULT_RULES: list[tuple[str, str, bool, str]] = [
    (r"address updated", "NON_FINANCIAL", False, "KRA/CVL address update"),
    (r"registration of nominee|nominee (updat|chang)|bank (mandate|details) (updat|chang)|\bkyc\b", "NON_FINANCIAL", False, "Administrative event"),
    (r"^lateral shift out", "SWITCH_OUT", False, "Switch out (paired with a switch in)"),
    (r"^lateral shift in", "SWITCH_IN", False, "Switch in (paired with a switch out)"),
    (r"^switch[ -]?out", "SWITCH_OUT", False, "Switch out"),
    (r"^switch[ -]?in", "SWITCH_IN", False, "Switch in"),
    (r"^(systematic withdrawal|swp)", "SWP", True, "Systematic withdrawal"),
    (r"^(systematic transfer out|stp[ -]?out)", "STP_OUT", False, "STP out"),
    (r"^(systematic transfer in|stp[ -]?in)", "STP_IN", False, "STP in"),
    (r"^(systematic investment|sys\. ?investment|sip purchase)", "SIP_PURCHASE", True, "SIP instalment"),
    (r"^redemption", "REDEMPTION", True, "Redemption"),
    (r"^(new |additional )?purchase", "PURCHASE", True, "Lump-sum purchase"),
    (r"(dividend|idcw)[ -]?(re-?invest)", "DIVIDEND_REINVEST", False, "Reinvested dividend (non-cash units)"),
    (r"(dividend|idcw)[ -]?payout", "DIVIDEND_PAYOUT", True, "Dividend paid out"),
    (r"^bonus", "BONUS", False, "Bonus units"),
    (r"stamp duty", "CHARGE", False, "Stamp duty"),
]  # fmt: skip
