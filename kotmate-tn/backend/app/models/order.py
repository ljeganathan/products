import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ORDER_STATUSES
from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPKMixin, tenant_composite_index, tenant_id_column


class Order(UUIDPKMixin, TimestampMixin, Base):
    """The server-persisted "cart" (CLAUDE.md §11) — `open -> held -> billed`.
    `table_id` is nullable (null for non-seating sections like Takeaway/Online Delivery);
    `section_id` is always set since it drives item price resolution (Phase 07).
    """

    __tablename__ = "orders"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    location_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("tenant_locations.id"), nullable=False
    )
    table_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), ForeignKey("tables.id"))
    section_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("seating_sections.id"), nullable=False
    )
    waiter_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), ForeignKey("waiters.id"))
    # Cashier-of-record — whichever pos_user is logged in and rang up the order (CLAUDE.md §11).
    pos_user_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    hold_label: Mapped[str | None] = mapped_column(String(100))
    # Distinguishes concurrent parties at the same physical table (Phase 19, POS-22) —
    # e.g. "Party 1"/"Party 2" — so each gets its own independent order/KOT/bill. NULL
    # (the default, single-party path) is unconstrained; a partial unique index (see the
    # migration) only blocks two *open* orders from claiming the same label on the same
    # table. `hold_label` above is a free-text note for the Recall search, a different
    # concept from this table-scoped identity.
    party_label: Mapped[str | None] = mapped_column(String(30))
    # Which client actually created this order — "staff" (the default, every order
    # before this column existed), "guest" (Phase 25 QR self-order), or "kiosk" (a
    # Kiosk-role login's unattended ordering screen). Purely a display concern (the
    # "📱 Self-order"/"🖥️ Kiosk" badge on KOT Tickets/Kitchen Display) — the order is
    # otherwise completely ordinary, billed/KOT'd through the exact same paths as a
    # staff-placed one.
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="staff")

    __table_args__ = (
        tenant_composite_index("orders"),
        Index("ix_orders_tenant_id_status", "tenant_id", "status"),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in ORDER_STATUSES)})", name="ck_orders_status_valid"
        ),
        CheckConstraint("source IN ('staff', 'guest', 'kiosk')", name="ck_orders_source_valid"),
        # Two open parties can't claim the same label at the same table; unconstrained
        # once status leaves 'open' (a billed/held order shouldn't block reusing a label)
        # or when table_id/party_label is NULL (non-seating sections, single-party default).
        Index(
            "uq_orders_open_table_party",
            "tenant_id",
            "table_id",
            "party_label",
            unique=True,
            postgresql_where=text("status = 'open' AND table_id IS NOT NULL AND party_label IS NOT NULL"),
        ),
    )


class OrderItem(UUIDPKMixin, TimestampMixin, Base):
    """`unit_price` is snapshotted at add-time from the section-resolved price so later
    item/section-price master edits never retroactively change an open/held order (Phase 07).
    """

    __tablename__ = "order_items"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    order_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("items.id"), nullable=False)
    unit_price: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    notes: Mapped[str | None] = mapped_column(String(300))
    is_kot_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Explicit cart position, assigned once at insert (order_service.py's create_order/
    # apply_line_changes) and never touched again — the only reliable way to keep cart
    # line order stable: `created_at` alone ties for every line inserted in the same
    # multi-row INSERT statement (the common case, one row per item added at order-
    # create time), and an UPDATE to any other column gives a row a new physical tuple
    # version, so an unordered/id-ordered scan can silently reshuffle visible line order
    # on an unrelated edit (production feedback — a quantity change was reordering the
    # cart). A new line always gets max(existing line_no)+1, so it's appended after
    # everything already in the cart rather than interleaved.
    line_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        tenant_composite_index("order_items"),
        # Every line lookup filters by order_id alone (RLS already scopes the parent
        # order to the right tenant) — without this, it's an unindexed scan that gets
        # slower as the table grows (perf fix, 2026-12).
        Index("ix_order_items_order_id", "order_id"),
        CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
    )
