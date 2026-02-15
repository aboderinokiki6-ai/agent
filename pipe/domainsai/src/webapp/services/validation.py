from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


BRAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\- ]{1,62}[A-Za-z0-9]$")
MAILBOX_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")
TLD_RE = re.compile(r"^\.[a-z]{2,20}$")


def normalize_brand_name(value: str) -> str:
    return re.sub(r"\s+", "", value.strip()).lower()


def validate_brand_name(value: str) -> bool:
    if not value:
        return False
    return bool(BRAND_RE.fullmatch(value.strip()))


def validate_tlds(values: list[str], allowed_tlds: list[str]) -> list[str]:
    if not isinstance(values, list) or not values:
        raise ValueError("tlds_required")

    normalized = []
    allowed = {tld.lower() for tld in allowed_tlds}
    for raw in values:
        tld = str(raw).strip().lower()
        if not TLD_RE.fullmatch(tld):
            raise ValueError("invalid_tld")
        if tld not in allowed:
            raise ValueError("tld_not_allowed")
        if tld not in normalized:
            normalized.append(tld)

    if not normalized:
        raise ValueError("tlds_required")
    return normalized


def validate_mailboxes(values: list[str]) -> list[str]:
    if not isinstance(values, list) or not values:
        raise ValueError("mailboxes_required")

    normalized = []
    for raw in values:
        mailbox = str(raw).strip().lower()
        if not MAILBOX_RE.fullmatch(mailbox):
            raise ValueError("invalid_mailbox")
        if mailbox not in normalized:
            normalized.append(mailbox)

    if not normalized:
        raise ValueError("mailboxes_required")
    return normalized


def validate_budget(value) -> Decimal:
    try:
        budget = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("invalid_budget")

    if budget <= 0:
        raise ValueError("invalid_budget")
    if budget > Decimal("100000"):
        raise ValueError("budget_too_large")

    return budget.quantize(Decimal("0.01"))


def validate_period(value: str, allowed_periods: set[str] | None = None) -> str:
    period = (value or "1y").strip().lower()
    allowed = allowed_periods or {"1y", "2y"}
    if period not in allowed:
        raise ValueError("invalid_period")
    return period


def validate_currency(value: str, allowed_currencies: set[str] | None = None) -> str:
    currency = (value or "usd").strip().lower()
    allowed = allowed_currencies or {"usd"}
    if currency not in allowed:
        raise ValueError("invalid_currency")
    return currency
