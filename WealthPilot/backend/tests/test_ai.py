"""AI assistant: off by default, de-identified, audited, capped, and unable to change anything."""

import json
import re
import uuid
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.ai import facts
from app.ai.privacy import assert_deidentified, check_text, lakh, round_sig
from app.ai.provider import LLMError, LLMResult, OpenAIProvider, scrub
from app.api.v1.ai import get_llm
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.db.session import get_db
from app.main import app
from app.models.ai import AiRequest
from app.models.foundation import AuditLog, FamilyMember
from app.models.goals import InvestmentGoal
from app.models.ledger import MutualFundScheme
from app.services import auth_service
from app.services.ai_service import AIService
from tests.test_allocation_service import World
from tests.test_auth_access import H, login, make_user

GOOD = {
    "headline": "Mostly equity with a small deposit cushion.",
    "observations": [
        {"title": "Equity heavy", "detail": "Equity is most of the mix.", "tone": "watch"}
    ],
    "questions_for_adviser": ["Is the mix right for the nearest goal?"],
}


class Fake:
    name, model = "fake", "fake-1"

    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply, error, []

    def complete(self, system, user, *, json_mode=False, max_tokens=900):
        self.calls.append({"system": system, "user": user, "json_mode": json_mode})
        if self.error:
            raise self.error
        out = (
            self.reply
            if self.reply is not None
            else (json.dumps(GOOD) if json_mode else "A short answer.")
        )
        return LLMResult(out, "fake-1", 120, 40)


@pytest.fixture(autouse=True)
def _reset():
    auth_service.clear_throttle()
    yield
    auth_service.clear_throttle()
    app.dependency_overrides.pop(get_llm, None)


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, base_url="http://testserver")
    app.dependency_overrides.pop(get_db, None)


class Fam:
    """Two members with distinctive names, one goal with a distinctive name, real-looking holdings."""

    def __init__(self, db):
        self.w = World(db)
        self.fam = self.w.fam
        self.a = self.w.mem
        self.a.display_name = "Zubinraj Thambi"
        self.h = self.w.holding()
        self.b = FamilyMember(family_id=self.fam.id, display_name="Quillfeather Menon")
        db.add(self.b)
        db.flush()
        self.fam.name = "The Zubinraj family"
        sch = db.get(MutualFundScheme, self.h.scheme_id)
        sch.latest_nav, sch.latest_nav_date, sch.asset_class = 20, date.today(), "EQUITY"
        self.w.run_import([self.w.txn(self.h, date(2024, 1, 5), "PURCHASE", "100", "1500")])
        self.g = InvestmentGoal(
            family_id=self.fam.id, name="Moonshot Villa Fund", category="HOME", kind="OPEN"
        )
        db.add(self.g)
        db.commit()


@pytest.fixture
def fx(db):
    return Fam(db)


def owner_client(db, client, fx, fake=None):
    app.dependency_overrides[get_llm] = lambda: fake
    return login(client, make_user(db, fx.fam))


# ------------------------------------------------------------------ the privacy gateway
def test_round_and_lakh():
    assert round_sig(5412345) == 5400000 and round_sig(0) == 0 and round_sig("0.0456", 2) == 0.046
    assert lakh("5412345") == 54.0 and lakh("12345") == 0.12


@pytest.mark.parametrize(
    "bad",
    [
        "ABCDE1234F",
        "mail me at a.b@example.com",
        "folio 12345678901",
        "see https://x.test",
        "call 9876543210",
    ],
)
def test_identifying_text_is_blocked_without_echoing_it(bad):
    with pytest.raises(ServiceError) as e:
        check_text(bad, set(), "question")
    assert e.value.code == "AI_PRIVACY_BLOCK" and bad not in e.value.message


def test_names_are_blocked_on_word_boundaries_only():
    with pytest.raises(ServiceError):
        check_text("How is asha doing?", {"Asha"}, "question")
    check_text("A fashion fund?", {"Asha"}, "question")  # not the same word
    check_text("Member 1 holds a lot", {"Asha"}, "question")


def test_payload_guard_skips_only_our_own_labels():
    ok = {
        "members": [{"alias": "Member 1", "share_pct": 50.0}],
        "cat": "Equity Scheme - Flexi Cap Fund",
    }
    assert_deidentified(ok, {"Asha"}, {"Member 1", "Equity Scheme - Flexi Cap Fund"})
    with pytest.raises(ServiceError):
        assert_deidentified({"members": [{"alias": "Asha"}]}, {"Asha"}, {"Member 1"})


def test_facts_contain_no_names_and_no_exact_amounts(db, fx):
    f = facts.build(db, fx.fam.id)
    blob = json.dumps(f["payload"])
    for secret in ("Zubinraj", "Quillfeather", "Thambi", "Menon", "Moonshot", "Villa"):
        assert secret.lower() not in blob.lower(), secret
    assert not re.search(r"\d{7,}", blob)  # nothing that looks like an exact rupee amount or an id
    assert f["payload"]["total_lakh"] == 0.02 and f["payload"]["members"][0]["alias"].startswith(
        "Member "
    )
    assert "Zubinraj Thambi" in f["names"] and "Moonshot Villa Fund" in f["names"]
    assert set(f["aliases"]) >= {"Member 1", "Member 2", "Goal 1"}
    assert all(set(v) == {"type", "id"} for v in f["aliases"].values())  # ids, never names


def test_nothing_to_summarise_is_a_clear_error(db):
    w = World(db)
    db.commit()
    with pytest.raises(ServiceError) as e:
        facts.build(db, w.fam.id)
    assert e.value.code == "AI_NO_DATA"


# ------------------------------------------------------------------ the provider
def mock_provider(handler):
    return OpenAIProvider(
        "sk-test-ABCDEFGH12345678", "gpt-x", transport=httpx.MockTransport(handler)
    )


def test_openai_request_shape_and_reply():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = (
            str(req.url),
            req.headers["authorization"],
            json.loads(req.content),
        )
        return httpx.Response(
            200,
            json={
                "model": "gpt-x-2",
                "choices": [{"message": {"content": "hi"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    r = mock_provider(handler).complete("SYS", "USER", json_mode=True, max_tokens=123)
    assert (
        seen["url"] == "https://api.openai.com/v1/chat/completions"
        and seen["auth"] == "Bearer sk-test-ABCDEFGH12345678"
    )
    b = seen["body"]
    assert (
        b["model"] == "gpt-x"
        and b["max_completion_tokens"] == 123
        and b["response_format"] == {"type": "json_object"}
    )
    assert [m["role"] for m in b["messages"]] == ["system", "user"] and "tools" not in b
    assert (r.text, r.model, r.prompt_tokens, r.completion_tokens) == ("hi", "gpt-x-2", 7, 3)


@pytest.mark.parametrize(
    "status, code",
    [
        (401, "AI_KEY_REJECTED"),
        (429, "AI_QUOTA"),
        (404, "AI_MODEL"),
        (500, "AI_UPSTREAM"),
        (400, "AI_UPSTREAM"),
    ],
)
def test_openai_errors_are_mapped_without_leaking(status, code):
    p = mock_provider(
        lambda req: httpx.Response(
            status, json={"error": {"message": "bad key sk-test-ABCDEFGH12345678 for org X"}}
        )
    )
    with pytest.raises(LLMError) as e:
        p.complete("s", "u")
    assert e.value.code == code and "sk-" not in e.value.message and "org X" not in e.value.message


def test_openai_network_and_shape_failures():
    def boom(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(LLMError) as e:
        mock_provider(boom).complete("s", "u")
    assert e.value.code == "AI_UNREACHABLE"

    def slow(req):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(LLMError) as e:
        mock_provider(slow).complete("s", "u")
    assert e.value.code == "AI_TIMEOUT"
    with pytest.raises(LLMError) as e:
        mock_provider(lambda r: httpx.Response(200, json={"nope": 1})).complete("s", "u")
    assert e.value.code == "AI_BAD_REPLY"


def test_scrub_removes_keys():
    out = scrub("token sk-abcdefghij1234 and mine", "mine")
    assert "abcdefghij1234" not in out and "mine" not in out


# ------------------------------------------------------------------ the service through HTTP
def test_off_by_default_and_not_configured(db, client, fx):
    c = owner_client(db, client, fx, None)
    s = c.get("/api/v1/ai/status").json()
    assert s["configured"] is False and s["enabled"] is False
    assert c.post("/api/v1/ai/insights", json={}, headers=H).json()["code"] == "AI_NOT_CONFIGURED"
    assert (
        c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H).json()["code"]
        == "AI_NOT_CONFIGURED"
    )
    fake = Fake()
    app.dependency_overrides[get_llm] = lambda: fake
    assert c.get("/api/v1/ai/status").json()["opted_in"] is False
    assert c.post("/api/v1/ai/insights", json={}, headers=H).json()["code"] == "AI_DISABLED"
    assert (
        c.post("/api/v1/ai/ask", json={"question": "hi"}, headers=H).json()["code"] == "AI_DISABLED"
    )
    assert fake.calls == []  # nothing left the machine


def test_only_the_owner_can_switch_it_on_and_it_is_audited(db, client, fx):
    app.dependency_overrides[get_llm] = lambda: Fake()
    editor = login(
        TestClient(app, base_url="http://testserver"), make_user(db, fx.fam, role="EDITOR")
    )
    assert editor.put("/api/v1/ai/settings", json={"enabled": True}, headers=H).status_code == 403
    c = login(client, make_user(db, fx.fam, email="boss@example.com"))
    s = c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H).json()
    assert s["enabled"] and s["consent"]["by"] == "boss@example.com" and s["consent"]["version"]
    assert (
        c.put("/api/v1/ai/settings", json={"enabled": False}, headers=H).json()["enabled"] is False
    )
    acts = (
        db.execute(
            select(AuditLog.action).where(
                AuditLog.entity_type == "ai", AuditLog.family_id == fx.fam.id
            )
        )
        .scalars()
        .all()
    )
    assert sorted(acts) == ["disable", "enable"]


def test_preview_shows_exactly_what_would_be_sent(db, client, fx):
    c = owner_client(db, client, fx, Fake())
    p = c.get("/api/v1/ai/preview").json()
    assert p["payload"]["total_lakh"] == 0.02 and p["names"]["Member 1"] in (
        "Zubinraj Thambi",
        "Quillfeather Menon",
    )
    assert "Zubinraj" not in json.dumps(p["payload"]) and p["never_sent"]


def test_insights_are_sent_deidentified_recorded_and_cached(db, client, fx):
    fake = Fake()
    c = owner_client(db, client, fx, fake)
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    r = c.post("/api/v1/ai/insights", json={}, headers=H).json()
    assert (
        r["insights"]["headline"] == GOOD["headline"]
        and r["cached"] is False
        and r["kind"] == "ESTIMATE"
        and r["disclaimer"]
    )
    sent = fake.calls[0]
    assert sent["json_mode"] and "fixed" not in sent["system"].lower().replace("fixed deposit", "")
    for secret in ("Zubinraj", "Quillfeather", "Moonshot", fx.fam.name):
        assert secret.lower() not in (sent["system"] + sent["user"]).lower()
    row = db.execute(select(AiRequest).where(AiRequest.family_id == fx.fam.id)).scalar_one()
    assert (
        row.status == "OK"
        and row.prompt_tokens == 120
        and json.dumps(row.request)
        and "Zubinraj" not in json.dumps([row.request, row.aliases])
    )
    again = c.post("/api/v1/ai/insights", json={}, headers=H).json()
    assert again["cached"] is True and len(fake.calls) == 1
    assert (
        c.post("/api/v1/ai/insights", json={"refresh": True}, headers=H).json()["cached"] is False
        and len(fake.calls) == 2
    )


def test_question_is_checked_and_answered(db, client, fx):
    fake = Fake()
    c = owner_client(db, client, fx, fake)
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    ok = c.post(
        "/api/v1/ai/ask", json={"question": "Is Member 1 too concentrated?"}, headers=H
    ).json()
    assert ok["text"] == "A short answer." and ok["question"].startswith("Is Member 1")
    n = len(fake.calls)
    for bad in (
        "How is Zubinraj doing?",
        "my pan is ABCDE1234F",
        "tell quill@x.com",
        "Moonshot Villa Fund status?",
    ):
        r = c.post("/api/v1/ai/ask", json={"question": bad}, headers=H)
        assert r.status_code == 422 and r.json()["code"] == "AI_PRIVACY_BLOCK", bad
    assert (
        c.post("/api/v1/ai/ask", json={"question": "  "}, headers=H).json()["code"]
        == "BAD_QUESTION"
    )
    assert (
        c.post("/api/v1/ai/ask", json={"question": "x" * 501}, headers=H).json()["code"]
        == "BAD_QUESTION"
    )
    assert len(fake.calls) == n  # blocked questions never reach the model


def test_model_text_cannot_inject_markup_or_control_characters(db, client, fx):
    fake = Fake(reply="Fine.\x00\x07 <script>alert(1)</script>")
    c = owner_client(db, client, fx, fake)
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    t = c.post("/api/v1/ai/ask", json={"question": "Summary?"}, headers=H).json()["text"]
    assert (
        "\x00" not in t and "\x07" not in t
    )  # control characters stripped; the page renders text, never HTML


def test_unreadable_json_and_upstream_errors_are_recorded_as_errors(db, client, fx):
    bad = Fake(reply="not json at all")
    c = owner_client(db, client, fx, bad)
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    assert c.post("/api/v1/ai/insights", json={}, headers=H).json()["code"] == "AI_BAD_REPLY"
    app.dependency_overrides[get_llm] = lambda: Fake(
        error=LLMError("AI_QUOTA", "credit used up", 429)
    )
    r = c.post("/api/v1/ai/insights", json={"refresh": True}, headers=H)
    assert r.status_code == 429 and r.json()["code"] == "AI_QUOTA"
    codes = db.execute(
        select(AiRequest.status, AiRequest.error_code).where(AiRequest.family_id == fx.fam.id)
    ).all()
    assert sorted(codes) == [("ERROR", "AI_BAD_REPLY"), ("ERROR", "AI_QUOTA")]
    hist = c.get("/api/v1/ai/history").json()["items"]
    assert len(hist) == 2 and all(h["status"] == "ERROR" for h in hist)


def test_daily_limit(db, client, fx, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_daily_call_limit", 2)
    fake = Fake()
    c = owner_client(db, client, fx, fake)
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    for _ in range(2):
        assert c.post("/api/v1/ai/ask", json={"question": "ok?"}, headers=H).status_code == 200
    r = c.post("/api/v1/ai/ask", json={"question": "ok?"}, headers=H)
    assert r.status_code == 429 and r.json()["code"] == "AI_LIMIT" and len(fake.calls) == 2
    assert c.get("/api/v1/ai/status").json()["calls_today"] == 2


def test_record_is_append_only(db, client, fx):
    c = owner_client(db, client, fx, Fake())
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    c.post("/api/v1/ai/ask", json={"question": "ok?"}, headers=H)
    with pytest.raises(Exception, match="append-only|not allowed|modif"):
        db.execute(text("UPDATE ai_requests SET response_text = 'edited'"))
    db.rollback()
    with pytest.raises(Exception, match="append-only|not allowed|modif"):
        db.execute(text("DELETE FROM ai_requests"))
    db.rollback()


def test_member_limited_viewers_and_viewers_cannot_use_it(db, client, fx):
    app.dependency_overrides[get_llm] = lambda: Fake()
    scoped = login(
        TestClient(app, base_url="http://testserver"),
        make_user(db, fx.fam, role="VIEWER", scope="LISTED", members=[fx.a]),
    )
    for path in ("/api/v1/ai/status", "/api/v1/ai/preview", "/api/v1/ai/history"):
        assert scoped.get(path).status_code == 403, path
    viewer = login(client, make_user(db, fx.fam, role="VIEWER"))
    assert viewer.post("/api/v1/ai/insights", json={}, headers=H).status_code == 403
    assert viewer.get("/api/v1/ai/status").status_code == 200
    assert TestClient(app, base_url="http://testserver").get("/api/v1/ai/status").status_code == 401


def test_the_service_never_touches_financial_tables(db, fx):
    before = {
        t: db.scalar(text(f"select count(*) from {t}"))
        for t in ("holdings", "transactions", "goal_allocations", "fixed_deposits")
    }
    s = AIService(db, fx.fam.id, None, Fake())
    s.set_enabled(True)
    s.insights()
    s.ask("anything?")
    after = {t: db.scalar(text(f"select count(*) from {t}")) for t in before}
    assert before == after
    assert uuid.UUID(str(fx.fam.id))


def test_the_key_is_never_in_status_history_or_errors(db, client, fx, monkeypatch):
    monkeypatch.setattr(get_settings(), "openai_api_key", "sk-live-SECRETSECRET99")
    c = owner_client(
        db,
        client,
        fx,
        Fake(error=LLMError("AI_KEY_REJECTED", "bad key sk-live-SECRETSECRET99", 502)),
    )
    c.put("/api/v1/ai/settings", json={"enabled": True}, headers=H)
    r = c.post("/api/v1/ai/ask", json={"question": "ok?"}, headers=H)
    blob = r.text + c.get("/api/v1/ai/status").text + c.get("/api/v1/ai/history").text
    assert "SECRETSECRET" not in blob
    assert "SECRETSECRET" not in json.dumps(
        db.execute(select(AiRequest.request, AiRequest.response_text)).all(), default=str
    )
