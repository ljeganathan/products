"""Phase 7: fixed deposits tracked by hand, and immutable snapshots of goal projections."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

MONEY = Numeric(18, 2)
RATE = Numeric(9, 6)


class FixedDeposit(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A bank FD entered by the user. No account or receipt number is stored. Cumulative (interest
    compounds into the maturity amount); value between start and maturity is an accrual estimate."""

    __tablename__ = "fixed_deposits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"], ["family_members.id", "family_members.family_id"],
            name="fk_fixed_deposits_member_family",
        ),
        ForeignKeyConstraint(
            ["goal_id", "family_id"], ["investment_goals.id", "investment_goals.family_id"],
            name="fk_fixed_deposits_goal_family",
        ),
        CheckConstraint("principal > 0", name="principal_positive"),
        CheckConstraint("interest_rate >= 0 AND interest_rate <= 1", name="rate_in_range"),
        CheckConstraint("maturity_date > start_date", name="dates_ordered"),
        CheckConstraint("compounding IN ('monthly','quarterly','half_yearly','annual')", name="compounding_valid"),
        CheckConstraint("status IN ('ACTIVE','CLOSED')", name="status_valid"),
        CheckConstraint("maturity_amount IS NULL OR maturity_amount >= principal", name="maturity_not_below_principal"),
        Index("ix_fixed_deposits_member_id", "member_id"),
        Index("ix_fixed_deposits_goal_id", "goal_id"),
        CheckConstraint("source IN ('MANUAL','IMPORT')", name="source_valid"),
        Index(
            "uq_fixed_deposits_import_key", "family_id", "import_key", unique=True,
            postgresql_where=text("import_key IS NOT NULL"),
        ),
    )  # fmt: skip
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("families.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    goal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    bank: Mapped[str] = mapped_column(String(80), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80))
    principal: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    interest_rate: Mapped[Decimal] = mapped_column(
        RATE, nullable=False
    )  # nominal annual, 0.0715 = 7.15%
    compounding: Mapped[str] = mapped_column(String(12), server_default="quarterly", nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    maturity_date: Mapped[date] = mapped_column(Date, nullable=False)
    maturity_amount: Mapped[Decimal | None] = mapped_column(
        MONEY
    )  # as printed by the bank, optional
    status: Mapped[str] = mapped_column(String(8), server_default="ACTIVE", nullable=False)
    closed_on: Mapped[date | None] = mapped_column(Date)
    closed_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    notes: Mapped[str | None] = mapped_column(Text)
    # Bank-file import. The account number itself is never stored: only its last 4 digits (to recognise
    # the deposit on screen) and a keyed hash (to recognise the same deposit in the next file).
    source: Mapped[str] = mapped_column(String(8), server_default="MANUAL", nullable=False)
    account_last4: Mapped[str | None] = mapped_column(String(4))
    import_key: Mapped[str | None] = mapped_column(String(64))


class GoalProjection(UUIDPrimaryKeyMixin, Base):
    """Immutable: one row per goal, scenario and save. A history of estimates, never rewritten."""

    __tablename__ = "goal_projections"
    __table_args__ = (
        CheckConstraint("scenario IN ('CONSERVATIVE','BASE','OPTIMISTIC')", name="scenario_valid"),
        Index("ix_goal_projections_goal_as_of", "goal_id", "as_of"),
    )  # fmt: skip
    goal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("investment_goals.id", ondelete="RESTRICT"), nullable=False
    )
    goal_target_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("goal_targets.id", ondelete="RESTRICT"), index=True
    )
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    scenario: Mapped[str] = mapped_column(String(12), nullable=False)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    allocated_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    future_target: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    projected_corpus: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    wealth_gap: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    required_sip: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    extra_monthly: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    engine_version: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TaxRule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A capital-gains rule the family entered. Nothing is seeded: tax rules change, so the numbers
    come from the owner (checked against the law in force), each with the date it took effect."""

    __tablename__ = "tax_rules"
    __table_args__ = (
        CheckConstraint(
            "asset_class IN ('EQUITY','DEBT','HYBRID','GOLD','OTHER')", name="asset_class_valid"
        ),
        CheckConstraint("long_term_months BETWEEN 0 AND 120", name="months_valid"),
        CheckConstraint(
            "(stcg_rate IS NULL OR stcg_rate BETWEEN 0 AND 1) AND (ltcg_rate IS NULL OR ltcg_rate BETWEEN 0 AND 1)",
            name="rates_valid",
        ),
        Index("uq_tax_rule_effective", "family_id", "asset_class", "effective_from", unique=True),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("families.id", ondelete="CASCADE"), nullable=False
    )
    asset_class: Mapped[str] = mapped_column(String(10), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    long_term_months: Mapped[int] = mapped_column(nullable=False)
    stcg_rate: Mapped[Decimal | None] = mapped_column(RATE)
    ltcg_rate: Mapped[Decimal | None] = mapped_column(RATE)
    ltcg_exempt_per_fy: Mapped[Decimal | None] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(Text)
