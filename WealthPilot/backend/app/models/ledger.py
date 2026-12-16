"""Phase 3 tables: reference data, folios/holdings, transaction ledger, imports, reconciliation.
See docs/phase1/04-database-design.md. Money NUMERIC(18,2), units NUMERIC(20,6), NAV NUMERIC(18,6)."""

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
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

MONEY = Numeric(18, 2)
UNITS = Numeric(20, 6)
NAV = Numeric(18, 6)

TXN_TYPES = (
    "PURCHASE", "SIP_PURCHASE", "REDEMPTION", "SWITCH_IN", "SWITCH_OUT", "DIVIDEND_PAYOUT",
    "DIVIDEND_REINVEST", "BONUS", "STP_IN", "STP_OUT", "SWP", "TRANSFER_IN", "TRANSFER_OUT",
    "CHARGE", "NON_FINANCIAL", "OTHER",
)  # fmt: skip


def _fk(col: str, target: str, ondelete: str = "RESTRICT", **kw: Any):
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), **kw)


# --------------------------------------------------------------------------- reference data
class InvestmentSource(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "investment_sources"
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    parser_version: Mapped[str | None] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)


class Platform(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "platforms"
    __table_args__ = (
        CheckConstraint("kind IN ('DISTRIBUTOR','DIRECT','OTHER')", name="kind_valid"),
    )
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)


class PlatformArn(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "platform_arns"
    platform_id: Mapped[uuid.UUID] = _fk("platform_id", "platforms.id", nullable=False, index=True)
    arn: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)


class Amc(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "amcs"
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    # AMFI history portal's numeric fund-house id (discovered lazily; see services/nav_service.py)
    amfi_portal_id: Mapped[int | None] = mapped_column(Integer)


class MutualFundScheme(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "mutual_fund_schemes"
    __table_args__ = (
        CheckConstraint("plan IN ('DIRECT','REGULAR','UNKNOWN')", name="plan_valid"),
        CheckConstraint("option IN ('GROWTH','IDCW','OTHER','UNKNOWN')", name="option_valid"),
        CheckConstraint(
            "asset_class IN ('EQUITY','DEBT','HYBRID','GOLD','OTHER')", name="asset_class_valid"
        ),
    )
    amc_id: Mapped[uuid.UUID] = _fk("amc_id", "amcs.id", nullable=False, index=True)
    amfi_code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)  # base name as published
    display_name: Mapped[str] = mapped_column(String(400), nullable=False)
    plan: Mapped[str] = mapped_column(String(10), nullable=False)
    option: Mapped[str] = mapped_column(String(10), nullable=False)
    isin_growth: Mapped[str | None] = mapped_column(String(12), index=True)  # payout/growth ISIN
    isin_reinvest: Mapped[str | None] = mapped_column(String(12), index=True)
    amfi_category: Mapped[str | None] = mapped_column(String(200))
    asset_class: Mapped[str] = mapped_column(String(10), server_default="OTHER", nullable=False)
    # latest published NAV, kept ONLY as matching evidence; NAV history is Phase 4
    latest_nav: Mapped[Decimal | None] = mapped_column(NAV)
    latest_nav_date: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)


class SchemeAlias(UUIDPrimaryKeyMixin, Base):
    """CAS scheme name -> scheme. Only user-confirmed aliases are authoritative."""

    __tablename__ = "scheme_aliases"
    scheme_id: Mapped[uuid.UUID] = _fk(
        "scheme_id", "mutual_fund_schemes.id", nullable=False, index=True
    )
    alias_normalised: Mapped[str] = mapped_column(String(400), unique=True, nullable=False)
    alias_raw: Mapped[str] = mapped_column(String(400), nullable=False)
    source_id: Mapped[uuid.UUID | None] = _fk("source_id", "investment_sources.id", index=True)
    confirmed_by_user: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false"), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClassificationRule(UUIDPrimaryKeyMixin, Base):
    """Data-driven description -> canonical transaction type (first match by priority wins)."""

    __tablename__ = "classification_rules"
    __table_args__ = (
        CheckConstraint(
            "txn_type IN (" + ",".join(f"'{t}'" for t in TXN_TYPES) + ")", name="txn_type_valid"
        ),
    )
    source_id: Mapped[uuid.UUID] = _fk(
        "source_id", "investment_sources.id", nullable=False, index=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    regex: Mapped[str] = mapped_column(String(300), nullable=False)
    txn_type: Mapped[str] = mapped_column(String(20), nullable=False)
    is_cash_flow: Mapped[bool] = mapped_column(Boolean, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"), nullable=False)


# --------------------------------------------------------------------------- folios / holdings
class Folio(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "folios"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"],
            ["family_members.id", "family_members.family_id"],
            name="fk_folios_member_family",
        ),
        UniqueConstraint("member_id", "amc_id", "folio_hash", name="uq_folios_member_amc_folio"),
        UniqueConstraint("id", "member_id", name="uq_folios_id_member"),
        CheckConstraint("octet_length(folio_enc) >= 29", name="folio_enc_not_plaintext"),
        Index("ix_folios_member_id", "member_id"),
        Index("ix_folios_family_id", "family_id"),
        Index("ix_folios_folio_hash", "folio_hash"),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amc_id: Mapped[uuid.UUID] = _fk("amc_id", "amcs.id", nullable=False, index=True)
    folio_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    folio_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    folio_last4: Mapped[str] = mapped_column(String(4), nullable=False)


class Holding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A position = (folio, scheme). `units` is a cache recomputed from ACTIVE transactions."""

    __tablename__ = "holdings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"],
            ["family_members.id", "family_members.family_id"],
            name="fk_holdings_member_family",
        ),
        UniqueConstraint("folio_id", "scheme_id", name="uq_holdings_folio_scheme"),
        CheckConstraint("units >= 0", name="units_non_negative"),
        CheckConstraint("status IN ('ACTIVE','EXITED')", name="status_valid"),
        CheckConstraint(
            "platform_source IN ('USER','SUGGESTED_ARN','UNSET')", name="platform_source_valid"
        ),
        Index("ix_holdings_member_id", "member_id"),
        Index("ix_holdings_family_active", "family_id", postgresql_where=text("status = 'ACTIVE'")),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    folio_id: Mapped[uuid.UUID] = _fk("folio_id", "folios.id", nullable=False, index=True)
    scheme_id: Mapped[uuid.UUID] = _fk(
        "scheme_id", "mutual_fund_schemes.id", nullable=False, index=True
    )
    units: Mapped[Decimal] = mapped_column(UNITS, server_default=text("0"), nullable=False)
    first_txn_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), server_default="ACTIVE", nullable=False)
    platform_id: Mapped[uuid.UUID | None] = _fk(
        "platform_id", "platforms.id", ondelete="SET NULL", index=True
    )
    platform_source: Mapped[str] = mapped_column(String(15), server_default="UNSET", nullable=False)


# --------------------------------------------------------------------------- imports
class ImportBatch(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"],
            ["family_members.id", "family_members.family_id"],
            name="fk_import_batches_member_family",
        ),
        CheckConstraint(
            "status IN ('UPLOADED','PREVIEWED','CONFIRMED','FAILED','ROLLED_BACK')",
            name="status_valid",
        ),
        CheckConstraint(
            "(status = 'ROLLED_BACK') = (rolled_back_at IS NOT NULL)", name="rollback_ts"
        ),
        Index("ix_import_batches_family_id", "family_id", "uploaded_at"),
        Index("ix_import_batches_member_id", "member_id"),
        Index("ix_import_batches_file_sha256", "file_sha256"),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    member_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_id: Mapped[uuid.UUID] = _fk(
        "source_id", "investment_sources.id", nullable=False, index=True
    )
    file_name: Mapped[str] = mapped_column(String(300), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by: Mapped[uuid.UUID | None] = _fk(
        "uploaded_by", "users.id", ondelete="SET NULL", index=True
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rollback_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), server_default="UPLOADED", nullable=False)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    parser_version: Mapped[str] = mapped_column(String(20), nullable=False)
    # header facts that are safe to keep: PAN is stored only as blind index + last 4 + masked text
    pan_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    pan_enc: Mapped[bytes | None] = mapped_column(
        LargeBinary
    )  # AES-GCM; used only to create a member
    pan_masked: Mapped[str | None] = mapped_column(String(12))
    header_name: Mapped[str | None] = mapped_column(String(200))
    header_totals: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    resolutions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    error: Mapped[str | None] = mapped_column(Text)


class ImportRow(UUIDPrimaryKeyMixin, Base):
    """Every source row is stored, whatever its status. `raw` has folio/F.No masked;
    the unmasked values live encrypted in `secret_enc`."""

    __tablename__ = "import_rows"
    __table_args__ = (
        CheckConstraint("row_kind IN ('HOLDING','TRANSACTION')", name="row_kind_valid"),
        CheckConstraint(
            "status IN ('NEW','DUPLICATE','SOFT_DUPLICATE','ERROR','NON_FINANCIAL',"
            "'NEEDS_RESOLUTION','SKIPPED_BY_USER')",
            name="status_valid",
        ),
        Index("ix_import_rows_batch_row", "batch_id", "row_kind", "row_number"),
        Index("ix_import_rows_batch_status", "batch_id", "status"),
    )
    batch_id: Mapped[uuid.UUID] = _fk(
        "batch_id", "import_batches.id", ondelete="CASCADE", nullable=False
    )
    sheet: Mapped[str] = mapped_column(String(100), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    row_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    normalised: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(18), server_default="NEW", nullable=False)
    issues: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), nullable=False
    )
    fingerprint: Mapped[bytes | None] = mapped_column(LargeBinary)


class CasReportedHolding(UUIDPrimaryKeyMixin, Base):
    """What the CAS says (kept apart from ledger-derived units; never edited)."""

    __tablename__ = "cas_reported_holdings"
    batch_id: Mapped[uuid.UUID] = _fk("batch_id", "import_batches.id", nullable=False, index=True)
    holding_id: Mapped[uuid.UUID | None] = _fk("holding_id", "holdings.id", index=True)
    scheme_name_raw: Mapped[str] = mapped_column(String(400), nullable=False)
    category_raw: Mapped[str | None] = mapped_column(String(60))
    units: Mapped[Decimal] = mapped_column(UNITS, nullable=False)
    invested_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    current_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    reported_returns: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    as_of_date: Mapped[date | None] = mapped_column(Date)


# --------------------------------------------------------------------------- ledger
class Transaction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "transactions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["member_id", "family_id"],
            ["family_members.id", "family_members.family_id"],
            name="fk_transactions_member_family",
        ),
        CheckConstraint(
            "txn_type IN (" + ",".join(f"'{t}'" for t in TXN_TYPES) + ")", name="txn_type_valid"
        ),
        CheckConstraint("status IN ('ACTIVE','VOIDED')", name="status_valid"),
        CheckConstraint("(status = 'VOIDED') = (voided_at IS NOT NULL)", name="void_ts"),
        CheckConstraint(
            "units = 0 OR gross_amount = 0 OR sign(units) = sign(gross_amount)",
            name="sign_consistent",
        ),
        CheckConstraint(
            "txn_type <> 'NON_FINANCIAL' OR (units = 0 AND gross_amount = 0)",
            name="non_financial_zero",
        ),
        Index("ix_transactions_holding_date", "holding_id", "txn_date", "id"),
        Index("ix_transactions_member_date", "member_id", text("txn_date DESC")),
        Index("ix_transactions_family_date", "family_id", text("txn_date DESC")),
        Index("ix_transactions_batch", "import_batch_id"),
        Index(
            "uq_transactions_member_fingerprint_active",
            "member_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index(
            "ix_transactions_sip",
            "holding_id",
            postgresql_where=text("txn_type = 'SIP_PURCHASE' AND status = 'ACTIVE'"),
        ),
    )
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    holding_id: Mapped[uuid.UUID] = _fk("holding_id", "holdings.id", nullable=False)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    settlement_date: Mapped[date | None] = mapped_column(Date)
    txn_type: Mapped[str] = mapped_column(String(20), nullable=False)
    units: Mapped[Decimal] = mapped_column(UNITS, nullable=False)
    nav: Mapped[Decimal | None] = mapped_column(NAV)
    gross_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    stamp_duty: Mapped[Decimal | None] = mapped_column(MONEY)  # NULL = unknown, not 0
    stt: Mapped[Decimal | None] = mapped_column(MONEY)
    other_charges: Mapped[Decimal | None] = mapped_column(MONEY)
    net_cash_flow: Mapped[Decimal] = mapped_column(MONEY, nullable=False)  # investor perspective
    is_cash_flow: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source_id: Mapped[uuid.UUID] = _fk(
        "source_id", "investment_sources.id", nullable=False, index=True
    )
    import_batch_id: Mapped[uuid.UUID | None] = _fk("import_batch_id", "import_batches.id")
    import_row_id: Mapped[uuid.UUID | None] = _fk("import_row_id", "import_rows.id", index=True)
    original_description: Mapped[str] = mapped_column(Text, nullable=False)  # folio digits masked
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    distributor_arn: Mapped[str | None] = mapped_column(String(20))
    fingerprint: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(8), server_default="ACTIVE", nullable=False)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by_batch_id: Mapped[uuid.UUID | None] = _fk(
        "voided_by_batch_id", "import_batches.id", index=True
    )
    void_reason: Mapped[str | None] = mapped_column(Text)


class TransactionLink(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "transaction_links"
    __table_args__ = (
        CheckConstraint("link_type IN ('SWITCH')", name="link_type_valid"),
        CheckConstraint("method IN ('AUTO','MANUAL')", name="method_valid"),
        UniqueConstraint("out_txn_id", name="uq_transaction_links_out"),
        UniqueConstraint("in_txn_id", name="uq_transaction_links_in"),
    )
    link_type: Mapped[str] = mapped_column(String(10), server_default="SWITCH", nullable=False)
    out_txn_id: Mapped[uuid.UUID] = _fk("out_txn_id", "transactions.id", nullable=False)
    in_txn_id: Mapped[uuid.UUID] = _fk("in_txn_id", "transactions.id", nullable=False, index=True)
    amount_diff: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    lag_days: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(6), server_default="AUTO", nullable=False)


# --------------------------------------------------------------------------- reconciliation
class ReconciliationRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        CheckConstraint("trigger IN ('IMPORT','MANUAL','NIGHTLY')", name="trigger_valid"),
    )
    family_id: Mapped[uuid.UUID] = _fk("family_id", "families.id", nullable=False, index=True)
    trigger: Mapped[str] = mapped_column(String(10), nullable=False)
    import_batch_id: Mapped[uuid.UUID | None] = _fk(
        "import_batch_id", "import_batches.id", index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )


class ReconciliationItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "reconciliation_items"
    __table_args__ = (
        CheckConstraint("severity IN ('INFO','WARNING','ERROR','CRITICAL')", name="severity_valid"),
        CheckConstraint("status IN ('OK','OPEN','ACK','RESOLVED')", name="status_valid"),
    )
    run_id: Mapped[uuid.UUID] = _fk(
        "run_id", "reconciliation_runs.id", ondelete="CASCADE", nullable=False, index=True
    )
    holding_id: Mapped[uuid.UUID | None] = _fk("holding_id", "holdings.id", index=True)
    check: Mapped[str] = mapped_column(String(30), nullable=False)
    label: Mapped[str | None] = mapped_column(String(400))
    expected: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    actual: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    diff: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    severity: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
