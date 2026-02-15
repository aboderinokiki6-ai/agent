from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

from flask import Flask, jsonify, redirect, request, url_for
from flask_wtf.csrf import generate_csrf

from .api.orders import api_orders_bp
from .api.payments import api_payments_bp
from .api.status import api_status_bp
from .auth_routes import auth_bp
from .config import Config
from .extensions import bcrypt, csrf, db, limiter, login_manager
from .models import User
from .page_routes import pages_bp


class JsonFormatter(logging.Formatter):
    REDACT_KEYS = {
        "password",
        "password_hash",
        "secret",
        "token",
        "authorization",
        "hostinger_api_token",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra") and isinstance(record.extra, dict):
            payload["extra"] = self._sanitize(record.extra)
        return json.dumps(payload, default=str)

    def _sanitize(self, value):
        if isinstance(value, dict):
            cleaned = {}
            for key, raw in value.items():
                if str(key).lower() in self.REDACT_KEYS:
                    cleaned[key] = "***"
                else:
                    cleaned[key] = self._sanitize(raw)
            return cleaned
        if isinstance(value, list):
            return [self._sanitize(item) for item in value]
        return value


def configure_logging(app: Flask) -> None:
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    app.logger.handlers = [handler]
    app.logger.setLevel(level)


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    return db.session.get(User, user_id)


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(400)
    def bad_request(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "bad_request", "message": str(error)}), 400
        return error

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not_found"}), 404
        return error

    @app.errorhandler(429)
    def rate_limited(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "rate_limited", "message": str(error.description)}), 429
        return error

    @app.errorhandler(500)
    def internal(error):
        app.logger.exception("Unhandled internal error")
        if request.path.startswith("/api/"):
            return jsonify({"error": "internal_server_error"}), 500
        return error



def register_cli(app: Flask) -> None:
    @app.cli.command("create-admin")
    def create_admin() -> None:
        from .models import User

        email = app.config["ADMIN_EMAIL"].strip().lower()
        password = app.config["ADMIN_PASSWORD"]

        if not email or not password:
            print("ADMIN_EMAIL and ADMIN_PASSWORD must be set")
            return

        existing = User.query.filter_by(email=email).first()
        if existing:
            print(f"Admin already exists: {email}")
            return

        user = User(email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        print(f"Created admin user: {email}")


def create_app() -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(Config)
    app.config.setdefault("RATELIMIT_DEFAULT", app.config["API_RATE_LIMIT"])

    configure_logging(app)

    db.init_app(app)
    bcrypt.init_app(app)
    csrf.init_app(app)

    limiter.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = "pages.login_page"

    @login_manager.unauthorized_handler
    def _unauthorized():
        if request.path.startswith("/api/"):
            return jsonify({"error": "unauthorized"}), 401
        return redirect(url_for("pages.login_page"))

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_orders_bp)
    app.register_blueprint(api_payments_bp)
    app.register_blueprint(api_status_bp)

    register_error_handlers(app)
    register_cli(app)

    @app.context_processor
    def inject_csrf_token():
        return {"csrf_token": generate_csrf}

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
