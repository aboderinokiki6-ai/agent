from decimal import Decimal

import pytest

from webapp.services.validation import (
    normalize_brand_name,
    validate_brand_name,
    validate_budget,
    validate_mailboxes,
    validate_tlds,
)


def test_validate_brand_name():
    assert validate_brand_name("Tech Startup")
    assert not validate_brand_name("-")


def test_normalize_brand_name():
    assert normalize_brand_name("Tech Startup") == "techstartup"


def test_validate_mailboxes_dedupes_and_normalizes():
    result = validate_mailboxes(["Info", "support", "info"])
    assert result == ["info", "support"]


def test_validate_budget_rejects_negative():
    with pytest.raises(ValueError):
        validate_budget("-10")


def test_validate_budget_quantizes():
    assert validate_budget("19.999") == Decimal("20.00")


def test_validate_tlds_allowed_only():
    allowed = [".com", ".io"]
    assert validate_tlds([".com", ".io"], allowed) == [".com", ".io"]
    with pytest.raises(ValueError):
        validate_tlds([".xyz"], allowed)
