import asyncio
import base64
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import CurrentUser
from app.models import (
    AuditLog,
    Bill,
    BillDiscount,
    BillItem,
    GuestSession,
    HotelMaster,
    Item,
    Order,
    OrderItem,
    Payment,
    PaymentAttempt,
    Printer,
    SeatingSection,
    Table,
    TaxRule,
    Tenant,
    User,
    Waiter,
)
from app.printing.base import BillLine, BillRenderData
from app.printing.dispatcher import dispatch_bill_print
from app.printing.network_transport import send_raw_bytes_over_network
from app.schemas.bills import (
    BillCreateRequest,
    BillItemResponse,
    BillPreviewRequest,
    BillPreviewResponse,
    BillResponse,
    BillSearchParams,
    PaymentResponse,
)
from app.schemas.printing import PrintJobPayload
from app.services.branch_header import resolve_branch_header
from app.services.discount_rule_service import (
    get_active_coupon,
    get_active_item_level_rules,
    get_best_active_flat_rule,
    rule_amount,
)
from app.services.order_service import get_order_or_404
from app.services.stock_service import is_stock_tracking_enabled, set_item_stock
from app.services.tax_rule_service import get_default_tax_rule
from app.services.tenant_onboarding import get_active_plan

_logger = logging.getLogger("kotmate.printing")

# Any discount above this rupee amount is written to audit_log for loss-prevention
# review (CLAUDE.md §11: "manual price override or discount applied above a
# configurable threshold"). Module constant for now, matching kot_service's
# `_LOW_STOCK_THRESHOLD` precedent — not yet a tenant-configurable setting.
_AUDIT_DISCOUNT_THRESHOLD = 500.0

_PAYMENT_AMOUNT_TOLERANCE = 0.01


@dataclass
class _PricedItem:
    order_item_id: uuid.UUID
    item: Item
    unit_price: float
    quantity: int
    line_total: float
    # Whether this line was ever sent to KOT — items billed directly (never sent to the
    # kitchen) still need a stock deduction at finalize time, since kot_service.send_kot
    # is normally the only place that decrements (see _deduct_stock_for_unsent_items).
    is_kot_sent: bool


@dataclass
class _DiscountContribution:
    """One discount_rules row's own share of a bill's total discount — the structured
    counterpart to the `f"{rule.name}: -₹{amount:.2f}"` text segments `_compute_discount`
    already builds for `bills.discount_note`, persisted as its own `BillDiscount` row so
    the Discount Summary/Detail reports can group/sum by rule without parsing that
    string (Phase 27).
    """

    rule_id: uuid.UUID
    rule_name: str
    rule_type: str
    amount: float


@dataclass
class _BillTotals:
    priced_items: list[_PricedItem]
    subtotal: float
    discount_amount: float
    cgst_amount: float
    sgst_amount: float
    round_off_amount: float
    grand_total: float
    # subtotal - discount, pre-tax — the incentive base per CLAUDE.md §11 ("net sale
    # value, post-discount, pre-tax"), deliberately different from the live cart-screen
    # estimate in order_service (which has no discount to subtract yet at that point).
    net_taxable_value: float
    discount_contributions: list[_DiscountContribution]


def _round_half_up_rupee(value: float) -> int:
    """Currency round-half-up to the nearest rupee — Python's builtin `round()` uses
    banker's rounding (round-half-to-even), which would silently disagree with the
    ₹0.50-rounds-up convention a printed bill and a customer checking it both expect.
    """
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


async def _load_priced_items(session: AsyncSession, order: Order) -> list[_PricedItem]:
    order_items = (
        await session.execute(select(OrderItem).where(OrderItem.order_id == order.id))
    ).scalars().all()
    if not order_items:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cannot bill an order with no items")
    priced = []
    for oi in order_items:
        item = (await session.execute(select(Item).where(Item.id == oi.item_id))).scalar_one()
        priced.append(
            _PricedItem(
                order_item_id=oi.id,
                item=item,
                unit_price=float(oi.unit_price),
                quantity=oi.quantity,
                line_total=round(float(oi.unit_price) * oi.quantity, 2),
                is_kot_sent=oi.is_kot_sent,
            )
        )
    return priced


async def _deduct_stock_for_unsent_items(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    plan_features: dict,
    order: Order,
    bill_id: uuid.UUID,
    priced_items: list[_PricedItem],
) -> None:
    """Stock normally decrements at KOT-send (kot_service.send_kot) — but a cashier can
    finalize a bill directly from the cart without ever sending it to the kitchen (a
    quick walk-in sale), and those lines would otherwise never decrement. This covers
    exactly that gap: only lines that were never KOT-sent get deducted here, so a line
    already decremented at KOT-send is never double-deducted.
    """
    tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one()
    if not is_stock_tracking_enabled(tenant, plan_features):
        return
    for priced in priced_items:
        if priced.is_kot_sent or not priced.item.track_inventory:
            continue
        new_qty = max(0, (priced.item.available_qty or 0) - priced.quantity)
        await set_item_stock(
            session,
            tenant_id,
            priced.item,
            new_qty,
            "bill_deduction",
            location_id=order.location_id,
            reference_bill_id=bill_id,
        )


async def _compute_discount(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    plan_features: dict,
    priced_items: list[_PricedItem],
    subtotal: float,
    coupon_code: str | None,
) -> tuple[float, str | None, list[_DiscountContribution]]:
    """Item-level, flat, and coupon discounts all auto-resolve from currently-active,
    non-expired `discount_rules` (Phase 23) and stack — each one computed against
    whatever's left after the previous ones, so `discount_amount` is naturally capped at
    `subtotal` without a separate clamp. The cashier's only input is an optional coupon
    code; item-level and flat apply themselves whenever a matching rule is active.

    Returns the structured per-rule contributions (Phase 27) alongside the total/note —
    `finalize_bill` persists these as `BillDiscount` rows; every other caller (namely
    `preview_bill`) is free to just discard the list.
    """
    allowed_types = plan_features.get("discount_types", ["flat_percent"])
    notes: list[str] = []
    contributions: list[_DiscountContribution] = []
    total = 0.0

    if "item_level" in allowed_types:
        rules_by_item = await get_active_item_level_rules(
            session, tenant_id, {p.item.id for p in priced_items}
        )
        for priced in priced_items:
            rule = rules_by_item.get(priced.item.id)
            if rule is None:
                continue
            amount = round(min(rule_amount(rule, priced.line_total), priced.line_total), 2)
            if amount > 0:
                total += amount
                notes.append(f"{rule.name}: -₹{amount:.2f}")
                contributions.append(_DiscountContribution(rule.id, rule.name, rule.type, amount))

    if "flat_percent" in allowed_types:
        remainder = subtotal - total
        rule = await get_best_active_flat_rule(session, tenant_id, remainder)
        if rule is not None:
            amount = round(min(rule_amount(rule, remainder), remainder), 2)
            if amount > 0:
                total += amount
                notes.append(f"{rule.name}: -₹{amount:.2f}")
                contributions.append(_DiscountContribution(rule.id, rule.name, rule.type, amount))

    if coupon_code:
        if "coupon" not in allowed_types:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Coupons aren't available on your current plan")
        rule = await get_active_coupon(session, tenant_id, coupon_code)
        if rule is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid, inactive, or expired coupon code")
        remainder = subtotal - total
        amount = round(min(rule_amount(rule, remainder), remainder), 2)
        if amount > 0:
            total += amount
            notes.append(f"{rule.name}: -₹{amount:.2f}")
            contributions.append(_DiscountContribution(rule.id, rule.name, rule.type, amount))

    return round(total, 2), "; ".join(notes) if notes else None, contributions


async def _resolve_line_tax_rule(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    tax_mode: str,
    priced: _PricedItem,
    default_rule: TaxRule | None,
    overrides: dict[uuid.UUID, uuid.UUID],
) -> TaxRule | None:
    if tax_mode == "single_rate":
        return default_rule

    override_id = overrides.get(priced.order_item_id)
    if override_id is not None:
        rule = (
            await session.execute(
                select(TaxRule).where(TaxRule.id == override_id, TaxRule.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if rule is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "line_tax_overrides references an unknown tax_rule_id"
            )
        return rule

    if priced.item.tax_class_id is not None:
        rule = (
            await session.execute(
                select(TaxRule).where(
                    TaxRule.id == priced.item.tax_class_id, TaxRule.tenant_id == tenant_id
                )
            )
        ).scalar_one_or_none()
        if rule is not None:
            return rule
    return default_rule


async def _compute_totals(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    plan_features: dict,
    priced_items: list[_PricedItem],
    coupon_code: str | None,
    line_tax_overrides: dict[uuid.UUID, uuid.UUID] | None,
) -> tuple[_BillTotals, str | None]:
    subtotal = round(sum(p.line_total for p in priced_items), 2)
    discount_amount, discount_note, discount_contributions = await _compute_discount(
        session, tenant_id, plan_features, priced_items, subtotal, coupon_code
    )
    discount_amount = min(discount_amount, subtotal)
    net_taxable_value = round(subtotal - discount_amount, 2)

    tax_mode = plan_features.get("tax_mode", "single_rate")
    overrides = line_tax_overrides or {}
    if overrides and tax_mode != "multi_rate_per_item":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Per-item tax overrides require the multi_rate_per_item plan tier (Pro Max)",
        )
    default_rule = await get_default_tax_rule(session, tenant_id)

    # Discount is pro-rated across lines (proportional to each line's share of the
    # subtotal) so a per-item tax rate still applies to the correct post-discount base —
    # standard Indian billing practice, and the only way "multi-rate" tax and a
    # bill-level discount can coexist without double-taxing the discounted portion.
    discount_ratio = (discount_amount / subtotal) if subtotal > 0 else 0.0

    cgst_total = 0.0
    sgst_total = 0.0
    for priced in priced_items:
        rule = await _resolve_line_tax_rule(session, tenant_id, tax_mode, priced, default_rule, overrides)
        taxable_line = priced.line_total * (1 - discount_ratio)
        if rule is not None:
            cgst_total += taxable_line * float(rule.cgst_rate) / 100
            sgst_total += taxable_line * float(rule.sgst_rate) / 100

    cgst_amount = round(cgst_total, 2)
    sgst_amount = round(sgst_total, 2)

    pre_round_total = net_taxable_value + cgst_amount + sgst_amount
    grand_total = float(_round_half_up_rupee(pre_round_total))
    round_off_amount = round(grand_total - pre_round_total, 2)

    totals = _BillTotals(
        priced_items=priced_items,
        subtotal=subtotal,
        discount_amount=discount_amount,
        cgst_amount=cgst_amount,
        sgst_amount=sgst_amount,
        round_off_amount=round_off_amount,
        grand_total=grand_total,
        net_taxable_value=net_taxable_value,
        discount_contributions=discount_contributions,
    )
    return totals, discount_note


def _incentive_amount(rate: float | None, net_taxable_value: float) -> float | None:
    if rate is None:
        return None
    return round(float(rate) * net_taxable_value / 100, 2)


# (item_id, name_en, name_ta, unit_price, quantity, line_total, source_id) — source_id is
# whichever bill_item/order_item row a consolidated row happens to be labeled with (only
# meaningful as a stable React key on the frontend; None before a bill is persisted).
_ConsolidatedRow = tuple[uuid.UUID, str, str | None, float, int, float, uuid.UUID | None]


def _consolidate_bill_lines(rows: list[_ConsolidatedRow]) -> list[_ConsolidatedRow]:
    """Groups by (item_id, unit_price) and sums quantity/line_total, preserving
    first-seen order — a bill (its on-screen preview, its actual print, and a reprint)
    shows one line per item even when ordering more of an already-KOT-sent item split it
    across multiple order_items/bill_items rows (production feedback: billing an order
    with a repeat add-on was showing two separate entries, on screen and on the printed
    bill). KOT tickets themselves are unaffected — each send still prints/displays
    separately, which is exactly what makes repeat-KOT correct in the first place (see
    order_service.py's compute_updated_lines' docstring). `bill_items` itself also stays
    one row per originating order_item, for audit/reporting granularity — this only
    consolidates what gets *shown*, never what's persisted.
    """
    grouped: dict[tuple[uuid.UUID, float], list] = {}
    order: list[tuple[uuid.UUID, float]] = []
    for item_id, name_en, name_ta, unit_price, quantity, line_total, source_id in rows:
        key = (item_id, unit_price)
        if key not in grouped:
            grouped[key] = [name_en, name_ta, 0, 0.0, source_id]
            order.append(key)
        entry = grouped[key]
        entry[2] += quantity
        entry[3] += line_total
    return [
        (
            key[0], grouped[key][0], grouped[key][1], key[1],
            grouped[key][2], round(grouped[key][3], 2), grouped[key][4],
        )
        for key in order
    ]


def _blank_to_none(value: str | None) -> str | None:
    """Treats an empty/whitespace-only string the same as never having been sent —
    e.g. a cashier clears the Name field on the Finalize screen and submits blank
    rather than leaving it untouched.
    """
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


async def _guest_session_for_order(
    session: AsyncSession, order_id: uuid.UUID
) -> GuestSession | None:
    """The order's current (not yet closed) guest self-order session, if any — the
    single source `preview_bill`/`finalize_bill` both read from to prefill/attribute
    `customer_name`/`customer_phone` for a QR-placed order (Phase 27). `status !=
    "closed"` rather than filtering to "active" specifically, since a guest who already
    tapped "Request Bill" (status="payment_claimed") still has their name/phone here.
    """
    return (
        await session.execute(
            select(GuestSession).where(
                GuestSession.order_id == order_id, GuestSession.status != "closed"
            )
        )
    ).scalar_one_or_none()


async def _paid_online_attempt(session: AsyncSession, order_id: uuid.UUID) -> PaymentAttempt | None:
    """The order's verified online payment (Phase 28), if the guest paid through the
    gateway — `payment_attempts.status == "paid"` is only ever set after the backend
    confirmed it with the gateway itself.
    """
    return (
        await session.execute(
            select(PaymentAttempt).where(PaymentAttempt.order_id == order_id, PaymentAttempt.status == "paid")
        )
    ).scalars().first()


async def _next_bill_number(session: AsyncSession, tenant_id: uuid.UUID) -> str:
    """Atomically reserves the next number from `tenants.next_bill_number` instead of
    `COUNT(*) FROM bills` (perf fix, 2026-12 — see that column's own comment on
    `Tenant`). The `UPDATE`'s row lock also means two concurrent finalizes can no
    longer land on the same number.
    """
    reserved = (
        await session.execute(
            update(Tenant)
            .where(Tenant.id == tenant_id)
            .values(next_bill_number=Tenant.next_bill_number + 1)
            .returning(Tenant.next_bill_number)
        )
    ).scalar_one()
    return f"B{reserved - 1}"


async def preview_bill(
    session: AsyncSession, tenant_id: uuid.UUID, req: BillPreviewRequest
) -> BillPreviewResponse:
    order = await get_order_or_404(session, tenant_id, req.order_id)
    if order.status == "billed":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This order has already been billed")

    plan = await get_active_plan(session, tenant_id)
    plan_features = plan.features if plan else {}
    priced_items = await _load_priced_items(session, order)
    overrides = {uuid.UUID(k): v for k, v in (req.line_tax_overrides or {}).items()}
    totals, discount_note = await _compute_totals(
        session, tenant_id, plan_features, priced_items, req.coupon_code, overrides
    )

    waiter = (
        (await session.execute(select(Waiter).where(Waiter.id == order.waiter_id))).scalar_one()
        if order.waiter_id
        else None
    )
    pos_user = (await session.execute(select(User).where(User.id == order.pos_user_id))).scalar_one()
    guest_session = await _guest_session_for_order(session, order.id)
    paid_attempt = await _paid_online_attempt(session, order.id)

    return BillPreviewResponse(
        order_id=order.id,
        online_paid_amount=float(paid_attempt.amount) if paid_attempt else None,
        online_payment_reference=paid_attempt.provider_payment_id if paid_attempt else None,
        customer_name=guest_session.customer_name if guest_session else None,
        customer_phone=guest_session.customer_phone if guest_session else None,
        items=[
            BillItemResponse(
                id=None, item_id=item_id, name_en=name_en, name_ta=name_ta,
                unit_price=unit_price, quantity=quantity, line_total=line_total,
            )
            for item_id, name_en, name_ta, unit_price, quantity, line_total, _ in _consolidate_bill_lines(
                [
                    (p.item.id, p.item.name_en, p.item.name_ta, p.unit_price, p.quantity, p.line_total, None)
                    for p in totals.priced_items
                ]
            )
        ],
        subtotal=totals.subtotal,
        discount_amount=totals.discount_amount,
        discount_note=discount_note,
        cgst_amount=totals.cgst_amount,
        sgst_amount=totals.sgst_amount,
        round_off_amount=totals.round_off_amount,
        grand_total=totals.grand_total,
        waiter_incentive_amount=_incentive_amount(
            waiter.incentive_rate if waiter else None, totals.net_taxable_value
        ),
        cashier_incentive_amount=_incentive_amount(pos_user.incentive_rate, totals.net_taxable_value),
        payments=[],
    )


# Printed centered near the end of every bill unless the tenant has set their own
# `hotel_master.receipt_footer_message` in Settings (printer fixes batch).
_DEFAULT_RECEIPT_FOOTER_MESSAGE = "Thank You & Visit Again..!!!"


def _read_uploaded_file(url: str | None) -> bytes | None:
    """Resolves a URL previously returned by `storage.save` (e.g.
    `hotel_master.logo_url`, always `{UPLOAD_URL_PREFIX}/{tenant_id}/{subfolder}/...`)
    back to bytes on local disk. Returns None for anything that doesn't resolve — a
    missing/corrupt logo file should never break bill printing, just fall back to the
    no-logo rendering path.
    """
    if not url:
        return None
    settings = get_settings()
    prefix = settings.UPLOAD_URL_PREFIX.rstrip("/") + "/"
    if not url.startswith(prefix):
        return None
    try:
        return (Path(settings.UPLOAD_DIR) / url[len(prefix) :]).read_bytes()
    except OSError:
        return None


async def _dispatch_print_for_bill(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    bill: Bill,
    section: SeatingSection,
    table: Table | None,
    plan_features: dict,
    lines: list[BillLine],
    waiter: Waiter | None = None,
) -> tuple[bool, PrintJobPayload | None, str | None]:
    """Bill printing is available on every plan tier (CLAUDE.md §6, unlike Phase 08's
    KOT printing which is Pro/Pro Max only) — gating here is purely "is a bill printer
    registered for this location", the same shape as `kot_service.send_kot`'s printer
    lookup. The UPI QR embed is the one thing still plan-gated (`qr_upi` feature).
    """
    printer = (
        await session.execute(
            select(Printer).where(
                Printer.tenant_id == tenant_id,
                Printer.location_id == location_id,
                Printer.target == "bill",
                Printer.is_active.is_(True),
            )
        )
    ).scalars().first()
    if printer is None:
        return False, None, None

    branch = await resolve_branch_header(session, location_id)
    hotel = (
        await session.execute(select(HotelMaster).where(HotelMaster.location_id == location_id))
    ).scalar_one_or_none()

    payments = (await session.execute(select(Payment).where(Payment.bill_id == bill.id))).scalars().all()

    # "Scan to pay via UPI" only makes sense when the customer actually paid (part of
    # their bill) via UPI — printing it on a cash/card-only bill was showing a payment
    # prompt for money that was already settled a different way.
    qr_payload = None
    if plan_features.get("qr_upi") and hotel and hotel.upi_id and any(p.method == "upi" for p in payments):
        qr_payload = (
            f"upi://pay?pa={quote(hotel.upi_id)}&pn={quote(branch.name)}"
            f"&am={float(bill.grand_total):.2f}&cu=INR&tn={quote('Bill ' + bill.bill_number)}"
        )

    render_data = BillRenderData(
        bill_number=bill.bill_number,
        table_number=table.table_number if table else None,
        section_name_en=section.name_en,
        created_at=bill.created_at,
        lines=lines,
        subtotal=float(bill.subtotal),
        discount_amount=float(bill.discount_amount),
        discount_note=bill.discount_note,
        cgst_amount=float(bill.cgst_amount),
        sgst_amount=float(bill.sgst_amount),
        round_off_amount=float(bill.round_off_amount),
        grand_total=float(bill.grand_total),
        payments=[(p.method, float(p.amount)) for p in payments],
        hotel_name=branch.name,
        hotel_address_lines=branch.address_lines,
        gstin=branch.gstin,
        upi_id=hotel.upi_id if hotel else None,
        qr_payload=qr_payload,
        show_tamil_names=hotel.show_tamil_names if hotel else True,
        party_label=bill.party_label,
        waiter_name=waiter.name if waiter else None,
        customer_name=bill.customer_name,
        customer_phone=bill.customer_phone,
        paper_width_mm=printer.paper_width_mm,
        logo_image_bytes=_read_uploaded_file(hotel.logo_url) if hotel else None,
        footer_message=(hotel.receipt_footer_message if hotel else None) or _DEFAULT_RECEIPT_FOOTER_MESSAGE,
        is_online_paid=any(p.method in ("online", "upi") for p in payments),
    )
    content = dispatch_bill_print(printer, render_data)
    # "usb", "local_agent", "bluetooth" and "rawbt" printers are physically attached to
    # (or paired with, or resolved by a local Android print bridge for) the counter
    # machine, not this backend container — hand the rendered bytes back to the
    # frontend so it can push them via WebUSB/local-agent/Web Bluetooth/RawBT
    # (CLAUDE.md §10) instead of the backend trying (and failing) to reach hardware on
    # someone else's LAN/USB bus/radio. "network"/"wifi" printers, by contrast, are
    # reachable from here directly over the LAN, so the backend sends the raw bytes
    # itself via a plain TCP socket (port 9100 "raw"/JetDirect convention) rather than
    # round-tripping through the browser.
    print_job: PrintJobPayload | None = None
    print_error: str | None = None
    if printer.connection_type in ("usb", "local_agent", "bluetooth", "rawbt"):
        print_job = PrintJobPayload(
            printer_id=printer.id,
            connection_type=printer.connection_type,
            connection_details=printer.connection_details or {},
            data_base64=base64.b64encode(content).decode("ascii"),
            paper_width_mm=printer.paper_width_mm,
        )
        printed = True
    elif printer.connection_type in ("network", "wifi"):
        details = printer.connection_details or {}
        # Off the event loop — this is one plain blocking socket call away from
        # stalling every other tenant's request on the server (single uvicorn worker,
        # no --workers flag) for the full connect/write timeout whenever a network bill
        # printer is slow or unreachable (production feedback: a kiosk guest's
        # payment-status poll sits behind this exact call via apply_gateway_payments ->
        # _auto_finalize_kiosk_order -> finalize_bill).
        started = time.monotonic()
        print_error = await asyncio.to_thread(
            send_raw_bytes_over_network, details.get("ip_address"), details.get("port"), content
        )
        printed = print_error is None
        _logger.info(
            "Bill network print dispatch: printer_id=%s location_id=%s elapsed_ms=%s ok=%s",
            printer.id,
            location_id,
            round((time.monotonic() - started) * 1000),
            printed,
        )
    else:
        printed = False
        print_error = f"{printer.connection_type.replace('_', ' ').title()} printing isn't supported yet."
    return printed, print_job, print_error


async def finalize_bill(
    session: AsyncSession, tenant_id: uuid.UUID, current_user: CurrentUser, req: BillCreateRequest
) -> BillResponse:
    order = await get_order_or_404(session, tenant_id, req.order_id)
    if order.status == "billed":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This order has already been billed")

    plan = await get_active_plan(session, tenant_id)
    plan_features = plan.features if plan else {}
    priced_items = await _load_priced_items(session, order)
    overrides = {uuid.UUID(k): v for k, v in (req.line_tax_overrides or {}).items()}
    totals, discount_note = await _compute_totals(
        session, tenant_id, plan_features, priced_items, req.coupon_code, overrides
    )

    payments_total = round(sum(p.amount for p in req.payments), 2)
    if abs(payments_total - totals.grand_total) > _PAYMENT_AMOUNT_TOLERANCE:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Payments total {payments_total} does not match grand total {totals.grand_total}",
        )

    section = (
        await session.execute(select(SeatingSection).where(SeatingSection.id == order.section_id))
    ).scalar_one()
    table = (
        (await session.execute(select(Table).where(Table.id == order.table_id))).scalar_one()
        if order.table_id
        else None
    )
    waiter = (
        (await session.execute(select(Waiter).where(Waiter.id == order.waiter_id))).scalar_one()
        if order.waiter_id
        else None
    )
    pos_user = (await session.execute(select(User).where(User.id == order.pos_user_id))).scalar_one()

    waiter_incentive = _incentive_amount(waiter.incentive_rate if waiter else None, totals.net_taxable_value)
    cashier_incentive = _incentive_amount(pos_user.incentive_rate, totals.net_taxable_value)

    # Looked up before `Bill(...)` is built (not just later, when this same query
    # already existed purely to close the session) so a QR self-order's captured
    # name/phone can prefill the bill itself — an explicit `req.customer_name`/
    # `customer_phone` (the cashier typed or edited something on the Finalize screen)
    # always wins; a guest order otherwise falls back to what guest_service.py already
    # required the guest to enter before they could order at all.
    guest_session = await _guest_session_for_order(session, order.id)
    customer_name = _blank_to_none(req.customer_name) or (
        guest_session.customer_name if guest_session else None
    )
    customer_phone = _blank_to_none(req.customer_phone) or (
        guest_session.customer_phone if guest_session else None
    )

    bill = Bill(
        tenant_id=tenant_id,
        location_id=order.location_id,
        order_id=order.id,
        bill_number=await _next_bill_number(session, tenant_id),
        table_id=order.table_id,
        section_id=order.section_id,
        waiter_id=order.waiter_id,
        party_label=order.party_label,
        pos_user_id=order.pos_user_id,
        subtotal=totals.subtotal,
        discount_amount=totals.discount_amount,
        discount_note=discount_note,
        cgst_amount=totals.cgst_amount,
        sgst_amount=totals.sgst_amount,
        round_off_amount=totals.round_off_amount,
        grand_total=totals.grand_total,
        waiter_incentive_amount=waiter_incentive,
        cashier_incentive_amount=cashier_incentive,
        customer_name=customer_name,
        customer_phone=customer_phone,
        status="finalized",
    )
    session.add(bill)
    await session.flush()

    for contribution in totals.discount_contributions:
        session.add(
            BillDiscount(
                tenant_id=tenant_id,
                bill_id=bill.id,
                discount_rule_id=contribution.rule_id,
                rule_name_snapshot=contribution.rule_name,
                rule_type_snapshot=contribution.rule_type,
                amount=contribution.amount,
            )
        )

    for priced in totals.priced_items:
        session.add(
            BillItem(
                tenant_id=tenant_id,
                bill_id=bill.id,
                item_id=priced.item.id,
                name_en_snapshot=priced.item.name_en,
                name_ta_snapshot=priced.item.name_ta,
                unit_price=priced.unit_price,
                quantity=priced.quantity,
                line_total=priced.line_total,
            )
        )
    online_attempt = await _paid_online_attempt(session, order.id)
    reference_used = False
    for payment in req.payments:
        # The guest's verified online payment is an "online" line (older screens sent "upi") —
        # attach the gateway payment id to the first such line matching its amount, for reconciliation.
        reference = None
        if (
            online_attempt is not None
            and not reference_used
            and payment.method in ("online", "upi")
            and abs(payment.amount - float(online_attempt.amount)) <= _PAYMENT_AMOUNT_TOLERANCE
        ):
            reference = online_attempt.provider_payment_id
            reference_used = True
        session.add(
            Payment(
                tenant_id=tenant_id,
                bill_id=bill.id,
                method=payment.method,
                amount=payment.amount,
                reference=reference,
            )
        )
    if online_attempt is not None:
        online_attempt.bill_id = bill.id

    await _deduct_stock_for_unsent_items(
        session, tenant_id, plan_features, order, bill.id, totals.priced_items
    )

    # "billed" is set here and only here — every other order-mutating path
    # (schemas/orders.py's EDITABLE_ORDER_STATUSES) explicitly excludes it.
    order.status = "billed"

    # A guest self-order (Phase 25) leaves its `guest_sessions` row live until the
    # order is actually billed — closing it here, in the same transaction as every
    # other finalize side effect, means the table's QR is a clean slate for the next
    # guest the instant staff finalizes, with no separate cleanup job needed. A no-op
    # for every ordinary staff-placed order (`guest_session` is None — looked up
    # earlier, alongside computing `customer_name`/`customer_phone` above).
    if guest_session is not None:
        guest_session.status = "closed"

    if totals.discount_amount > _AUDIT_DISCOUNT_THRESHOLD:
        session.add(
            AuditLog(
                tenant_id=tenant_id,
                user_id=current_user.id,
                action="discount_applied",
                entity_type="bill",
                entity_id=bill.id,
                details={
                    "discount_amount": totals.discount_amount,
                    "subtotal": totals.subtotal,
                    "note": discount_note,
                },
            )
        )

    await session.flush()

    lines = [
        BillLine(name_en, name_ta, quantity, unit_price, line_total)
        for _, name_en, name_ta, unit_price, quantity, line_total, _ in _consolidate_bill_lines(
            [
                (p.item.id, p.item.name_en, p.item.name_ta, p.unit_price, p.quantity, p.line_total, None)
                for p in totals.priced_items
            ]
        )
    ]
    printed, print_job, print_error = (
        await _dispatch_print_for_bill(
            session, tenant_id, order.location_id, bill, section, table, plan_features, lines, waiter
        )
        if not req.skip_print
        else (False, None, None)
    )

    return await build_bill_response(
        session, bill, printed=printed, print_job=print_job, print_error=print_error
    )


async def get_bill_or_404(session: AsyncSession, tenant_id: uuid.UUID, bill_id: uuid.UUID) -> Bill:
    bill = (
        await session.execute(select(Bill).where(Bill.id == bill_id, Bill.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if bill is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bill not found")
    return bill


async def search_bills(session: AsyncSession, tenant_id: uuid.UUID, params: BillSearchParams) -> list[Bill]:
    """Backs the "Old bill search" screen (CLAUDE.md Phase 09 scope) — by bill number,
    date range, table, waiter, seating section, or cashier (Phase 17).
    """
    query = select(Bill).where(Bill.tenant_id == tenant_id)
    if params.bill_number:
        query = query.where(Bill.bill_number.ilike(f"%{params.bill_number}%"))
    if params.date_from:
        query = query.where(Bill.created_at >= params.date_from)
    if params.date_to:
        query = query.where(Bill.created_at < params.date_to + timedelta(days=1))
    if params.table_id:
        query = query.where(Bill.table_id == params.table_id)
    if params.waiter_id:
        query = query.where(Bill.waiter_id == params.waiter_id)
    if params.location_id:
        query = query.where(Bill.location_id == params.location_id)
    if params.section_id:
        query = query.where(Bill.section_id == params.section_id)
    if params.pos_user_id:
        query = query.where(Bill.pos_user_id == params.pos_user_id)
    # Hard ceiling regardless of filters (perf fix, 2026-12) — an unfiltered or
    # overly-broad search no longer scans/returns a tenant's entire bill history; the
    # frontend's own default filter (last 7 days) keeps a normal search well under
    # this anyway, this is just the floor that can never be exceeded.
    rows = await session.execute(query.order_by(Bill.created_at.desc()).limit(500))
    return list(rows.scalars().all())


async def build_bill_responses(session: AsyncSession, bills: list[Bill]) -> list[BillResponse]:
    """Batched counterpart to `build_bill_response` for a list endpoint — one query per
    referenced lookup table for the whole list, instead of section/table/waiter/user/
    bill_items/payments each being re-queried per bill (perf fix, 2026-12 — Bill History's
    unfiltered default search issues roughly 6 queries per bill it returns). Every bill
    here gets `printed=False`, `print_job=None`, `print_error=None` — the same defaults
    `build_bill_response` uses unless told otherwise, which only a just-finalized/reprinted
    single bill ever needs.
    """
    if not bills:
        return []
    bill_ids = [b.id for b in bills]
    section_ids = {b.section_id for b in bills}
    table_ids = {b.table_id for b in bills if b.table_id}
    waiter_ids = {b.waiter_id for b in bills if b.waiter_id}
    pos_user_ids = {b.pos_user_id for b in bills}

    section_rows = await session.execute(select(SeatingSection).where(SeatingSection.id.in_(section_ids)))
    sections = {s.id: s for s in section_rows.scalars()}
    tables = (
        {t.id: t for t in (await session.execute(select(Table).where(Table.id.in_(table_ids)))).scalars()}
        if table_ids
        else {}
    )
    waiters = (
        {w.id: w for w in (await session.execute(select(Waiter).where(Waiter.id.in_(waiter_ids)))).scalars()}
        if waiter_ids
        else {}
    )
    pos_users = {
        u.id: u for u in (await session.execute(select(User).where(User.id.in_(pos_user_ids)))).scalars()
    }

    bill_items_by_bill: dict[uuid.UUID, list[BillItem]] = {bid: [] for bid in bill_ids}
    for bi in (await session.execute(select(BillItem).where(BillItem.bill_id.in_(bill_ids)))).scalars():
        bill_items_by_bill[bi.bill_id].append(bi)
    payments_by_bill: dict[uuid.UUID, list[Payment]] = {bid: [] for bid in bill_ids}
    for p in (await session.execute(select(Payment).where(Payment.bill_id.in_(bill_ids)))).scalars():
        payments_by_bill[p.bill_id].append(p)

    responses = []
    for bill in bills:
        section = sections[bill.section_id]
        table = tables.get(bill.table_id) if bill.table_id else None
        waiter = waiters.get(bill.waiter_id) if bill.waiter_id else None
        pos_user = pos_users[bill.pos_user_id]
        consolidated_items = _consolidate_bill_lines(
            [
                (bi.item_id, bi.name_en_snapshot, bi.name_ta_snapshot,
                 float(bi.unit_price), bi.quantity, float(bi.line_total), bi.id)
                for bi in bill_items_by_bill.get(bill.id, [])
            ]
        )
        responses.append(
            BillResponse(
                id=bill.id,
                bill_number=bill.bill_number,
                order_id=bill.order_id,
                location_id=bill.location_id,
                table_id=bill.table_id,
                table_number=table.table_number if table else None,
                section_id=bill.section_id,
                section_name_en=section.name_en,
                waiter_id=bill.waiter_id,
                waiter_name=waiter.name if waiter else None,
                party_label=bill.party_label,
                customer_name=bill.customer_name,
                customer_phone=bill.customer_phone,
                pos_user_id=bill.pos_user_id,
                pos_user_login_id=pos_user.user_id,
                status=bill.status,
                items=[
                    BillItemResponse(
                        id=source_id, item_id=item_id, name_en=name_en, name_ta=name_ta,
                        unit_price=unit_price, quantity=quantity, line_total=line_total,
                    )
                    for item_id, name_en, name_ta, unit_price, quantity, line_total, source_id
                    in consolidated_items
                ],
                subtotal=float(bill.subtotal),
                discount_amount=float(bill.discount_amount),
                discount_note=bill.discount_note,
                cgst_amount=float(bill.cgst_amount),
                sgst_amount=float(bill.sgst_amount),
                round_off_amount=float(bill.round_off_amount),
                grand_total=float(bill.grand_total),
                waiter_incentive_amount=(
                    float(bill.waiter_incentive_amount) if bill.waiter_incentive_amount is not None else None
                ),
                cashier_incentive_amount=(
                    float(bill.cashier_incentive_amount)
                    if bill.cashier_incentive_amount is not None
                    else None
                ),
                payments=[
                    PaymentResponse(method=p.method, amount=float(p.amount))
                    for p in payments_by_bill.get(bill.id, [])
                ],
                printed=False,
                print_job=None,
                print_error=None,
                created_at=bill.created_at,
            )
        )
    return responses


async def build_bill_response(
    session: AsyncSession,
    bill: Bill,
    printed: bool = False,
    print_job: PrintJobPayload | None = None,
    print_error: str | None = None,
) -> BillResponse:
    """Renders a persisted bill from its own stored/snapshotted fields — never
    recomputes tax/discount, so a reprint is guaranteed identical to the original
    (CLAUDE.md Phase 09 acceptance criteria). A caller rendering more than one bill
    (e.g. a list endpoint) should use `build_bill_responses` instead.
    """
    response = (await build_bill_responses(session, [bill]))[0]
    if printed or print_job is not None or print_error is not None:
        response = response.model_copy(
            update={"printed": printed, "print_job": print_job, "print_error": print_error}
        )
    return response


async def reprint_bill(
    session: AsyncSession, tenant_id: uuid.UUID, bill: Bill
) -> tuple[bool, PrintJobPayload | None, str | None]:
    section = (
        await session.execute(select(SeatingSection).where(SeatingSection.id == bill.section_id))
    ).scalar_one()
    table = (
        (await session.execute(select(Table).where(Table.id == bill.table_id))).scalar_one()
        if bill.table_id
        else None
    )
    bill_items = (
        (await session.execute(select(BillItem).where(BillItem.bill_id == bill.id))).scalars().all()
    )
    lines = [
        BillLine(name_en, name_ta, quantity, unit_price, line_total)
        for _, name_en, name_ta, unit_price, quantity, line_total, _ in _consolidate_bill_lines(
            [
                (bi.item_id, bi.name_en_snapshot, bi.name_ta_snapshot,
                 float(bi.unit_price), bi.quantity, float(bi.line_total), bi.id)
                for bi in bill_items
            ]
        )
    ]
    waiter = (
        (await session.execute(select(Waiter).where(Waiter.id == bill.waiter_id))).scalar_one_or_none()
        if bill.waiter_id
        else None
    )
    plan = await get_active_plan(session, tenant_id)
    plan_features = plan.features if plan else {}
    return await _dispatch_print_for_bill(
        session, tenant_id, bill.location_id, bill, section, table, plan_features, lines, waiter
    )
