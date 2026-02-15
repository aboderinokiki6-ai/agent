from __future__ import annotations

import re
from decimal import Decimal, ROUND_UP

from flask import current_app
from web3 import Web3
from web3.exceptions import TransactionNotFound


TX_HASH_RE = re.compile(r"^0x[a-fA-F0-9]{64}$")


def calculate_required_bnb(budget_usd: Decimal) -> Decimal:
    rate = Decimal(str(current_app.config["BNB_USD_RATE"]))
    if rate <= 0:
        raise ValueError("invalid_bnb_usd_rate")
    # Round up to avoid under-collection due to decimal truncation.
    return (budget_usd / rate).quantize(Decimal("0.00000001"), rounding=ROUND_UP)


def _normalize_address(address: str | None) -> str:
    return (address or "").strip().lower()


def verify_bnb_payment(tx_hash: str, required_bnb: Decimal) -> dict:
    if not TX_HASH_RE.fullmatch((tx_hash or "").strip()):
        return {
            "verified": False,
            "reason": "invalid_tx_hash",
            "amount_bnb": "0",
            "confirmations": 0,
        }

    tx_hash = tx_hash.strip()

    if current_app.config["DRY_RUN"]:
        return {
            "verified": True,
            "reason": "dry_run",
            "amount_bnb": str(required_bnb),
            "confirmations": current_app.config["BNB_CONFIRMATIONS"],
        }

    provider = Web3.HTTPProvider(current_app.config["BNB_RPC_URL"])
    web3 = Web3(provider)

    if not web3.is_connected():
        return {
            "verified": False,
            "reason": "rpc_unavailable",
            "amount_bnb": "0",
            "confirmations": 0,
        }

    platform_address = _normalize_address(current_app.config["PLATFORM_BNB_ADDRESS"])
    if not platform_address:
        return {
            "verified": False,
            "reason": "platform_address_not_configured",
            "amount_bnb": "0",
            "confirmations": 0,
        }

    try:
        tx = web3.eth.get_transaction(tx_hash)
    except TransactionNotFound:
        return {
            "verified": False,
            "reason": "tx_not_found",
            "amount_bnb": "0",
            "confirmations": 0,
        }

    tx_to = _normalize_address(tx.get("to"))
    if tx_to != platform_address:
        return {
            "verified": False,
            "reason": "invalid_recipient",
            "amount_bnb": str(Decimal(web3.from_wei(tx["value"], "ether"))),
            "confirmations": 0,
        }

    amount_bnb = Decimal(str(web3.from_wei(tx["value"], "ether"))).quantize(Decimal("0.00000001"))
    if amount_bnb < required_bnb:
        return {
            "verified": False,
            "reason": "insufficient_amount",
            "amount_bnb": str(amount_bnb),
            "confirmations": 0,
        }

    if tx.get("blockNumber") is None:
        confirmations = 0
    else:
        current_block = web3.eth.block_number
        confirmations = max((current_block - tx["blockNumber"]) + 1, 0)

    minimum_confirmations = current_app.config["BNB_CONFIRMATIONS"]
    if confirmations < minimum_confirmations:
        return {
            "verified": False,
            "reason": "insufficient_confirmations",
            "amount_bnb": str(amount_bnb),
            "confirmations": confirmations,
        }

    return {
        "verified": True,
        "reason": "confirmed",
        "amount_bnb": str(amount_bnb),
        "confirmations": confirmations,
    }
