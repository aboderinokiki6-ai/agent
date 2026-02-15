from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from flask_login import UserMixin
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB

from .extensions import bcrypt, db


JSONType = JSON().with_variant(JSONB, "postgresql")

ORDER_STATUS_PENDING_PAYMENT = "pending_payment"
ORDER_STATUS_PAID = "paid"
ORDER_STATUS_QUEUED = "queued"
ORDER_STATUS_PROCESSING = "processing"
ORDER_STATUS_AWAITING_DNS = "awaiting_dns_propagation"
ORDER_STATUS_COMPLETED = "completed"
ORDER_STATUS_FAILED = "failed"
ORDER_STATUS_MANUAL = "requires_manual_action"

ORDER_STATUSES = {
    ORDER_STATUS_PENDING_PAYMENT,
    ORDER_STATUS_PAID,
    ORDER_STATUS_QUEUED,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_AWAITING_DNS,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_MANUAL,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    orders = db.relationship("Order", back_populates="user", lazy="dynamic")

    def set_password(self, password: str) -> None:
        self.password_hash = bcrypt.generate_password_hash(password).decode("utf-8")

    def check_password(self, password: str) -> bool:
        return bcrypt.check_password_hash(self.password_hash, password)


class Order(db.Model):
    __tablename__ = "orders"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)

    request_json = db.Column(JSONType, nullable=False)
    status = db.Column(db.String(64), nullable=False, index=True, default=ORDER_STATUS_PENDING_PAYMENT)

    selected_domain = db.Column(db.String(255), nullable=True)
    item_id = db.Column(db.String(255), nullable=True)
    total_cost_usd = db.Column(db.Numeric(10, 2), nullable=True)
    required_bnb = db.Column(db.Numeric(18, 8), nullable=True)
    tx_hash = db.Column(db.String(80), nullable=True, index=True)

    report_json = db.Column(JSONType, nullable=True)
    error_json = db.Column(JSONType, nullable=True)

    workflow_attempts = db.Column(db.Integer, nullable=False, default=0)
    last_step = db.Column(db.String(128), nullable=True)
    dns_recheck_attempts = db.Column(db.Integer, nullable=False, default=0)
    idempotency_key = db.Column(db.String(72), nullable=False, unique=True)

    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    user = db.relationship("User", back_populates="orders")
    payments = db.relationship("Payment", back_populates="order", lazy="dynamic")
    audits = db.relationship("AuditLog", back_populates="order", lazy="dynamic")

    @property
    def required_bnb_decimal(self) -> Decimal:
        if self.required_bnb is None:
            return Decimal("0")
        return Decimal(str(self.required_bnb))


class Payment(db.Model):
    __tablename__ = "payments"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    order_id = db.Column(db.String(36), db.ForeignKey("orders.id"), nullable=False, index=True)

    chain = db.Column(db.String(32), nullable=False, default="BNB")
    tx_hash = db.Column(db.String(80), nullable=False, unique=True, index=True)
    amount_bnb = db.Column(db.Numeric(18, 8), nullable=False)
    confirmed = db.Column(db.Boolean, nullable=False, default=False)
    confirmed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    order = db.relationship("Order", back_populates="payments")


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid4()))
    order_id = db.Column(db.String(36), db.ForeignKey("orders.id"), nullable=True, index=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=True, index=True)
    event_type = db.Column(db.String(128), nullable=False, index=True)
    payload_json = db.Column(JSONType, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    order = db.relationship("Order", back_populates="audits")


def add_audit_log(
    *,
    event_type: str,
    payload: dict,
    order_id: str | None = None,
    user_id: str | None = None,
) -> None:
    db.session.add(
        AuditLog(
            order_id=order_id,
            user_id=user_id,
            event_type=event_type,
            payload_json=payload,
        )
    )
