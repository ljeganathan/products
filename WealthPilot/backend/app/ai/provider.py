"""The model behind a small interface, so the vendor can be swapped. Only the OpenAI client talks to the network.

The API key comes from the environment only: it is never stored in the database, written to a log, or put in an
error message. The client sends one request and returns text; it has no tools and cannot act on anything."""

import re
from dataclasses import dataclass
from typing import Protocol

import httpx


class LLMError(Exception):
    """A failure with a message that is safe to show (no key, no request body, no raw upstream text)."""

    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None


class LLMProvider(Protocol):
    name: str
    model: str

    def complete(
        self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 900
    ) -> LLMResult: ...


KEY_SHAPE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


def scrub(text: str, key: str | None = None) -> str:
    if key:
        text = text.replace(key, "***")
    return KEY_SHAPE.sub("sk-***", text)


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self._key, self.model, self._base = api_key, model, base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)

    def complete(
        self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 900
    ) -> LLMResult:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_completion_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = self._client.post(
                f"{self._base}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {self._key}"},
            )
        except httpx.TimeoutException:
            raise LLMError(
                "AI_TIMEOUT", "The AI service took too long to answer. Try again in a moment.", 504
            ) from None
        except httpx.HTTPError:
            raise LLMError(
                "AI_UNREACHABLE",
                "Could not reach the AI service. Check the internet connection.",
                502,
            ) from None
        if r.status_code == 401:
            raise LLMError(
                "AI_KEY_REJECTED", "The AI service rejected the API key. Check OPENAI_API_KEY.", 502
            )
        if r.status_code == 429:
            raise LLMError(
                "AI_QUOTA", "The AI service says the rate limit or credit balance is used up.", 429
            )
        if r.status_code == 404:
            raise LLMError(
                "AI_MODEL", "The AI service does not know this model name. Check OPENAI_MODEL.", 502
            )
        if r.status_code >= 400:
            raise LLMError(
                "AI_UPSTREAM", f"The AI service returned an error ({r.status_code}).", 502
            )
        try:
            data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMError(
                "AI_BAD_REPLY", "The AI service sent a reply this app could not read.", 502
            ) from None
        return LLMResult(
            text,
            data.get("model") or self.model,
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
