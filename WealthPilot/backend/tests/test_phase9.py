"""Phase 9: capital gains, tax rules, exports, audit log view, session management, response headers."""

import io
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.db.session import get_db
from app.domain.finance.lots import build_lots
from app.domain.tax import Rule, add_months, estimate, pick_rule, term
from app.main import app
from app.models.foundation import FamilyMember
from app.services import audit_view, auth_service, exports
from tests.test_allocation_service import World
from tests.test_auth_access import PW, H, login, make_user


@pytest.fixture(autouse=True)
def _reset_throttle():
    auth_service.clear_throttle()
    yield
    auth_service.clear_throttle()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, base_url="http://testserver")
    app.dependency_overrides.clear()


def another_client():
    return TestClient(app, base_url="http://testserver")


# ------------------------------------------------------------------ pure tax logic
def test_add_months_clamps_to_month_end():
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2023, 1, 31), 1) == date(2023, 2, 28)
    assert add_months(date(2024, 3, 15), 12) == date(2025, 3, 15)
    assert add_months(date(2024, 11, 30), 3) == date(2025, 2, 28)


def test_term_boundary_is_more_than_the_months():
    r = Rule("EQUITY", date(2020, 1, 1), 12)
    assert (
        term(date(2024, 3, 15), date(2025, 3, 15), r) == "SHORT"
    )  # exactly 12 months is not more than 12
    assert term(date(2024, 3, 15), date(2025, 3, 16), r) == "LONG"
    assert term(date(2024, 3, 15), date(2025, 3, 16), None) == "UNKNOWN"


def test_rule_in_force_on_the_sale_date():
    old, new = Rule("EQUITY", date(2020, 1, 1), 12), Rule("EQUITY", date(2024, 7, 23), 12)
    debt = Rule("DEBT", date(2020, 1, 1), 36)
    rules = [old, new, debt]
    assert pick_rule(rules, "EQUITY", date(2024, 7, 22)) is old
    assert pick_rule(rules, "EQUITY", date(2024, 7, 23)) is new
    assert pick_rule(rules, "GOLD", date(2024, 7, 23)) is None
    assert pick_rule(rules, "EQUITY", date(2019, 1, 1)) is None


def test_estimate_exemption_losses_and_missing_rates():
    r = Rule("EQUITY", date(2020, 1, 1), 12, D("0.20"), D("0.125"), D("100000"))
    assert estimate(D("150000"), "LONG", r) == (D("50000"), D("6250.000"))
    assert estimate(D("90000"), "LONG", r) == (D(0), D(0))
    assert estimate(D("-500"), "SHORT", r) == (D(0), D("0.00"))
    assert estimate(D("1000"), "SHORT", Rule("EQUITY", date(2020, 1, 1), 12)) == (D("1000"), None)
    assert estimate(D("1000"), "UNKNOWN", r) == (None, None)
    assert estimate(D("1000"), "LONG", None) == (None, None)


def test_lot_pieces_add_up_to_the_sale():
    book = build_lots(
        [
            (date(2023, 1, 5), "PURCHASE", D("10"), D("1000")),
            (date(2024, 6, 5), "PURCHASE", D("10"), D("2000")),
            (date(2025, 1, 5), "REDEMPTION", D("-15"), D("-4500")),
        ]
    )
    (r,) = book.realised
    assert [(p[0], p[1], p[2]) for p in r.pieces] == [
        (date(2023, 1, 5), D("10"), D("1000")),
        (date(2024, 6, 5), D("5"), D("1000")),
    ]
    assert sum(p[1] for p in r.pieces) == r.units and sum(p[2] for p in r.pieces) == r.cost


# ------------------------------------------------------------------ service and HTTP
class Sale:
    """Alice buys 10 units long ago and 10 units recently, then sells 15; Bob only holds."""

    def __init__(self, db):
        self.w = World(db)
        self.fam = self.w.fam
        self.a = self.w.mem
        self.a.display_name = "Alice"
        self.h = self.w.holding()
        self.b = FamilyMember(family_id=self.fam.id, display_name="Bob")
        db.add(self.b)
        db.flush()
        self.w.run_import(
            [
                self.w.txn(self.h, date(2023, 1, 5), "PURCHASE", "10", "1000"),
                self.w.txn(self.h, date(2025, 6, 5), "PURCHASE", "10", "2000"),
            ]
        )
        self.w.run_import([self.w.txn(self.h, date(2025, 9, 5), "REDEMPTION", "-15", "-4500")])
        self.w.mem = self.b
        self.hb = self.w.holding()
        self.w.run_import([self.w.txn(self.hb, date(2025, 2, 1), "PURCHASE", "5", "500")])
        self.w.run_import([self.w.txn(self.hb, date(2025, 8, 1), "REDEMPTION", "-5", "-700")])
        db.commit()


@pytest.fixture
def sale(db):
    return Sale(db)


RULE = {
    "asset_class": "OTHER",
    "effective_from": "2020-01-01",
    "long_term_months": 12,
    "ltcg_rate": "0.125",
    "stcg_rate": "0.20",
    "ltcg_exempt_per_fy": "0",
}


def asset_class(db, sale):
    from app.models.ledger import MutualFundScheme

    return db.get(MutualFundScheme, sale.h.scheme_id).asset_class


def test_report_without_rules_gives_gains_but_no_tax(db, client, sale):
    owner = make_user(db, sale.fam)
    login(client, owner)
    rep = client.get("/api/v1/reports/capital-gains").json()
    assert rep["totals"] == {
        "proceeds": "5200.00",
        "cost": "2500.00",
        "gain": "2700.00",
        "tax_estimate": None,
    }
    assert {r["term"] for r in rep["rows"]} == {"UNKNOWN"}
    assert rep["missing_rules"] == [asset_class(db, sale)]
    assert rep["fy_options"] == ["FY 2025-26"]
    alice = [r for r in rep["rows"] if r["member"] == "Alice"]
    assert [
        (r["bought"], r["units"], r["proceeds"], r["cost"], r["gain"])
        for r in sorted(alice, key=lambda r: r["bought"])
    ] == [
        ("2023-01-05", "10.000", "3000.00", "1000.00", "2000.00"),
        ("2025-06-05", "5.000", "1500.00", "1000.00", "500.00"),
    ]


def test_rules_split_terms_and_estimate_tax(db, client, sale):
    owner = make_user(db, sale.fam)
    login(client, owner)
    rule = dict(RULE, asset_class=asset_class(db, sale))
    assert client.put("/api/v1/reports/tax-rules", json=rule, headers=H).status_code == 200
    rep = client.get("/api/v1/reports/capital-gains", params={"fy": "FY 2025-26"}).json()
    by = {(s["term"]): s for s in rep["summary"]}
    # Alice: 2000 long, 500 short; Bob: 5 units bought 2025-02-01 sold 2025-08-01 for 700 -> 200 short
    assert by["LONG"]["gain"] == "2000.00" and by["LONG"]["tax_estimate"] == "250.00"
    assert by["SHORT"]["gain"] == "700.00" and by["SHORT"]["tax_estimate"] == "140.00"
    assert rep["totals"]["tax_estimate"] == "390.00" and rep["missing_rules"] == []
    # saving the same effective date again updates it instead of duplicating
    client.put("/api/v1/reports/tax-rules", json=dict(rule, long_term_months=36), headers=H)
    assert len(client.get("/api/v1/reports/tax-rules").json()["items"]) == 1
    assert {r["term"] for r in client.get("/api/v1/reports/capital-gains").json()["rows"]} == {
        "SHORT"
    }


def test_rule_validation(db, client, sale):
    login(client, make_user(db, sale.fam))
    for bad in (
        dict(RULE, asset_class="CRYPTO"),
        dict(RULE, ltcg_rate="12.5"),
        dict(RULE, long_term_months=500),
        dict(RULE, stcg_rate="abc"),
        dict(RULE, ltcg_exempt_per_fy="-1"),
    ):
        assert client.put("/api/v1/reports/tax-rules", json=bad, headers=H).status_code == 422, bad


def test_who_can_do_what(db, client, sale):
    editor = make_user(db, sale.fam, role="EDITOR")
    scoped = make_user(db, sale.fam, role="VIEWER", scope="LISTED", members=[sale.b])
    c = login(client, editor)
    assert c.put("/api/v1/reports/tax-rules", json=RULE, headers=H).status_code == 403
    assert c.get("/api/v1/audit-log").status_code == 403
    assert c.get("/api/v1/reports/capital-gains").status_code == 200
    s = login(another_client(), scoped)
    rep = s.get("/api/v1/reports/capital-gains").json()
    assert {r["member"] for r in rep["rows"]} == {"Bob"} and rep["totals"]["gain"] == "200.00"
    assert s.get("/api/v1/reports/tax-rules").status_code == 403
    assert s.get("/api/v1/audit-log").status_code == 403
    assert s.get("/api/v1/reports/export/transactions").status_code == 200
    assert another_client().get("/api/v1/reports/capital-gains").status_code == 401
    assert another_client().get("/api/v1/audit-log").status_code == 401


def test_exports_are_real_workbooks_and_respect_scope(db, client, sale):
    login(client, make_user(db, sale.fam))
    for kind, sheet in (
        ("holdings", "Holdings"),
        ("transactions", "Transactions"),
        ("capital-gains", "Sales"),
    ):
        r = client.get(f"/api/v1/reports/export/{kind}")
        assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
        assert (
            "attachment" in r.headers["content-disposition"]
            and r.headers["cache-control"] == "no-store"
        )
        assert sheet in load_workbook(io.BytesIO(r.content)).sheetnames
    assert client.get("/api/v1/reports/export/passwords").status_code == 404
    s = login(
        another_client(), make_user(db, sale.fam, role="VIEWER", scope="LISTED", members=[sale.b])
    )
    ws = load_workbook(io.BytesIO(s.get("/api/v1/reports/export/transactions").content))[
        "Transactions"
    ]
    assert {row[1].value for row in ws.iter_rows(min_row=2)} == {"Bob"}


def test_spreadsheet_formulas_are_defused():
    for v in ("=1+1", "+cmd", "-2+3", "@SUM(A1)"):
        assert exports.safe(v) == "'" + v
    assert exports.safe("Normal fund") == "Normal fund" and exports.safe(5) == 5


def test_exports_never_contain_a_pan_or_a_full_folio(db, client, sale):
    login(client, make_user(db, sale.fam))
    for kind in ("holdings", "transactions", "capital-gains"):
        wb = load_workbook(io.BytesIO(client.get(f"/api/v1/reports/export/{kind}").content))
        text = " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value)
        assert "XXXXXXX0001" in text or kind == "capital-gains"
        assert "x" * 30 not in text


# ------------------------------------------------------------------ audit view
def test_audit_log_shows_who_did_what_and_hides_secrets(db, client, sale):
    owner = make_user(db, sale.fam, email="owner@example.com")
    login(client, owner)
    client.put("/api/v1/reports/tax-rules", json=dict(RULE, asset_class="EQUITY"), headers=H)
    log = client.get("/api/v1/audit-log").json()
    kinds = {(i["entity_type"], i["action"]) for i in log["items"]}
    assert ("tax_rule", "create") in kinds and ("user", "login") in kinds
    mine = [i for i in log["items"] if i["entity_type"] == "tax_rule"][0]
    assert mine["user"] == "owner@example.com" and mine["after"]["asset_class"] == "EQUITY"
    only = client.get("/api/v1/audit-log", params={"entity_type": "tax_rule"}).json()
    assert {i["entity_type"] for i in only["items"]} == {"tax_rule"} and only["total"] == 1
    assert "tax_rule" in log["kinds"] and "login" in log["actions"]
    assert client.get("/api/v1/audit-log", params={"limit": 1}).json()["items"].__len__() == 1
    assert audit_view._clean({"a": {"password": "x", "token_hash": "y", "ok": 1}}) == {
        "a": {"password": "***", "token_hash": "***", "ok": 1}
    }


def test_rule_delete_is_audited_and_owner_only(db, client, sale):
    owner = make_user(db, sale.fam)
    login(client, owner)
    rid = client.put("/api/v1/reports/tax-rules", json=RULE, headers=H).json()["id"]
    editor = login(another_client(), make_user(db, sale.fam, role="EDITOR"))
    assert editor.delete(f"/api/v1/reports/tax-rules/{rid}", headers=H).status_code == 403
    assert client.delete(f"/api/v1/reports/tax-rules/{rid}", headers=H).status_code == 200
    assert client.get("/api/v1/reports/tax-rules").json()["items"] == []
    acts = [
        i["action"]
        for i in client.get("/api/v1/audit-log", params={"entity_type": "tax_rule"}).json()["items"]
    ]
    assert sorted(acts) == ["create", "delete"]
    assert client.delete(f"/api/v1/reports/tax-rules/{rid}", headers=H).status_code == 404


# ------------------------------------------------------------------ headers and sessions
def test_security_headers_and_no_store(client):
    r = client.get("/api/v1/health")
    assert (
        r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    )
    assert (
        r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"
    )


def test_sessions_list_and_revoke(db, client, sale):
    u = make_user(db, sale.fam)
    first = login(client, u)
    second = login(another_client(), u)
    items = first.get("/api/v1/auth/sessions").json()["items"]
    assert len(items) == 2 and sum(i["current"] for i in items) == 1
    other = [i for i in items if not i["current"]][0]
    assert first.delete(f"/api/v1/auth/sessions/{other['id']}", headers=H).status_code == 200
    assert second.get("/api/v1/auth/me").status_code == 401
    assert first.get("/api/v1/auth/me").status_code == 200
    assert first.delete("/api/v1/auth/sessions/not-a-uuid", headers=H).status_code == 404
    third = login(another_client(), u)
    assert first.post("/api/v1/auth/sessions/revoke-others", headers=H).status_code == 200
    assert (
        third.get("/api/v1/auth/me").status_code == 401
        and first.get("/api/v1/auth/me").status_code == 200
    )
    # someone else's session cannot be touched
    v = login(another_client(), make_user(db, sale.fam, role="VIEWER"))
    mine = first.get("/api/v1/auth/sessions").json()["items"][0]["id"]
    assert v.delete(f"/api/v1/auth/sessions/{mine}", headers=H).status_code == 404
    assert first.get("/api/v1/auth/me").status_code == 200
    assert PW
