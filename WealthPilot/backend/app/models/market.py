"""Phase 4: NAV history (append-only, versioned) and NAV ingestion logs. docs/phase1/04 §2.5."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin

NAV = Numeric(18, 6)


class NavUpdateLog(UUIDPrimaryKeyMixin, Base):
    """One row per NAV ingestion run (backfill or daily)."""

    __tablename__ = "nav_update_logs"
    __table_args__ = (
        CheckConstraint("kind IN ('BACKFILL','DAILY')", name="kind_valid"),
        CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED')", name="status_valid"),
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    source: Mapped[str] = mapped_column(String(20), server_default="AMFI", nullable=False)
    status: Mapped[str] = mapped_column(String(10), server_default="RUNNING", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    progress: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    rows_total: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    rows_inserted: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    rows_unchanged: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    rows_corrected: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    error: Mapped[str | None] = mapped_column(Text)


class NavHistory(UUIDPrimaryKeyMixin, Base):
    """Append-only. A changed NAV is a new `version`; the old row flips is_current=false."""

    __tablename__ = "nav_history"
    __table_args__ = (
        Index(
            "uq_nav_history_current",
            "scheme_id",
            "nav_date",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )
    scheme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mutual_fund_schemes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    nav_date: Mapped[date] = mapped_column(Date, nullable=False)
    nav: Mapped[Decimal] = mapped_column(NAV, nullable=False)
    source: Mapped[str] = mapped_column(String(20), server_default="AMFI", nullable=False)
    log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nav_update_logs.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
