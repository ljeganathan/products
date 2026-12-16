from datetime import date
from decimal import Decimal

import pytest

from app.domain.importing.classifier import (
    UNKNOWN,
    classify,
    compile_rules,
    description_key,
    extract_arn,
    extract_instalment,
    extract_switch_ref,
)
from app.domain.importing.default_rules import DEFAULT_RULES
from app.domain.importing.fingerprint import assign_occurrences, fingerprint
from app.domain.importing.matching import SchemeMatcher, SchemeRecord
from app.domain.importing.normalise import (
    ParseError,
    mask_folio_numbers,
    name_key,
    parse_date,
    parse_decimal,
)
from app.domain.importing.switch_pairing import Leg, pair_switches

RULES = compile_rules([(r, t, c) for r, t, c, _ in DEFAULT_RULES])


# ------------------------------------------------------------------ normalise
@pytest.mark.parametrize(
    "text,expected",
    [("16-MAR-2026", date(2026, 3, 16)), ("01-Jan-2023", date(2023, 1, 1)),
     ("14-Dec-2026 ", date(2026, 12, 14)), (" 5-feb-2024", date(2024, 2, 5))],
)  # fmt: skip
def test_parse_date_ok(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("bad", ["2026-03-16", "31-FEB-2026", "16/03/2026", "16-XYZ-2026", ""])
def test_parse_date_rejects(bad):
    with pytest.raises(ParseError) as e:
        parse_date(bad)
    assert e.value.code == "E_DATE_FORMAT"


def test_parse_decimal_strict_and_exact():
    assert parse_decimal("2700") == Decimal("2700")
    assert parse_decimal("-454.53") == Decimal("-454.53")
    assert parse_decimal("0.1") + parse_decimal("0.2") == Decimal("0.3")  # exact, not float
    for bad in ["1,000.00", "12abc", "1e5", "₹100", " "]:
        with pytest.raises(ParseError):
            parse_decimal(bad)


def test_name_key_removes_former_names_and_punctuation():
    assert name_key(
        "ICICI Prudential Large & Mid Cap Fund - Growth (formerly ICICI Pru Blended)"
    ) == ("icici prudential large and mid cap fund growth")
    assert name_key("Value Fund (erstwhile Value Discovery Fund)") == "value fund"
    assert name_key("  HDFC Gold ETF  Fund of Fund - Direct Plan - Growth Option ") == (
        "hdfc gold etf fund of fund direct plan growth option"
    )


def test_mask_folio_in_description():
    d = "Lateral Shift In (From JM Flexi Cap Fund F.No:12345678901)"
    assert mask_folio_numbers(d).endswith("F.No:XXXXXXXX901)")
    assert "1234" not in mask_folio_numbers(d)


# ------------------------------------------------------------------ classifier
@pytest.mark.parametrize(
    "desc,typ,cash",
    [
        ("Systematic Investment (1)", "SIP_PURCHASE", True),
        ("Sys. Investment (1/1)", "SIP_PURCHASE", True),
        ("SIP Purchase-BSE - Instalment No - 3/361 - ARN-111376/E173030", "SIP_PURCHASE", True),
        ("Systematic Investment Existing Folio with SIP (1)", "SIP_PURCHASE", True),
        ("Purchase", "PURCHASE", True),
        ("Purchase-BSE - - ARN-111376", "PURCHASE", True),
        ("Additional Purchase", "PURCHASE", True),
        ("Purchase Online", "PURCHASE", True),
        ("New Purchase", "PURCHASE", True),
        ("Redemption", "REDEMPTION", True),
        ("Redemption Directly credited to your Bank account (DCB)", "REDEMPTION", True),
        ("Lateral Shift Out (To X F.No:123)", "SWITCH_OUT", False),
        ("Lateral Shift In Inter Bank Transfer(From X F.No:123)", "SWITCH_IN", False),
        ("***Address Updated from CVL Data***", "NON_FINANCIAL", False),
        ("Address Updated from KRA Data", "NON_FINANCIAL", False),
        ("Registration of Nominee", "NON_FINANCIAL", False),
        ("Dividend Reinvestment", "DIVIDEND_REINVEST", False),
        ("IDCW Payout", "DIVIDEND_PAYOUT", True),
        ("Systematic Withdrawal Plan", "SWP", True),
    ],
)
def test_classify_known(desc, typ, cash):
    assert classify(desc, RULES) == (typ, cash)


def test_classify_unknown_is_never_guessed():
    assert classify("Mystery corporate action", RULES)[0] == UNKNOWN


def test_description_extractors():
    d = "SIP Purchase-BSE - Instalment No - 12/361 - ARN-111376/E173030"
    assert extract_arn(d) == "ARN-111376"
    assert extract_instalment(d) == (12, 361)
    ref = extract_switch_ref(
        "Lateral Shift Out (To Invesco India Small Cap Fund - Regular Plan Growth F.No:12345678901)"
    )
    assert ref and ref.direction == "TO" and ref.folio == "12345678901"
    assert ref.scheme_name.startswith("Invesco India Small Cap")


def test_description_key_groups_shapes():
    a = description_key("SIP Purchase-BSE - Instalment No - 3/361 - ARN-111376/E173030")
    b = description_key("SIP Purchase-BSE - Instalment No - 44/361 - ARN-222222/E999")
    assert a == b


# ------------------------------------------------------------------ fingerprint
def _fp(occ=1, amount="100.00"):
    return fingerprint("m1", b"\x01" * 32, "s1", date(2026, 1, 1), "PURCHASE",
                       Decimal("1.5"), Decimal("66.6667"), Decimal(amount), occ)  # fmt: skip


def test_fingerprint_stable_and_sensitive():
    assert _fp() == _fp()
    assert _fp() != _fp(occ=2)
    assert _fp() != _fp(amount="100.01")


def test_fingerprint_ignores_decimal_formatting():
    a = fingerprint(
        "m",
        b"\x00" * 32,
        "s",
        date(2026, 1, 1),
        "PURCHASE",
        Decimal("1.5"),
        None,
        Decimal("100"),
        1,
    )
    b = fingerprint(
        "m",
        b"\x00" * 32,
        "s",
        date(2026, 1, 1),
        "PURCHASE",
        Decimal("1.500000"),
        None,
        Decimal("100.00"),
        1,
    )
    assert a == b


def test_identical_rows_in_one_file_are_kept_via_occurrence():
    assert assign_occurrences([("a",), ("b",), ("a",), ("a",)]) == [1, 1, 2, 3]


# ------------------------------------------------------------------ switch pairing
def _leg(idx, out, scheme, folio, d, amt, cp, cpfolio):
    return Leg(idx, out, scheme, folio, d, Decimal(amt), cp, cpfolio)


def test_pairs_real_world_shape_two_switches_same_day_one_to_one():
    legs = [
        _leg(
            1,
            True,
            "invesco multi cap",
            "F1",
            date(2026, 3, 24),
            "39687.20",
            "invesco small cap",
            "F1",
        ),
        _leg(2, True, "jm flexi cap", "F2", date(2026, 3, 24), "199841.91", "jm mid cap", "F2"),
        _leg(
            3,
            False,
            "invesco small cap",
            "F1",
            date(2026, 3, 27),
            "39685.22",
            "invesco multi cap",
            "F1",
        ),
        _leg(4, False, "jm mid cap", "F2", date(2026, 3, 27), "199831.92", "jm flexi cap", "F2"),
    ]
    pairs, unpaired = pair_switches(legs)
    assert {(p.out_idx, p.in_idx) for p in pairs} == {(1, 3), (2, 4)}
    assert unpaired == []
    assert all(p.lag_days == 3 for p in pairs)


def test_unpaired_when_amounts_or_lag_too_far():
    far = [
        _leg(1, True, "a", "F", date(2026, 1, 1), "1000", "b", "F"),
        _leg(2, False, "b", "F", date(2026, 1, 20), "1000", "a", "F"),
    ]
    assert pair_switches(far)[1] == [1, 2]
    amt = [
        _leg(1, True, "a", "F", date(2026, 1, 1), "1000", "b", "F"),
        _leg(2, False, "b", "F", date(2026, 1, 3), "1200", "a", "F"),
    ]
    assert pair_switches(amt)[1] == [1, 2]


# ------------------------------------------------------------------ matching
def _schemes():
    def rec(i, base, plan, opt):
        return SchemeRecord(i, f"{base} - {plan} - {opt}", base, plan, opt)

    return SchemeMatcher([
        rec("A1", "Motilal Oswal Midcap Fund", "REGULAR", "GROWTH"),
        rec("A2", "Motilal Oswal Midcap Fund", "DIRECT", "GROWTH"),
        rec("A3", "Motilal Oswal Midcap Fund", "REGULAR", "IDCW"),
        rec("B1", "Axis Children's Fund", "DIRECT", "GROWTH"),
        rec("B2", "Axis Children's Fund", "DIRECT", "GROWTH"),  # duplicate name, different code
        rec("C1", "ICICI Prudential Flexi Cap Fund", "REGULAR", "GROWTH"),
        rec("C2", "ICICI Prudential Flexi Cap Fund", "DIRECT", "GROWTH"),
        rec("D1", "quant Gilt Fund", "DIRECT", "GROWTH"),
        rec("D2", "quant Gilt Fund", "DIRECT", "IDCW"),
    ])  # fmt: skip


def test_match_auto_and_plan_option_never_cross():
    m = _schemes()
    r = m.match("Motilal Oswal Midcap Fund - Regular Plan Growth")
    assert (r.status, r.scheme_id) == ("AUTO", "A1")
    assert m.match("Motilal Oswal Midcap Fund - Direct Plan - Growth").scheme_id == "A2"


def test_match_plan_not_assumed_when_cas_name_is_silent():
    r = _schemes().match(
        "ICICI Prudential Flexi Cap Fund Growth"
    )  # says neither Direct nor Regular
    assert r.status == "AMBIGUOUS" and r.scheme_id is None
    assert {c.scheme_id for c in r.candidates} == {"C1", "C2"}  # both offered; user decides


def test_unlabeled_amfi_records_never_auto_match():
    from app.domain.importing.matching import SchemeMatcher, SchemeRecord

    m = SchemeMatcher(
        [
            SchemeRecord(
                "U1", "X Midcap Fund - UNKNOWN - UNKNOWN", "X Midcap Fund", "UNKNOWN", "UNKNOWN"
            )
        ]
    )
    r = m.match("X Midcap Fund - Regular Plan - Growth")
    assert r.status == "AMBIGUOUS" and r.scheme_id is None and r.candidates[0].scheme_id == "U1"


def test_match_handles_spacing_variants():
    assert _schemes().match("Motilal Oswal Mid Cap Fund - Regular Plan Growth").scheme_id == "A1"


def test_match_duplicate_names_need_user_choice():
    r = _schemes().match("Axis Children's Fund - Direct Plan - Growth Option")
    assert r.status == "AMBIGUOUS" and {c.scheme_id for c in r.candidates} == {"B1", "B2"}


def test_match_unknown_option_is_not_guessed():
    r = _schemes().match("quant Gilt Fund - Direct Plan")
    assert r.status == "AMBIGUOUS" and r.scheme_id is None
    assert {c.scheme_id for c in r.candidates} == {"D1", "D2"}


def test_match_none_when_unknown():
    assert _schemes().match("Totally Different Fund - Direct Plan - Growth").status == "NONE"
