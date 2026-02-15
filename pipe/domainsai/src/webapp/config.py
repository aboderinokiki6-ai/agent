from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _as_decimal(value: str | None, default: str) -> Decimal:
    raw = value if value is not None else default
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _as_json(value: str | None, default: dict) -> dict:
    if not value:
        return default
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return default
    return parsed if isinstance(parsed, dict) else default


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key")

    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL", "postgresql+psycopg://domainsai:domainsai@localhost:5432/domainsai"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    RQ_QUEUE = os.getenv("RQ_QUEUE", "domainsai")

    SESSION_COOKIE_SECURE = _as_bool(os.getenv("SESSION_COOKIE_SECURE"), False)
    SESSION_COOKIE_HTTPONLY = _as_bool(os.getenv("SESSION_COOKIE_HTTPONLY"), True)
    SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")

    WTF_CSRF_ENABLED = True

    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
    LOGIN_RATE_LIMIT = os.getenv("LOGIN_RATE_LIMIT", "5 per minute")
    API_RATE_LIMIT = os.getenv("API_RATE_LIMIT", "120 per minute")

    PLATFORM_BNB_ADDRESS = os.getenv("PLATFORM_BNB_ADDRESS", "").strip()
    BNB_RPC_URL = os.getenv("BNB_RPC_URL", "https://bsc-dataseed.binance.org/")
    BNB_CONFIRMATIONS = _as_int(os.getenv("BNB_CONFIRMATIONS"), 3)
    BNB_USD_RATE = _as_decimal(os.getenv("BNB_USD_RATE"), "300")

    HOSTINGER_BASE_URL = os.getenv("HOSTINGER_BASE_URL", "https://developers.hostinger.com")
    HOSTINGER_API_TOKEN = os.getenv("HOSTINGER_API_TOKEN", "")
    HOSTINGER_TIMEOUT_SECONDS = _as_int(os.getenv("HOSTINGER_TIMEOUT_SECONDS"), 20)
    HOSTINGER_MAX_RETRIES = _as_int(os.getenv("HOSTINGER_MAX_RETRIES"), 5)
    HOSTINGER_RETRY_BASE_SECONDS = float(os.getenv("HOSTINGER_RETRY_BASE_SECONDS", "1.5"))

    DRY_RUN = _as_bool(os.getenv("DRY_RUN"), True)

    DEFAULT_CURRENCY = os.getenv("DEFAULT_CURRENCY", "usd").lower()
    DEFAULT_PERIOD = os.getenv("DEFAULT_PERIOD", "1y").lower()
    ALLOWED_TLDS = [
        value.strip().lower()
        for value in os.getenv("ALLOWED_TLDS", ".com,.io,.net,.org").split(",")
        if value.strip()
    ]

    HOSTINGER_ITEM_ID_MAP = _as_json(
        os.getenv("HOSTINGER_ITEM_ID_MAP"),
        {
            ".com": {"1y": {"usd": "item-com-1y-usd"}},
            ".io": {"1y": {"usd": "item-io-1y-usd"}},
            ".net": {"1y": {"usd": "item-net-1y-usd"}},
        },
    )

    DNS_RECHECK_MAX_ATTEMPTS = _as_int(os.getenv("DNS_RECHECK_MAX_ATTEMPTS"), 12)
    DNS_RECHECK_DELAY_SECONDS = _as_int(os.getenv("DNS_RECHECK_DELAY_SECONDS"), 300)
    WORKFLOW_LOCK_TTL_SECONDS = _as_int(os.getenv("WORKFLOW_LOCK_TTL_SECONDS"), 900)

    DKIM_SELECTOR = os.getenv("DKIM_SELECTOR", "default")
    DKIM_PUBLIC_KEY = os.getenv("DKIM_PUBLIC_KEY", "replace-with-real-public-key")
    SPF_INCLUDE = os.getenv("SPF_INCLUDE", "include:_spf.hostinger.com")
    DMARC_POLICY = os.getenv("DMARC_POLICY", "none")
    MAILBOX_API_SUPPORTED = _as_bool(os.getenv("MAILBOX_API_SUPPORTED"), False)

    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.com")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "change-me")
