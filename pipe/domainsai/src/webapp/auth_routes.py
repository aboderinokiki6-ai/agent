from __future__ import annotations

from email_validator import EmailNotValidError, validate_email
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required, login_user, logout_user

from .extensions import limiter
from .models import User, add_audit_log, db


auth_bp = Blueprint("auth", __name__)


def _json_error(message: str, status_code: int = 400):
    return jsonify({"error": message}), status_code


@auth_bp.post("/api/auth/register")
@limiter.limit("10 per hour")
def register_api():
    payload = request.get_json(silent=True) or {}

    raw_email = (payload.get("email") or "").strip().lower()
    password = (payload.get("password") or "").strip()

    if not raw_email or not password:
        return _json_error("email_and_password_required", 400)

    if len(password) < 10:
        return _json_error("password_too_short", 400)

    try:
        email = validate_email(raw_email, check_deliverability=False).email
    except EmailNotValidError:
        return _json_error("invalid_email", 400)

    existing = User.query.filter_by(email=email).first()
    if existing:
        return _json_error("email_already_registered", 409)

    user = User(email=email)
    user.set_password(password)

    db.session.add(user)
    db.session.flush()
    add_audit_log(event_type="user.registered", payload={"email": email}, user_id=user.id)
    db.session.commit()

    login_user(user)
    return jsonify({"ok": True, "user": {"id": user.id, "email": user.email}}), 201


@auth_bp.post("/api/auth/login")
@limiter.limit(lambda: current_app.config["LOGIN_RATE_LIMIT"])
def login_api():
    payload = request.get_json(silent=True) or {}
    raw_email = (payload.get("email") or "").strip().lower()
    password = (payload.get("password") or "").strip()

    if not raw_email or not password:
        return _json_error("email_and_password_required", 400)

    user = User.query.filter_by(email=raw_email).first()
    if not user or not user.check_password(password):
        return _json_error("invalid_credentials", 401)

    login_user(user)
    add_audit_log(
        event_type="user.logged_in",
        payload={"email": user.email, "ip": request.remote_addr},
        user_id=user.id,
    )
    db.session.commit()

    return jsonify({"ok": True, "user": {"id": user.id, "email": user.email}})


@auth_bp.post("/api/auth/logout")
@login_required
def logout_api():
    add_audit_log(
        event_type="user.logged_out",
        payload={"email": current_user.email, "ip": request.remote_addr},
        user_id=current_user.id,
    )
    db.session.commit()
    logout_user()
    return jsonify({"ok": True})


@auth_bp.get("/api/auth/session")
def session_api():
    if not current_user.is_authenticated:
        return jsonify({"authenticated": False})

    return jsonify(
        {
            "authenticated": True,
            "user": {
                "id": current_user.id,
                "email": current_user.email,
            },
        }
    )
