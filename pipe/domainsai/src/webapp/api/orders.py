from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from ..extensions import limiter
from ..models import (
    ORDER_STATUS_AWAITING_DNS,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_MANUAL,
    ORDER_STATUS_PAID,
    ORDER_STATUS_PENDING_PAYMENT,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_QUEUED,
    Order,
    add_audit_log,
    db,
)
from ..services.bnb_service import calculate_required_bnb
from ..services.validation import (
    validate_brand_name,
    validate_budget,
    validate_currency,
    validate_mailboxes,
    validate_period,
    validate_tlds,
)
from ..tasks.jobs import enqueue_order_processing


api_orders_bp = Blueprint("api_orders", __name__, url_prefix="/api/orders")


def _error(message: str, status: int = 400):
    return jsonify({"error": message}), status


@api_orders_bp.post("")
@login_required
@limiter.limit("30 per hour")
def create_order_api():
    payload = request.get_json(silent=True) or {}

    brand_name = str(payload.get("brand_name") or "").strip()
    if not validate_brand_name(brand_name):
        return _error("invalid_brand_name", 400)

    try:
        tlds = validate_tlds(payload.get("tlds") or [], current_app.config["ALLOWED_TLDS"])
        mailboxes = validate_mailboxes(payload.get("mailboxes") or [])
        budget_usd = validate_budget(payload.get("budget_usd"))
        currency = validate_currency(payload.get("currency") or current_app.config["DEFAULT_CURRENCY"])
        period = validate_period(payload.get("period") or current_app.config["DEFAULT_PERIOD"])
    except ValueError as exc:
        return _error(str(exc), 400)

    coupons = payload.get("coupons") or []
    if not isinstance(coupons, list):
        return _error("invalid_coupons", 400)

    use_default_whois = bool(payload.get("use_default_whois", True))
    whois_contact_ids = payload.get("whois_contact_ids")

    platform_address = (current_app.config.get("PLATFORM_BNB_ADDRESS") or "").strip()
    if not platform_address:
        return _error("platform_address_not_configured", 500)

    required_bnb = calculate_required_bnb(budget_usd)

    order = Order(
        user_id=current_user.id,
        request_json={
            "brand_name": brand_name,
            "tlds": tlds,
            "mailboxes": mailboxes,
            "budget_usd": str(budget_usd),
            "currency": currency,
            "period": period,
            "coupons": coupons,
            "use_default_whois": use_default_whois,
            "whois_contact_ids": whois_contact_ids,
        },
        status=ORDER_STATUS_PENDING_PAYMENT,
        required_bnb=required_bnb,
        total_cost_usd=budget_usd,
        idempotency_key=f"order-{uuid4()}",
        report_json={
            "steps": {},
            "manual_actions": [],
            "events": [
                {
                    "event": "order_created",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "details": {},
                }
            ],
        },
    )

    db.session.add(order)
    db.session.flush()
    add_audit_log(
        event_type="order.created",
        order_id=order.id,
        user_id=current_user.id,
        payload={
            "brand_name": brand_name,
            "tlds": tlds,
            "mailboxes": mailboxes,
            "budget_usd": str(budget_usd),
        },
    )
    db.session.commit()

    return (
        jsonify(
            {
                "order_id": order.id,
                "status": order.status,
                "payment": {
                    "to": platform_address,
                    "required_bnb": str(order.required_bnb),
                    "confirmations": current_app.config["BNB_CONFIRMATIONS"],
                },
            }
        ),
        201,
    )


@api_orders_bp.post("/<order_id>/start")
@login_required
@limiter.limit("30 per hour")
def start_order_api(order_id: str):
    order = Order.query.filter_by(id=order_id, user_id=current_user.id).first()
    if not order:
        return _error("order_not_found", 404)

    if order.status in {ORDER_STATUS_COMPLETED, ORDER_STATUS_MANUAL}:
        return jsonify({"order_id": order.id, "status": order.status})

    if order.status == ORDER_STATUS_PENDING_PAYMENT:
        return _error("order_not_ready_to_start", 409)

    if order.status == ORDER_STATUS_FAILED and not order.tx_hash:
        return _error("order_not_ready_to_start", 409)

    if order.status in {ORDER_STATUS_PAID, ORDER_STATUS_AWAITING_DNS, ORDER_STATUS_FAILED}:
        order.status = ORDER_STATUS_QUEUED

    if order.status == ORDER_STATUS_PROCESSING:
        return jsonify({"order_id": order.id, "status": order.status})

    if order.status not in {ORDER_STATUS_QUEUED, ORDER_STATUS_PROCESSING}:
        return _error("order_not_startable", 409)

    add_audit_log(
        event_type="order.queued",
        order_id=order.id,
        user_id=current_user.id,
        payload={"source": "manual_start", "status": order.status},
    )
    db.session.commit()

    enqueue_order_processing(order.id, trigger="manual_start")

    return jsonify({"order_id": order.id, "status": order.status})
