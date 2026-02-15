from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from ..extensions import limiter
from ..models import ORDER_STATUS_PAID, ORDER_STATUS_PENDING_PAYMENT, Order, Payment, add_audit_log, db
from ..services.bnb_service import verify_bnb_payment
from ..tasks.jobs import enqueue_order_processing


api_payments_bp = Blueprint("api_payments", __name__, url_prefix="/api/payments")


def _error(message: str, status_code: int = 400):
    return jsonify({"error": message}), status_code


@api_payments_bp.post("/verify")
@login_required
@limiter.limit("20 per hour")
def verify_payment_api():
    payload = request.get_json(silent=True) or {}
    order_id = str(payload.get("order_id") or "").strip()
    tx_hash = str(payload.get("tx_hash") or "").strip()

    if not order_id or not tx_hash:
        return _error("order_id_and_tx_hash_required", 400)

    order = (
        db.session.query(Order)
        .filter(Order.id == order_id, Order.user_id == current_user.id)
        .with_for_update(nowait=False)
        .first()
    )
    if not order:
        return _error("order_not_found", 404)

    if order.status not in {ORDER_STATUS_PENDING_PAYMENT, ORDER_STATUS_PAID}:
        return _error("order_not_awaiting_payment", 409)

    if not (order.required_bnb is not None and str(order.required_bnb) != "0"):
        return _error("order_missing_required_payment_amount", 409)

    existing_tx = Payment.query.filter_by(tx_hash=tx_hash).first()
    if existing_tx and existing_tx.order_id != order.id:
        add_audit_log(
            event_type="payment.tx_reuse_blocked",
            order_id=order.id,
            user_id=current_user.id,
            payload={"tx_hash": tx_hash, "existing_order_id": existing_tx.order_id},
        )
        db.session.commit()
        return _error("tx_hash_already_used", 409)

    verification = verify_bnb_payment(tx_hash=tx_hash, required_bnb=order.required_bnb_decimal)
    if not verification["verified"]:
        add_audit_log(
            event_type="payment.verify_failed",
            order_id=order.id,
            user_id=current_user.id,
            payload={"tx_hash": tx_hash, "reason": verification.get("reason")},
        )
        db.session.commit()
        return _error(verification.get("reason", "payment_verification_failed"), 400)

    payment = existing_tx or Payment(order_id=order.id, chain="BNB", tx_hash=tx_hash)
    payment.amount_bnb = Decimal(verification["amount_bnb"])
    payment.confirmed = True
    payment.confirmed_at = datetime.now(timezone.utc)

    if not existing_tx:
        db.session.add(payment)

    order.tx_hash = tx_hash
    order.status = ORDER_STATUS_PAID

    add_audit_log(
        event_type="payment.confirmed",
        order_id=order.id,
        user_id=current_user.id,
        payload={
            "tx_hash": tx_hash,
            "amount_bnb": verification["amount_bnb"],
            "confirmations": verification["confirmations"],
        },
    )

    db.session.commit()

    enqueue_order_processing(order.id, trigger="payment")

    return jsonify({"order_id": order.id, "status": "paid"})
