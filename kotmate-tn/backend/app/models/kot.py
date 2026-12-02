import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import KOT_TICKET_STATUSES
from app.db.base import Base
from app.db.mixins import TimestampMixin, UUIDPKMixin, tenant_composite_index, tenant_id_column


class KotTicket(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "kot_tickets"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    order_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), ForeignKey("orders.id"), nullable=False)
    ticket_number: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new")
    # Set only by Guided POS's combined "KOT + Bill" route for non-seating orders
    # (order_service is never involved — see kot_and_bill_service.py). Lets
    # list_active_tickets keep this ticket visible past the moment its order flips to
    # "billed", which every other ticket's visibility already keys off — a takeaway
    # order is billed the instant it's fired to the kitchen, but the kitchen still needs
    # to see the ticket until it's actually ready.
    order_billed_via_kot: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Set once a screen has claimed this ticket for printing from its own browser (the
    # Bluetooth/USB/RawBT kitchen printer case). Only the first claim gets the print job, so
    # several open screens at one location never print the same ticket twice.
    print_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        tenant_composite_index("kot_tickets"),
        Index("uq_kot_tickets_tenant_id_ticket_number", "tenant_id", "ticket_number", unique=True),
        # list_active_tickets and every ticket-vs-order lookup filters by order_id alone
        # (perf fix, 2026-12).
        Index("ix_kot_tickets_order_id", "order_id"),
        CheckConstraint(
            f"status IN ({', '.join(repr(s) for s in KOT_TICKET_STATUSES)})",
            name="ck_kot_tickets_status_valid",
        ),
    )


class KotTicketItem(UUIDPKMixin, TimestampMixin, Base):
    """Links a KOT ticket to the specific order_items it fired — supports repeat-KOT for
    add-on items ordered after the first ticket (Phase 08).
    """

    __tablename__ = "kot_ticket_items"

    tenant_id: Mapped[uuid.UUID] = tenant_id_column()
    kot_ticket_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("kot_tickets.id"), nullable=False
    )
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("order_items.id"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        tenant_composite_index("kot_ticket_items"),
        # Every ticket's item list is looked up by kot_ticket_id alone (perf fix, 2026-12).
        Index("ix_kot_ticket_items_kot_ticket_id", "kot_ticket_id"),
    )
