import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import BILL_STATUSES, PAYMENT_METHODS
from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPKMixin, tenant_composite_index, tenant_id_column


class Bill(UUIDPKMixin, TimestampMixin, Base):
    """A finalized order (Phase 09). `table_id`/`section_id`/waiter/cashier are snapshotted
    at bill time (not just referenced) so reprints stay correct even if the table/waiter
    master data changes later. CGST/SGST are always two distinct amount columns
    (CLAUDE.md §9) and `round_off_amount` is the explicit, signed rounding delta shown on
    print rather than silently absorbed.
    """

    __tablename__ = "bills"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    location_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("tenant_locations.id"), nullable=False
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("orders.id"), nullable=False, unique=True
    )
    bill_number: Mapped[str] = mapped_column(String(30), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), ForeignKey("tables.id"))
    section_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("seating_sections.id"), nullable=False
    )
    waiter_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), ForeignKey("waiters.id"))
    # Which customer/party slot at the table this bill belongs to (Phase 21) — same
    # snapshot treatment as table_id/section_id/waiter_id, copied from the order at
    # finalize time so a reprint always matches what was true when the bill was cut.
    party_label: Mapped[str | None] = mapped_column(String(30))
    pos_user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    subtotal: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    discount_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0)
    cgst_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0)
    sgst_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0)
    round_off_amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=0)
    grand_total: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    waiter_incentive_amount: Mapped[float | None] = mapped_column(Numeric(10, 2))
    cashier_incentive_amount: Mapped[float | None] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="finalized")
    # Human-readable summary of which discount rule(s) auto-applied and how much each
    # contributed (e.g. "Festival Offer (10%): -₹45.00; Coupon WELCOME10: -₹15.00") —
    # computed once at finalize time and never recomputed, so a reprint always shows the
    # same breakdown even if the underlying DiscountRule is edited/deactivated later.
    discount_note: Mapped[str | None] = mapped_column(Text)
    # Optional customer identity captured on a bill (Phase 27) — staff can type these
    # into any bill's Finalize screen, or they're auto-filled from the order's
    # `guest_sessions` row when it came through QR self-order (which requires both
    # fields up front, see guest_service.py). Printed on the bill when present. Phone is
    # stored as free-text here (a staff-entered landline is fine) — deliberately the
    # same column the QR flow's strictly-normalized 10-digit mobile number lands in too,
    # so a future customer-loyalty feature has one consistent key to join bills on
    # without a schema change.
    customer_name: Mapped[str | None] = mapped_column(String(100))
    customer_phone: Mapped[str | None] = mapped_column(String(20))

    __table_args__ = (
        tenant_composite_index("bills"),
        Index("uq_bills_tenant_id_bill_number", "tenant_id", "bill_number", unique=True),
        # Added by the perf_top_sellers_index migration (item_service.list_top_sellers'
        # `Bill.created_at >= cutoff` filter) — declared here too so this model reflects
        # the DB and autogenerate never proposes dropping it.
        Index("ix_bills_tenant_id_created_at", "tenant_id", "created_at"),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in BILL_STATUSES)})", name="ck_bills_status_valid"
        ),
    )


class BillItem(UUIDPKMixin, TimestampMixin, Base):
    """Name is snapshotted (`name_en_snapshot`/`name_ta_snapshot`) since item master data
    can be renamed later but a finalized bill must stay immutable.
    """

    __tablename__ = "bill_items"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    bill_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("bills.id"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("items.id"), nullable=False)
    name_en_snapshot: Mapped[str] = mapped_column(String(150), nullable=False)
    name_ta_snapshot: Mapped[str | None] = mapped_column(String(150))
    unit_price: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)

    __table_args__ = (
        tenant_composite_index("bill_items"),
        # Every bill's item list is looked up by bill_id alone (perf fix, 2026-12 — see
        # order_items.order_id's index for the same reasoning).
        Index("ix_bill_items_bill_id", "bill_id"),
    )


class BillDiscount(UUIDPKMixin, TimestampMixin, Base):
    """One row per discount rule that contributed to a bill (Phase 27) — the queryable
    counterpart to `Bill.discount_note`'s free-text summary, so the Discount Summary/
    Detail reports can group and sum by rule name without parsing that string. A bill
    with two stacked discounts (e.g. an item-level rule plus a coupon) gets two rows
    here, one per rule, each with its own contributed amount — `Bill.discount_amount`
    stays their sum, unchanged.

    `discount_rule_id` is nullable and `rule_name_snapshot`/`rule_type_snapshot` are
    captured at finalize time, same immutable-reprint precedent as `BillItem`'s own
    name snapshots — a renamed or later-deleted `DiscountRule` never changes how a past
    bill reports.
    """

    __tablename__ = "bill_discounts"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    bill_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("bills.id"), nullable=False)
    discount_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("discount_rules.id")
    )
    rule_name_snapshot: Mapped[str] = mapped_column(String(100), nullable=False)
    rule_type_snapshot: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)

    __table_args__ = (tenant_composite_index("bill_discounts"),)


class Payment(UUIDPKMixin, TimestampMixin, Base):
    """Split payment lines — CLAUDE.md §9 orders methods UPI, then Cash, then Card."""

    __tablename__ = "payments"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    bill_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("bills.id"), nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    # Gateway payment id (e.g. Razorpay "pay_...") when this line was paid online through
    # a self-order — for reconciliation against the gateway's own reports (Phase 28).
    reference: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        tenant_composite_index("payments"),
        # Every bill's payment lines are looked up by bill_id alone (perf fix, 2026-12).
        Index("ix_payments_bill_id", "bill_id"),
        CheckConstraint(
            f"method IN ({', '.join(repr(m) for m in PAYMENT_METHODS)})", name="ck_payments_method_valid"
        ),
    )
