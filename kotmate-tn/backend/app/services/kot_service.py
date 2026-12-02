import asyncio
import base64
import logging
import time
import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Bill,
    GuestSession,
    HotelMaster,
    Item,
    KotTicket,
    KotTicketItem,
    Order,
    OrderItem,
    Printer,
    SeatingSection,
    Table,
    Tenant,
)
from app.printing.base import KotTicketLine, KotTicketRenderData
from app.printing.dispatcher import dispatch_kot_print
from app.printing.network_transport import send_raw_bytes_over_network
from app.schemas.kot import ActiveKotTicketItem, ActiveKotTicketResponse
from app.schemas.printing import PrintJobPayload
from app.services.item_service import LOW_STOCK_THRESHOLD
from app.services.order_service import get_order_or_404
from app.services.stock_service import is_stock_tracking_enabled, set_item_stock
from app.services.tenant_onboarding import get_active_plan

_logger = logging.getLogger("kotmate.printing")


def has_kds_feature(plan_features: dict | None) -> bool:
    """Plan-tier gate for the whole KOT screen/workflow (Pro Max only, production
    feedback round 2 — flipped from Pro+ to Pro Max only via the
    plan_features_pos_operator_kds migration). Unlike stock_management, there is no
    "always on for tiers without it" fallback — Lite/Pro never see the KOT screen or the
    "Send to KOT" action at all once this is false.
    """
    return bool((plan_features or {}).get("kds"))


@dataclass
class KotSendResult:
    ticket: KotTicket
    location_id: uuid.UUID
    table_number: str | None
    section_name_en: str
    printed: bool
    stock_messages: list[dict] = field(default_factory=list)
    # Populated only for a `usb`/`local_agent` KOT printer — see PrintJobPayload.
    print_job: PrintJobPayload | None = None
    # Set only for a `network`/`wifi` KOT printer the backend tried and failed to reach.
    print_error: str | None = None


async def _next_ticket_number(session: AsyncSession, tenant_id: uuid.UUID) -> str:
    """Atomically reserves the next number from `tenants.next_ticket_number` instead
    of `COUNT(*) FROM kot_tickets` (perf fix, 2026-12 — see `_next_bill_number`'s twin
    implementation in bill_service.py for the full reasoning).
    """
    reserved = (
        await session.execute(
            update(Tenant)
            .where(Tenant.id == tenant_id)
            .values(next_ticket_number=Tenant.next_ticket_number + 1)
            .returning(Tenant.next_ticket_number)
        )
    ).scalar_one()
    return f"T{reserved - 1}"


async def _load_section_and_table(
    session: AsyncSession, order: Order
) -> tuple[SeatingSection, Table | None]:
    section = (
        await session.execute(select(SeatingSection).where(SeatingSection.id == order.section_id))
    ).scalar_one()
    table = (
        (await session.execute(select(Table).where(Table.id == order.table_id))).scalar_one()
        if order.table_id
        else None
    )
    return section, table


# KOT printer connections the server can't reach itself — the rendered bytes go back to
# the open Kitchen Display, which pushes them to the printer (see send_kot).
HANDHELD_KOT_CONNECTIONS = ("usb", "local_agent", "bluetooth", "rawbt")


async def _find_kot_printer(
    session: AsyncSession, tenant_id: uuid.UUID, location_id: uuid.UUID
) -> Printer | None:
    return (
        await session.execute(
            select(Printer).where(
                Printer.tenant_id == tenant_id,
                Printer.location_id == location_id,
                Printer.target == "kot",
                Printer.is_active.is_(True),
            )
        )
    ).scalars().first()


async def _render_kot_content(
    session: AsyncSession,
    printer: Printer,
    order: Order,
    table: Table | None,
    section: SeatingSection,
    ticket: KotTicket,
    render_lines: list[KotTicketLine],
) -> bytes:
    hotel = (
        await session.execute(select(HotelMaster).where(HotelMaster.location_id == order.location_id))
    ).scalar_one_or_none()
    render_data = KotTicketRenderData(
        ticket_number=ticket.ticket_number,
        table_number=table.table_number if table else None,
        section_name_en=section.name_en,
        created_at=ticket.created_at,
        lines=render_lines,
        show_tamil_names=hotel.show_tamil_names if hotel else True,
        party_label=order.party_label,
        paper_width_mm=printer.paper_width_mm,
    )
    return dispatch_kot_print(printer, render_data)


def _handheld_print_job(printer: Printer, content: bytes) -> PrintJobPayload:
    return PrintJobPayload(
        printer_id=printer.id,
        connection_type=printer.connection_type,
        connection_details=printer.connection_details or {},
        data_base64=base64.b64encode(content).decode("ascii"),
        paper_width_mm=printer.paper_width_mm,
    )


async def build_kot_reprint_job(
    session: AsyncSession, tenant: Tenant, ticket_id: uuid.UUID
) -> PrintJobPayload | None:
    """Rebuilds the kitchen print job for a ticket that already exists, for a Kitchen
    Display that never received its live `kot_ticket` message (e.g. its socket was down
    when the ticket fired). Same rendering as send_kot. Returns None when the tenant's plan
    doesn't print KOTs, or the location's KOT printer isn't one the display can reach.
    """
    ticket = await get_ticket_or_404(session, tenant.id, ticket_id)
    plan = await get_active_plan(session, tenant.id)
    if not (plan and plan.features.get("kot_printing")):
        return None
    order = await get_order_or_404(session, tenant.id, ticket.order_id)
    printer = await _find_kot_printer(session, tenant.id, order.location_id)
    if printer is None or printer.connection_type not in HANDHELD_KOT_CONNECTIONS:
        return None

    section, table = await _load_section_and_table(session, order)
    rows = (
        await session.execute(
            select(KotTicketItem, OrderItem, Item)
            .join(OrderItem, OrderItem.id == KotTicketItem.order_item_id)
            .join(Item, Item.id == OrderItem.item_id)
            .where(KotTicketItem.kot_ticket_id == ticket.id)
            .order_by(OrderItem.line_no)
        )
    ).all()
    render_lines = [
        KotTicketLine(name_en=item.name_en, name_ta=item.name_ta, quantity=kti.quantity, notes=oi.notes)
        for kti, oi, item in rows
    ]
    content = await _render_kot_content(session, printer, order, table, section, ticket, render_lines)
    return _handheld_print_job(printer, content)


async def claim_kot_print(
    session: AsyncSession, tenant: Tenant, ticket_id: uuid.UUID
) -> PrintJobPayload | None:
    """Gives one screen the print job for a ticket that its own browser must print (a
    Bluetooth/USB/RawBT kitchen printer). Only the first claim gets the job: the claim is a
    single conditional UPDATE, so two open screens at one location can't both print it.
    Returns None when the ticket has no browser-printed job, or someone already claimed it.
    """
    job = await build_kot_reprint_job(session, tenant, ticket_id)
    if job is None:
        return None
    claimed = (
        await session.execute(
            update(KotTicket)
            .where(
                KotTicket.id == ticket_id,
                KotTicket.tenant_id == tenant.id,
                KotTicket.print_claimed_at.is_(None),
            )
            .values(print_claimed_at=func.now())
            .returning(KotTicket.id)
        )
    ).first()
    return job if claimed is not None else None


async def send_kot(
    session: AsyncSession, tenant: Tenant, order_id: uuid.UUID
) -> KotSendResult:
    """Fires a ticket for every not-yet-sent line on the order (supports repeat-KOT —
    add-on items ordered after the first ticket only send what's new, CLAUDE.md
    Phase 08 scope) and decrements stock for tracked items.
    """
    order = await get_order_or_404(session, tenant.id, order_id)
    if order.status == "billed":
        # Narrow exception: a Kiosk cash order's bill finalizes immediately, before the
        # kitchen ticket — a POS operator fires this ticket afterward, as a one-time
        # approval (guest_service._finalize_kiosk_cash_order). Any other already-billed
        # order (or a kiosk order that already got its ticket) is still rejected.
        existing_ticket = (
            await session.execute(select(KotTicket.id).where(KotTicket.order_id == order.id))
        ).first()
        if existing_ticket is not None or order.source != "kiosk":
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "This order has already been billed")

    unsent = (
        await session.execute(
            select(OrderItem).where(OrderItem.order_id == order.id, OrderItem.is_kot_sent.is_(False))
        )
    ).scalars().all()
    if not unsent:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No new items to send to the kitchen")

    section, table = await _load_section_and_table(session, order)

    # Fetched once here (not per-item) — reused below for the stock-deduction gate and
    # the printing gate, so this only queries the active plan once per KOT send.
    plan = await get_active_plan(session, tenant.id)
    stock_tracking = is_stock_tracking_enabled(tenant, plan.features if plan else None)

    ticket_number = await _next_ticket_number(session, tenant.id)
    ticket = KotTicket(
        tenant_id=tenant.id,
        order_id=order.id,
        ticket_number=ticket_number,
        status="new",
        # Already billed means this is the Kiosk-cash-approval case (the one shape the
        # guard above lets through) — flag it the same way Guided POS's combined
        # "KOT + Bill" route does, so it stays visible to the Kitchen Display/KOT
        # Tickets screen until marked ready, instead of vanishing the instant it's
        # created just because its order is already billed (list_active_tickets).
        order_billed_via_kot=order.status == "billed",
    )
    session.add(ticket)
    await session.flush()

    render_lines: list[KotTicketLine] = []
    stock_messages: list[dict] = []

    for order_item in unsent:
        item = (await session.execute(select(Item).where(Item.id == order_item.item_id))).scalar_one()
        session.add(
            KotTicketItem(
                tenant_id=tenant.id,
                kot_ticket_id=ticket.id,
                order_item_id=order_item.id,
                quantity=order_item.quantity,
            )
        )
        order_item.is_kot_sent = True
        render_lines.append(
            KotTicketLine(
                name_en=item.name_en,
                name_ta=item.name_ta,
                quantity=order_item.quantity,
                notes=order_item.notes,
            )
        )

        if item.track_inventory and stock_tracking:
            new_qty = max(0, (item.available_qty or 0) - order_item.quantity)
            await set_item_stock(
                session,
                tenant.id,
                item,
                new_qty,
                "kot_deduction",
                location_id=order.location_id,
                reference_order_id=order.id,
            )
            stock_messages.append(
                {
                    "type": "item_stock",
                    "item_id": str(item.id),
                    "available_qty": new_qty,
                    "low_stock": new_qty <= LOW_STOCK_THRESHOLD,
                    "out_of_stock": new_qty <= 0,
                }
            )

    await session.flush()

    # Physical printing is plan-gated (Lite = on-screen ticket only, CLAUDE.md §6) and
    # only fires when the tenant has actually registered a KOT printer for this location.
    printed = False
    print_job: PrintJobPayload | None = None
    print_error: str | None = None
    if plan and plan.features.get("kot_printing"):
        printer = await _find_kot_printer(session, tenant.id, order.location_id)
        if printer is not None:
            content = await _render_kot_content(session, printer, order, table, section, ticket, render_lines)
            # "usb"/"local_agent"/"bluetooth"/"rawbt" KOT printers are physically
            # attached to (or paired with, or resolved by RawBT on) the counter
            # machine, not this backend container — hand the rendered bytes back to the
            # frontend so it can push them via WebUSB/local-agent/Web Bluetooth/RawBT,
            # same as bill printing (bill_service.py's _dispatch_print_for_bill).
            # "network"/"wifi" printers are reachable directly from here over the LAN,
            # so the backend sends the raw bytes itself instead of claiming success and
            # doing nothing.
            if printer.connection_type in HANDHELD_KOT_CONNECTIONS:
                print_job = _handheld_print_job(printer, content)
                printed = True
            elif printer.connection_type in ("network", "wifi"):
                details = printer.connection_details or {}
                # Off the event loop — this is one plain blocking socket call away from
                # stalling every other tenant's request on the server (single uvicorn
                # worker, no --workers flag) for the full connect/write timeout whenever
                # a network KOT printer is slow or unreachable (production feedback: a
                # kiosk guest's payment-status poll sits behind this exact call via
                # apply_gateway_payments -> _auto_finalize_kiosk_order -> send_kot).
                started = time.monotonic()
                print_error = await asyncio.to_thread(
                    send_raw_bytes_over_network, details.get("ip_address"), details.get("port"), content
                )
                printed = print_error is None
                _logger.info(
                    "KOT network print dispatch: printer_id=%s location_id=%s elapsed_ms=%s ok=%s",
                    printer.id,
                    order.location_id,
                    round((time.monotonic() - started) * 1000),
                    printed,
                )
            else:
                connection_label = printer.connection_type.replace("_", " ").title()
                print_error = f"{connection_label} printing isn't supported yet."

    return KotSendResult(
        ticket=ticket,
        location_id=order.location_id,
        table_number=table.table_number if table else None,
        section_name_en=section.name_en,
        printed=printed,
        stock_messages=stock_messages,
        print_job=print_job,
        print_error=print_error,
    )


async def get_ticket_or_404(session: AsyncSession, tenant_id: uuid.UUID, ticket_id: uuid.UUID) -> KotTicket:
    ticket = (
        await session.execute(
            select(KotTicket).where(KotTicket.id == ticket_id, KotTicket.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "KOT ticket not found")
    return ticket


async def update_ticket_status(session: AsyncSession, ticket: KotTicket, new_status: str) -> KotTicket:
    ticket.status = new_status
    await session.flush()
    return ticket


async def clear_billed_ticket(session: AsyncSession, ticket: KotTicket) -> KotTicket:
    """Dismisses a "bill already printed" ticket (order_billed_via_kot=True) from the
    KOT Tickets list/popup — reuses the "ready" status, the same terminal state
    list_active_tickets already treats as done for this class of ticket, so no new
    status value or visibility rule is needed. Only ever called from the KOT Tickets
    screen/popup's own Clear action, never from the Kitchen Display.
    """
    if not ticket.order_billed_via_kot:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Only a ticket whose bill was already printed can be cleared"
        )
    return await update_ticket_status(session, ticket, "ready")


async def build_active_ticket_response(
    session: AsyncSession, ticket: KotTicket, order: Order
) -> ActiveKotTicketResponse:
    section, table = await _load_section_and_table(session, order)
    rows = (
        await session.execute(
            select(KotTicketItem, OrderItem, Item)
            .join(OrderItem, OrderItem.id == KotTicketItem.order_item_id)
            .join(Item, Item.id == OrderItem.item_id)
            .where(KotTicketItem.kot_ticket_id == ticket.id)
        )
    ).all()
    items = [
        ActiveKotTicketItem(name_en=item.name_en, name_ta=item.name_ta, quantity=kti.quantity)
        for kti, _oi, item in rows
    ]
    bill_number = None
    if order.status == "billed":
        bill_number = (
            await session.execute(select(Bill.bill_number).where(Bill.order_id == order.id))
        ).scalar_one_or_none()
    guest_payment_claimed = False
    pickup_token = None
    if order.source == "guest":
        guest_session = (
            await session.execute(select(GuestSession).where(GuestSession.order_id == order.id))
        ).scalar_one_or_none()
        if guest_session is not None:
            guest_payment_claimed = guest_session.status == "payment_claimed"
            pickup_token = guest_session.pickup_token
    return ActiveKotTicketResponse(
        id=ticket.id,
        ticket_number=ticket.ticket_number,
        order_id=order.id,
        table_number=table.table_number if table else None,
        party_label=order.party_label,
        section_name_en=section.name_en,
        status=ticket.status,
        created_at=ticket.created_at,
        items=items,
        order_billed_via_kot=ticket.order_billed_via_kot,
        bill_number=bill_number,
        source=order.source,
        guest_payment_claimed=guest_payment_claimed,
        pickup_token=pickup_token,
    )


async def build_pending_takeaway_response(
    session: AsyncSession, order: Order, guest_session: GuestSession
) -> ActiveKotTicketResponse:
    """A Takeaway guest order that has items but no KotTicket yet (Phase 26) —
    synthesized the same shape as a real ticket so it slots into the existing KOT
    Tickets screen unchanged, but with no real ticket to point to: `id` is the order's
    own id, and `status` is the fixed value "pending" (which never matches the Kitchen
    Display's new/preparing/ready columns, so it never shows up there — deliberately,
    since nothing has been sent to the kitchen).
    """
    section = (
        await session.execute(select(SeatingSection).where(SeatingSection.id == order.section_id))
    ).scalar_one()
    rows = (
        await session.execute(
            select(OrderItem, Item)
            .join(Item, Item.id == OrderItem.item_id)
            .where(OrderItem.order_id == order.id)
        )
    ).all()
    items = [
        ActiveKotTicketItem(name_en=item.name_en, name_ta=item.name_ta, quantity=oi.quantity)
        for oi, item in rows
    ]
    return ActiveKotTicketResponse(
        id=order.id,
        ticket_number=guest_session.pickup_token or "—",
        order_id=order.id,
        table_number=None,
        party_label=None,
        section_name_en=section.name_en,
        status="pending",
        created_at=order.created_at,
        items=items,
        source="guest",
        guest_payment_claimed=guest_session.status == "payment_claimed",
        pickup_token=guest_session.pickup_token,
        is_pending_takeaway=True,
    )


async def build_pending_kiosk_approval_response(
    session: AsyncSession, order: Order, guest_session: GuestSession
) -> ActiveKotTicketResponse:
    """A Kiosk cash order whose bill is already finalized (printed immediately,
    production request) but has no KotTicket yet — synthesized the same way as
    `build_pending_takeaway_response`, except the order is already `billed` and
    `bill_number` is set. Staff approve it with a plain "Send to Kitchen" tap (see
    `send_kot`'s already-billed guard and `list_active_tickets` below).
    """
    section = (
        await session.execute(select(SeatingSection).where(SeatingSection.id == order.section_id))
    ).scalar_one()
    rows = (
        await session.execute(
            select(OrderItem, Item)
            .join(Item, Item.id == OrderItem.item_id)
            .where(OrderItem.order_id == order.id)
        )
    ).all()
    items = [
        ActiveKotTicketItem(name_en=item.name_en, name_ta=item.name_ta, quantity=oi.quantity)
        for oi, item in rows
    ]
    bill = (
        await session.execute(select(Bill.bill_number).where(Bill.order_id == order.id))
    ).scalar_one_or_none()
    return ActiveKotTicketResponse(
        id=order.id,
        ticket_number=guest_session.pickup_token or "—",
        order_id=order.id,
        table_number=None,
        party_label=None,
        section_name_en=section.name_en,
        status="pending",
        created_at=order.created_at,
        items=items,
        bill_number=bill,
        source="kiosk",
        pickup_token=guest_session.pickup_token,
        is_pending_kitchen_approval=True,
    )


async def list_active_tickets(
    session: AsyncSession, tenant_id: uuid.UUID, location_id: uuid.UUID | None
) -> list[ActiveKotTicketResponse]:
    """Every ticket whose parent order isn't billed yet — the same query backs both the
    Kitchen Display and the POS billing screen's "KOT Tickets" popup (CLAUDE.md §11), so
    a ticket disappears from both the instant its order is billed, with no extra
    client-side bookkeeping.

    Narrow exception: a ticket created via Guided POS's combined "KOT + Bill" route for
    a non-seating order (`order_billed_via_kot=True`) stays visible even though its
    order is already `billed` — the kitchen still needs to see it until it's actually
    marked `ready` (via the existing ticket status-update endpoint, unchanged), at which
    point it drops off same as any other fulfilled ticket. Every other ticket/order
    keeps today's exact behavior (the column defaults False, so this OR-branch never
    applies to them).

    Also includes a synthetic row for every open Takeaway guest order that has items
    but no KotTicket yet (Phase 26) — see `build_pending_takeaway_response`. These
    never appear on the Kitchen Display (their `status` is "pending", which matches
    none of its new/preparing/ready columns) but do appear here so staff can confirm
    or cancel them from the KOT Tickets screen.
    """
    query = (
        select(KotTicket, Order)
        .join(Order, Order.id == KotTicket.order_id)
        .where(
            KotTicket.tenant_id == tenant_id,
            (Order.status != "billed")
            | ((KotTicket.order_billed_via_kot.is_(True)) & (KotTicket.status != "ready")),
        )
    )
    if location_id is not None:
        query = query.where(Order.location_id == location_id)
    rows = (await session.execute(query.order_by(KotTicket.created_at.desc()))).all()
    responses = [await build_active_ticket_response(session, ticket, order) for ticket, order in rows]

    pending_query = (
        select(Order, GuestSession)
        .join(GuestSession, GuestSession.order_id == Order.id)
        .where(
            Order.tenant_id == tenant_id,
            Order.source == "guest",
            Order.table_id.is_(None),
            Order.status == "open",
            # Only orders with no kitchen ticket yet. Once a ticket exists (staff sent it, or
            # it was auto-sent on a verified online payment) the real ticket above shows it;
            # listing it here too would show the same order twice.
            ~Order.id.in_(select(KotTicket.order_id).where(KotTicket.tenant_id == tenant_id)),
            # A takeaway guest who chose to pay online has no ticket and nothing for the counter
            # to confirm until the payment is verified (the auto-KOT then creates the ticket).
            # NULL (older sessions, and anything not yet placed) keeps the previous behaviour.
            or_(GuestSession.takeaway_payment.is_(None), GuestSession.takeaway_payment == "cash"),
        )
    )
    if location_id is not None:
        pending_query = pending_query.where(Order.location_id == location_id)
    pending_rows = (await session.execute(pending_query.order_by(Order.created_at.desc()))).all()
    for order, guest_session in pending_rows:
        responses.append(await build_pending_takeaway_response(session, order, guest_session))

    kiosk_pending_query = (
        select(Order, GuestSession)
        .join(GuestSession, GuestSession.order_id == Order.id)
        .where(
            Order.tenant_id == tenant_id,
            Order.source == "kiosk",
            Order.status == "billed",
            GuestSession.takeaway_payment == "cash",
            ~Order.id.in_(select(KotTicket.order_id).where(KotTicket.tenant_id == tenant_id)),
        )
    )
    if location_id is not None:
        kiosk_pending_query = kiosk_pending_query.where(Order.location_id == location_id)
    kiosk_pending_rows = (
        await session.execute(kiosk_pending_query.order_by(Order.created_at.desc()))
    ).all()
    for order, guest_session in kiosk_pending_rows:
        responses.append(await build_pending_kiosk_approval_response(session, order, guest_session))

    return responses


async def cancel_pending_takeaway_order(
    session: AsyncSession, tenant_id: uuid.UUID, order_id: uuid.UUID
) -> None:
    """The KOT Tickets screen's "Clear" action for a pending Takeaway order nobody
    showed up to pay for — narrowly scoped (guest source, no table, still open, never
    sent to the kitchen) so this can never touch a real staff order or an
    already-ticketed one; use the ordinary bill/KOT flows for those instead.
    """
    order = (
        await session.execute(select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if order.source != "guest" or order.table_id is not None or order.status != "open":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Only a pending, unconfirmed Takeaway order can be cleared this way"
        )
    has_ticket = (
        await session.execute(select(KotTicket.id).where(KotTicket.order_id == order.id))
    ).scalar_one_or_none()
    if has_ticket is not None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This order was already sent to the kitchen and can't be cleared here",
        )

    guest_session = (
        await session.execute(select(GuestSession).where(GuestSession.order_id == order.id))
    ).scalar_one_or_none()
    if guest_session is not None:
        # Cleared before the order is deleted below — guest_sessions.order_id is a
        # foreign key into orders, so leaving it pointed at the row we're about to
        # delete would violate that constraint.
        guest_session.order_id = None
        guest_session.status = "closed"
    await session.execute(delete(OrderItem).where(OrderItem.order_id == order.id))
    await session.delete(order)
    await session.flush()


def build_kot_ticket_broadcast(result: KotSendResult) -> dict:
    return {
        "type": "kot_ticket",
        "id": str(result.ticket.id),
        "ticket_number": result.ticket.ticket_number,
        "order_id": str(result.ticket.order_id),
        "table_number": result.table_number,
        "section_name_en": result.section_name_en,
        "status": result.ticket.status,
        # Set only for a Bluetooth/USB/RawBT kitchen printer, which the server cannot reach
        # itself. The open Kitchen Display screen (paired with that printer) prints it.
        "print_job": result.print_job.model_dump(mode="json") if result.print_job else None,
    }
