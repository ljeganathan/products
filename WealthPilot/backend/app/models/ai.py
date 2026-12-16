"""Phase 11: a record of every call to the AI service: exactly what left this computer, and what came back."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin


class AiRequest(UUIDPrimaryKeyMixin, Base):
    """Append-only (a trigger blocks UPDATE and DELETE). `request` is the de-identified payload that was sent;
    `aliases` maps 'Member 1' / 'Goal 1' to ids (never names), so the screen can show real names locally."""

    __tablename__ = "ai_requests"
    __table_args__ = (
        CheckConstraint("feature IN ('INSIGHTS','QUESTION')", name="feature_valid"),
        CheckConstraint("status IN ('OK','ERROR')", name="status_valid"),
        Index("ix_ai_requests_family_created", "family_id", "created_at"),
        Index("ix_ai_requests_cache", "family_id", "feature", "payload_hash"),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("families.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    feature: Mapped[str] = mapped_column(String(10), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(60), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    aliases: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    response_text: Mapped[str | None] = mapped_column(Text)
    response_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(5), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(30))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
