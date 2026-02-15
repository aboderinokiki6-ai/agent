from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from ..extensions import limiter
from ..models import ORDER_STATUS_AWAITING_DNS, Order, Payment
from ..tasks.jobs import enqueue_dns_recheck


api_status_bp = Blueprint("api_status", __name__, url_prefix="/api")


def _error(message: str, status_code: int = 400):
    return jsonify({"error": message}), status_code


@api_status_bp.get("/orders")
@login_required
def list_orders_api():
    try:
        limit = int(request.args.get("limit", 20))
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 100))

    orders = (
        Order.query.filter_by(user_id=current_user.id)
        .order_by(Order.created_at.desc())
        .limit(limit)
        .all()
    )

    return jsonify(
        {
            "orders": [
                {
                    "id": order.id,
                    "status": order.status,
                    "selected_domain": order.selected_domain,
                    "required_bnb": str(order.required_bnb) if order.required_bnb is not None else None,
                    "created_at": order.created_at.isoformat(),
                    "updated_at": order.updated_at.isoformat(),
                }
                for order in orders
            ]
        }
    )


@api_status_bp.get("/orders/<order_id>")
@login_required
def get_order_api(order_id: str):
    order = Order.query.filter_by(id=order_id, user_id=current_user.id).first()
    if not order:
        return _error("order_not_found", 404)

    payment = Payment.query.filter_by(order_id=order.id, confirmed=True).order_by(Payment.created_at.desc()).first()

    return jsonify(
        {
            "order_id": order.id,
            "status": order.status,
            "selected_domain": order.selected_domain,
            "item_id": order.item_id,
            "total_cost_usd": str(order.total_cost_usd) if order.total_cost_usd is not None else None,
            "required_bnb": str(order.required_bnb) if order.required_bnb is not None else None,
            "tx_hash": order.tx_hash,
            "report": order.report_json,
            "errors": order.error_json,
            "workflow_attempts": order.workflow_attempts,
            "last_step": order.last_step,
            "dns_recheck_attempts": order.dns_recheck_attempts,
            "payment": {
                "confirmed": bool(payment.confirmed) if payment else False,
                "tx_hash": payment.tx_hash if payment else None,
                "amount_bnb": str(payment.amount_bnb) if payment and payment.amount_bnb is not None else None,
                "confirmed_at": payment.confirmed_at.isoformat() if payment and payment.confirmed_at else None,
            },
            "payment_instructions": {
                "to": current_app.config["PLATFORM_BNB_ADDRESS"],
                "confirmations": current_app.config["BNB_CONFIRMATIONS"],
            },
        }
    )


@api_status_bp.post("/orders/<order_id>/recheck-dns")
@login_required
@limiter.limit("30 per hour")
def recheck_dns_api(order_id: str):
    order = Order.query.filter_by(id=order_id, user_id=current_user.id).first()
    if not order:
        return _error("order_not_found", 404)

    if order.status != ORDER_STATUS_AWAITING_DNS:
        return _error("order_not_awaiting_dns_propagation", 409)

    enqueue_dns_recheck(order.id)
    return jsonify({"order_id": order.id, "status": order.status, "queued": True})
