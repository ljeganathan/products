"""Perf: index the never-indexed FK join columns, replace the COUNT(*)-based
bill/ticket numbering with a maintained per-tenant counter.

Revision ID: 01d8cefb6b21
Revises: a3c7f8e21b06
Create Date: 2026-12-02 00:00:00.000000

Production diagnosis (billing-screen slowness, 2026-12): `order_items.order_id`,
`bill_items.bill_id`, `payments.bill_id`, `kot_tickets.order_id`, and
`kot_ticket_items.kot_ticket_id` have never had an index in any prior migration,
despite being the join column on nearly every order/bill/KOT lookup — those scans
get slower as the tables grow (order_items/bill_items are already ~80k rows).
Separately, `bill_service._next_bill_number`/`kot_service._next_ticket_number` ran
`SELECT count(*) FROM bills/kot_tickets WHERE tenant_id=:tid` on every single bill
finalize/KOT send — a cost that gets a little worse every day as a tenant's
lifetime history grows, on the single most frequent billing action there is. Both
are addressed here: new indexes, plus a `tenants.next_bill_number`/
`next_ticket_number` counter backfilled from each tenant's current count, which
the service layer now increments atomically instead of recounting history (this
also closes a latent race: two concurrent finalizes could previously read the same
count and collide on the unique `(tenant_id, bill_number)` index).
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "01d8cefb6b21"
down_revision: Union[str, None] = "a3c7f8e21b06"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_index("ix_bill_items_bill_id", "bill_items", ["bill_id"])
    op.create_index("ix_payments_bill_id", "payments", ["bill_id"])
    op.create_index("ix_kot_tickets_order_id", "kot_tickets", ["order_id"])
    op.create_index("ix_kot_ticket_items_kot_ticket_id", "kot_ticket_items", ["kot_ticket_id"])

    op.add_column(
        "tenants",
        sa.Column("next_bill_number", sa.Integer(), nullable=True, server_default="1"),
    )
    op.add_column(
        "tenants",
        sa.Column("next_ticket_number", sa.Integer(), nullable=True, server_default="1"),
    )
    # Backfill so numbering continues exactly where each tenant's existing
    # COUNT(*)-based scheme left off — no visible jump/gap for any tenant.
    op.execute(
        "UPDATE tenants t SET next_bill_number = "
        "(SELECT COUNT(*) FROM bills b WHERE b.tenant_id = t.id) + 1"
    )
    op.execute(
        "UPDATE tenants t SET next_ticket_number = "
        "(SELECT COUNT(*) FROM kot_tickets k WHERE k.tenant_id = t.id) + 1"
    )
    op.alter_column("tenants", "next_bill_number", nullable=False)
    op.alter_column("tenants", "next_ticket_number", nullable=False)


def downgrade() -> None:
    op.drop_column("tenants", "next_ticket_number")
    op.drop_column("tenants", "next_bill_number")
    op.drop_index("ix_kot_ticket_items_kot_ticket_id", table_name="kot_ticket_items")
    op.drop_index("ix_kot_tickets_order_id", table_name="kot_tickets")
    op.drop_index("ix_payments_bill_id", table_name="payments")
    op.drop_index("ix_bill_items_bill_id", table_name="bill_items")
    op.drop_index("ix_order_items_order_id", table_name="order_items")
