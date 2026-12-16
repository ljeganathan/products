"""Phase 8: SIP schedules. Inferred from executed instalments (user-editable) or entered by hand."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SipSchedule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "sip_schedules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"], ["family_members.id", "family_members.family_id"],
            name="fk_sip_schedules_member_family",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("day_of_month BETWEEN 1 AND 31", name="day_valid"),
        CheckConstraint("frequency IN ('MONTHLY')", name="frequency_valid"),
        CheckConstraint("status IN ('ACTIVE','PAUSED','ENDED')", name="status_valid"),
        CheckConstraint("origin IN ('INFERRED','MANUAL')", name="origin_valid"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates_ordered"),
        CheckConstraint("instalments_total IS NULL OR instalments_total > 0", name="total_positive"),
        Index("ix_sip_schedules_family_id", "family_id"),
        Index("ix_sip_schedules_member_id", "member_id"),
        Index("ix_sip_schedules_holding_id", "holding_id"),
        # one inferred schedule per holding: re-running inference updates it instead of piling up copies
        Index("uq_sip_schedules_inferred_holding", "holding_id", unique=True, postgresql_where=text("origin = 'INFERRED'")),
    )  # fmt: skip
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("families.id", ondelete="RESTRICT"), nullable=False
    )
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    holding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("holdings.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    frequency: Mapped[str] = mapped_column(String(10), server_default="MONTHLY", nullable=False)
    day_of_month: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(8), server_default="ACTIVE", nullable=False)
    origin: Mapped[str] = mapped_column(String(10), nullable=False)
    instalments_total: Mapped[int | None] = mapped_column(Integer)
    user_locked: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )  # user edited: inference leaves it alone
    note: Mapped[str | None] = mapped_column(Text)
