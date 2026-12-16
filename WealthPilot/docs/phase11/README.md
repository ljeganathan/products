# Phase 11: AI Insights (opt-in, de-identified, read-only)

## What it is
An **AI Insights** page that asks a language model (OpenAI, behind a swappable interface) to explain your portfolio in plain English, and to answer questions about it. It reads summarised numbers and writes text. It **never changes** a holding, goal, allocation, deposit or any other record, has no tools, and cannot take actions.

* **Portfolio insights**: a headline, 3 to 6 observations (good sign / worth a look / note) and questions to take to an adviser, covering mix, concentration, goals, SIPs and deposits.
* **Ask a question**: free text, up to 500 characters, answered only from the same summary.
* **Everything sent so far**: every request, what it cost in tokens, and whether it worked.

## Switching it on (nothing is sent until you do both)
1. Put your key in `.env` as `OPENAI_API_KEY=...` (optionally `OPENAI_MODEL`, default `gpt-4o-mini`; `AI_DAILY_CALL_LIMIT`, default 30), then `docker compose restart api`. The key is read from the environment only. It is never saved in the database, written to a log or shown in the app or in an error.
2. An **owner** opens AI Insights, can press *See exactly what would be sent*, and turns it on. The consent (who, when, which version of the wording) is recorded and appears in the Audit log. Turn it off any time.

Without a key, or without the owner's opt-in, no request is ever made. Editors and viewers can see the status; only owners and editors can generate; member-limited accounts cannot open it at all.

## What is sent, and what is not
Sent: totals in **₹ lakh rounded to 2 significant figures**; percentages (asset mix, AMFI category mix, concentration, share per member); per goal its category, years left, status, progress and gap in lakh; SIP and fixed-deposit counts and maturities. Members and goals appear only as **"Member 1" / "Goal 1"** (the legend stays on this computer and is used to put names back when you read the answer).

Never sent: names of members, goals, the family, banks or funds; PAN; folio numbers; e-mail or phone numbers; exact amounts; notes; transactions. Individual fund names are not sent either, only their category.

Two layers enforce this: the summary is *built* from numbers and generic labels (`app/ai/facts.py`), and then *checked* (`app/ai/privacy.py`): it stops anything shaped like a PAN, e-mail, web link or 8+ digit number, and any member, goal or family name (a first name or surname alone counts). Your questions go through the same check, so a question with a name is refused before sending, with a message, and never reaches the model.

## Guard rails on what comes back
* The model is told to use only the numbers given, not to name or recommend any specific fund to buy, sell or switch, not to predict returns and not to give tax or legal advice. Instructions hidden in data or a question are to be ignored.
* Insights must come back as JSON in a fixed shape; anything else is stored as an error and shown as "try again".
* Output is shown as **plain text** (never HTML) with control characters removed. Every answer is labelled ESTIMATE and carries a disclaimer added by this app, not by the model.
* A **daily cap** (30 requests by default; the 24-hour cache for an identical summary does not count against it).
* Errors are mapped to clear messages (key rejected, rate limit or credit used up, unknown model, no connection, timeout) with no upstream text and no key in them.

## The record
Every call writes a row to `ai_requests`: the exact de-identified payload, the question, the answer, model and token counts, or the error code. It is **append-only** (a database trigger blocks edits and deletes). Real names are not stored there: it keeps `Member 1 → id` and resolves the name only when you view it.

## Decisions and limits
* **OpenAI over plain HTTPS** (`/chat/completions`, no vendor library, no tools). `OPENAI_BASE_URL` exists for a proxy; production requires `https`.
* **Not built:** probabilistic goal projection (Monte-Carlo) and return forecasting, which the Phase 1 plan listed as later AI work. They would be statistics, not language-model output, and are better decided separately. Recommendation-style rebalancing is deliberately out: the assistant describes and asks questions, it does not tell you what to buy.
* **Cost** is yours (OpenAI bills the key). A typical insights request is a few thousand tokens.
* **Tested without the internet:** the OpenAI client is tested against a mock server (request shape, every error code, no key leakage). It has not been exercised against the live OpenAI service from here, because that needs your key. First real use is the proof: press *Generate insights* and read the result.
* Switching AI on sends data to a third party you chose. Review the preview first.

## Tests
`tests/test_ai.py` (30): rounding; blocking of PAN, e-mail, long numbers, links and names (including a first name alone, and word boundaries); facts hold no names or exact amounts and aliases map to ids; no data gives a clear error; the OpenAI request shape and every error mapping; network and malformed-reply failures; off by default and not configured send nothing; owner-only switch and audit; the preview; deidentified send, recording and caching; question checks (blocked questions never reach the model); control characters stripped; bad JSON and upstream errors recorded; daily cap; append-only record; viewer and member-limited restrictions; no change to financial tables; the key never appears in any response or record.
