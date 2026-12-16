"""Phase 6: goals, allocation buckets, policies, split rules, append-only allocation history.
Invariant per holding: holdings.units = sum(goal_allocations) + general - pending (see domain/allocation)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

UNITS = Numeric(20, 6)
MONEY = Numeric(18, 2)
RATE = Numeric(9, 6)


def _fk(target: str, ondelete: str = "RESTRICT", **kw: Any):
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), **kw)


class AllocationPolicy(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "allocation_policies"
    __table_args__ = (
        UniqueConstraint(
            "family_id", "name", "version", name="uq_allocation_policies_name_version"
        ),
        CheckConstraint(
            "rule IN ('PROPORTIONAL','GENERAL_FIRST_THEN_PENDING','ASK','NAMED_GOAL_ORDER')",
            name="rule_valid",
        ),
        Index(
            "uq_allocation_policies_default",
            "family_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )
    family_id: Mapped[uuid.UUID] = _fk("families.id", nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, server_default="1", nullable=False)
    rule: Mapped[str] = mapped_column(String(30), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_by: Mapped[uuid.UUID | None] = _fk("users.id", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class InvestmentGoal(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "investment_goals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_member_id", "family_id"], ["family_members.id", "family_members.family_id"],
            name="fk_investment_goals_owner_family",
        ),
        CheckConstraint(
            "category IN ('EDUCATION','RETIREMENT','HOME','MARRIAGE','EMERGENCY','OTHER')", name="category_valid"
        ),
        CheckConstraint("status IN ('ACTIVE','ACHIEVED','ARCHIVED')", name="status_valid"),
        CheckConstraint("kind IN ('TARGET','OPEN')", name="kind_valid"),
        Index("ix_investment_goals_owner_member_id", "owner_member_id"),
        UniqueConstraint("id", "family_id", name="uq_investment_goals_id_family"),
    )  # fmt: skip
    family_id: Mapped[uuid.UUID] = _fk("families.id", nullable=False, index=True)
    owner_member_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(12), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, server_default="3", nullable=False)
    status: Mapped[str] = mapped_column(String(10), server_default="ACTIVE", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    # TARGET = amount by a date; OPEN = a purpose bucket with no end date (amount optional)
    kind: Mapped[str] = mapped_column(String(6), server_default="TARGET", nullable=False)
    planned_mix: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB
    )  # asset class -> percent, sums to 100


class GoalMember(Base):
    __tablename__ = "goal_members"
    __table_args__ = (
        CheckConstraint("role IN ('OWNER','BENEFICIARY','CONTRIBUTOR')", name="role_valid"),
    )
    goal_id: Mapped[uuid.UUID] = _fk("investment_goals.id", primary_key=True)
    member_id: Mapped[uuid.UUID] = _fk("family_members.id", primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(12), nullable=False)


class GoalTarget(UUIDPrimaryKeyMixin, Base):
    """Versioned: editing a goal's target inserts a new row and supersedes the old one."""

    __tablename__ = "goal_targets"
    __table_args__ = (
        CheckConstraint("target_amount_today > 0", name="amount_positive"),
        CheckConstraint("planned_monthly_sip IS NULL OR planned_monthly_sip >= 0", name="sip_non_negative"),
        CheckConstraint("target_date > effective_from", name="date_after_effective"),
        CheckConstraint("inflation_mode IN ('FIXED','INFLATION_ADJUSTED')", name="inflation_mode_valid"),
        CheckConstraint(
            "inflation_rate BETWEEN -0.5 AND 1 AND "
            "(expected_return_conservative IS NULL OR expected_return_conservative BETWEEN -0.5 AND 1) AND "
            "(expected_return_base IS NULL OR expected_return_base BETWEEN -0.5 AND 1) AND "
            "(expected_return_optimistic IS NULL OR expected_return_optimistic BETWEEN -0.5 AND 1)",
            name="rates_in_range",
        ),
        Index("uq_goal_targets_current", "goal_id", unique=True, postgresql_where=text("superseded_at IS NULL")),
    )  # fmt: skip
    goal_id: Mapped[uuid.UUID] = _fk("investment_goals.id", nullable=False, index=True)
    target_amount_today: Mapped[Decimal | None] = mapped_column(MONEY)
    target_date: Mapped[date | None] = mapped_column(Date)
    inflation_mode: Mapped[str] = mapped_column(
        String(20), server_default="INFLATION_ADJUSTED", nullable=False
    )
    inflation_rate: Mapped[Decimal] = mapped_column(RATE, server_default="0.06", nullable=False)
    expected_return_conservative: Mapped[Decimal | None] = mapped_column(RATE)
    expected_return_base: Mapped[Decimal | None] = mapped_column(RATE)
    expected_return_optimistic: Mapped[Decimal | None] = mapped_column(RATE)
    sip_step_up_pct: Mapped[Decimal | None] = mapped_column(RATE)
    planned_monthly_sip: Mapped[Decimal | None] = mapped_column(
        MONEY
    )  # what the family plans to put in each month
    effective_from: Mapped[date] = mapped_column(
        Date, server_default=func.current_date(), nullable=False
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GoalAllocation(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "goal_allocations"
    __table_args__ = (
        UniqueConstraint("goal_id", "holding_id", name="uq_goal_allocations_goal_holding"),
        CheckConstraint("units > 0", name="units_positive"),
    )
    goal_id: Mapped[uuid.UUID] = _fk("investment_goals.id", nullable=False)
    holding_id: Mapped[uuid.UUID] = _fk("holdings.id", nullable=False, index=True)
    units: Mapped[Decimal] = mapped_column(UNITS, nullable=False)


class GeneralAllocation(Base):
    __tablename__ = "general_allocations"
    __table_args__ = (CheckConstraint("units >= 0", name="units_non_negative"),)
    holding_id: Mapped[uuid.UUID] = _fk("holdings.id", primary_key=True)
    units: Mapped[Decimal] = mapped_column(UNITS, server_default="0", nullable=False)


class AllocationPending(Base):
    """Unresolved debit: units goals still hold on paper but which left the holding (see domain/allocation)."""

    __tablename__ = "allocation_pending"
    __table_args__ = (CheckConstraint("units > 0", name="units_positive"),)
    holding_id: Mapped[uuid.UUID] = _fk("holdings.id", primary_key=True)
    units: Mapped[Decimal] = mapped_column(UNITS, nullable=False)
    caused_by_txn_id: Mapped[uuid.UUID | None] = _fk("transactions.id", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class HoldingSplitRule(UUIDPrimaryKeyMixin, Base):
    """Target % applied to NEW units only. Active rows (superseded_at IS NULL) of a holding form its rule set."""

    __tablename__ = "holding_split_rules"
    __table_args__ = (
        CheckConstraint("bucket_type IN ('GOAL','GENERAL')", name="bucket_valid"),
        CheckConstraint("percent > 0 AND percent <= 100", name="percent_range"),
        CheckConstraint(
            "(bucket_type = 'GOAL') = (goal_id IS NOT NULL)", name="goal_matches_bucket"
        ),
    )
    holding_id: Mapped[uuid.UUID] = _fk("holdings.id", nullable=False, index=True)
    bucket_type: Mapped[str] = mapped_column(String(8), nullable=False)
    goal_id: Mapped[uuid.UUID | None] = _fk("investment_goals.id", index=True)
    percent: Mapped[Decimal] = mapped_column(RATE, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GoalAllocationHistory(Base):
    """Append-only (DB trigger). `seq` gives a total order; a REVERSAL row points at the event it undoes."""

    __tablename__ = "goal_allocation_history"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('BASELINE','ALLOCATE','TRANSFER','RELEASE','RESPLIT','AUTO_ON_PURCHASE',"
            "'AUTO_ON_REDEMPTION','PENDING_CREATED','PENDING_RESOLVED','REVERSAL')",
            name="event_valid",
        ),
        CheckConstraint("units > 0", name="units_positive"),
        CheckConstraint(
            "from_bucket_type IS NULL OR from_bucket_type IN ('GOAL','GENERAL','PENDING')", name="from_valid"
        ),
        CheckConstraint("to_bucket_type IS NULL OR to_bucket_type IN ('GOAL','GENERAL','PENDING')", name="to_valid"),
        Index("ix_goal_allocation_history_holding_seq", "holding_id", "seq"),
        Index("ix_goal_allocation_history_to_goal", "to_goal_id", "seq"),
        Index("ix_goal_allocation_history_from_goal", "from_goal_id", "seq"),
    )  # fmt: skip
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), server_default=func.gen_random_uuid(), unique=True, nullable=False
    )
    holding_id: Mapped[uuid.UUID] = _fk("holdings.id", nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    from_bucket_type: Mapped[str | None] = mapped_column(String(8))
    from_goal_id: Mapped[uuid.UUID | None] = _fk("investment_goals.id")
    to_bucket_type: Mapped[str | None] = mapped_column(String(8))
    to_goal_id: Mapped[uuid.UUID | None] = _fk("investment_goals.id")
    units: Mapped[Decimal] = mapped_column(UNITS, nullable=False)
    policy_id: Mapped[uuid.UUID | None] = _fk("allocation_policies.id", index=True)
    policy_version: Mapped[int | None] = mapped_column(Integer)
    caused_by_txn_id: Mapped[uuid.UUID | None] = _fk("transactions.id", index=True)
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    actor_user_id: Mapped[uuid.UUID | None] = _fk("users.id", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class GoalContribution(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "goal_contributions"
    __table_args__ = (
        CheckConstraint("kind IN ('PLANNED','ACTUAL')", name="kind_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )
    goal_id: Mapped[uuid.UUID] = _fk("investment_goals.id", nullable=False, index=True)
    member_id: Mapped[uuid.UUID | None] = _fk("family_members.id", index=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    contribution_date: Mapped[date] = mapped_column(Date, nullable=False)
    txn_id: Mapped[uuid.UUID | None] = _fk("transactions.id", index=True)
    note: Mapped[str | None] = mapped_column(Text)
