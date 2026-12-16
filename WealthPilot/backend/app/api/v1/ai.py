from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai.provider import LLMProvider, OpenAIProvider
from app.api.deps import get_principal, require_owner
from app.core.config import get_settings
from app.db.session import get_db
from app.services.ai_service import AIService
from app.services.auth_service import Principal

router = APIRouter(prefix="/ai", tags=["ai"])
Db = Annotated[Session, Depends(get_db)]


def get_llm() -> LLMProvider | None:
    """The provider, or None when no key is set. Tests replace this dependency; nothing else builds a client."""
    cfg = get_settings()
    return (
        OpenAIProvider(cfg.openai_api_key, cfg.openai_model, cfg.openai_base_url)
        if cfg.openai_api_key
        else None
    )


def svc(
    db: Db, p: Principal = Depends(get_principal), llm: LLMProvider | None = Depends(get_llm)
) -> AIService:
    return AIService(db, p.family.id, p.user.id if p.user else None, llm)


class SwitchIn(BaseModel):
    enabled: bool


class AskIn(BaseModel):
    question: str = Field(max_length=2000)


class InsightsIn(BaseModel):
    refresh: bool = False


@router.get("/status")
def status(s: AIService = Depends(svc)):
    return s.status()


@router.put("/settings")
def switch(
    body: SwitchIn,
    db: Db,
    p: Principal = Depends(require_owner),
    llm: LLMProvider | None = Depends(get_llm),
):
    return AIService(db, p.family.id, p.user.id if p.user else None, llm).set_enabled(body.enabled)


@router.get("/preview")
def preview(s: AIService = Depends(svc)):
    return s.preview()


@router.post("/insights")
def insights(body: InsightsIn, s: AIService = Depends(svc)):
    return s.insights(body.refresh)


@router.post("/ask")
def ask(body: AskIn, s: AIService = Depends(svc)):
    return s.ask(body.question)


@router.get("/history")
def history(limit: int = Query(20, ge=1, le=100), s: AIService = Depends(svc)):
    return {"items": s.history(limit)}
