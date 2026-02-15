from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import dns.resolver
from flask import current_app

from .hostinger_client import HostingerClient
from .validation import normalize_brand_name


class HostingerService:
    def __init__(self) -> None:
        self.client = HostingerClient()

    def build_candidate_domains(self, brand_name: str, tlds: list[str]) -> list[str]:
        slug = normalize_brand_name(brand_name)
        candidates = []
        for tld in tlds:
            candidates.append(f"{slug}{tld}")
        return candidates

    def choose_best_domain(self, brand_name: str, tlds: list[str]) -> dict[str, Any]:
        candidates = self.build_candidate_domains(brand_name, tlds)
        availability = []

        for domain in candidates:
            result = self.client.check_domain_availability(domain)
            availability.append(
                {
                    "domain": domain,
                    "available": result.get("available"),
                    "price": result.get("price"),
                    "raw": result,
                }
            )

        available_items = [item for item in availability if item.get("available") is True]

        if not available_items:
            return {
                "selected_domain": None,
                "price": None,
                "availability": availability,
                "reason": "no_available_domains",
            }

        def sort_key(item: dict[str, Any]):
            raw_price = item.get("price")
            if raw_price in (None, ""):
                return (Decimal("999999"), item["domain"])
            try:
                price = Decimal(str(raw_price))
            except (InvalidOperation, ValueError):
                price = Decimal("999999")
            return (price, item["domain"])

        with_price = [item for item in available_items if item.get("price") not in (None, "")]
        if with_price:
            selected = sorted(with_price, key=sort_key)[0]
        else:
            selected = available_items[0]

        return {
            "selected_domain": selected["domain"],
            "price": selected.get("price"),
            "availability": availability,
            "reason": "selected",
        }

    def resolve_item_id(self, tld: str, period: str, currency: str) -> str | None:
        mapping = current_app.config["HOSTINGER_ITEM_ID_MAP"]
        tld_map = mapping.get(tld.lower())
        if not isinstance(tld_map, dict):
            return None

        period_map = tld_map.get(period.lower())
        if not isinstance(period_map, dict):
            return None

        item_id = period_map.get(currency.lower())
        if not item_id:
            return None

        return str(item_id)

    def purchase_domain_with_reconciliation(
        self,
        *,
        domain: str,
        item_id: str,
        use_default_whois: bool,
        whois_contact_ids: dict[str, Any] | None,
        payment_method_id: str | None,
        idempotency_key: str,
    ) -> dict[str, Any]:
        response = self.client.purchase_domain(
            domain=domain,
            item_id=item_id,
            use_default_whois=use_default_whois,
            whois_contact_ids=whois_contact_ids,
            payment_method_id=payment_method_id,
            idempotency_key=idempotency_key,
        )

        if response.ok:
            return {
                "state": "done",
                "status_code": response.status_code,
                "response": response.data,
            }

        if response.status_code in {408, 504, 0}:
            exists, recon = self.client.domain_exists_in_portfolio(domain)
            if exists:
                return {
                    "state": "reconciled",
                    "status_code": response.status_code,
                    "response": response.data,
                    "reconciliation": recon,
                }

            return {
                "state": "manual_required",
                "status_code": response.status_code,
                "response": response.data,
                "reconciliation": recon,
                "manual_steps": [
                    "Open Hostinger hPanel and verify whether the domain purchase exists.",
                    "If the domain was purchased, update order status manually to completed.",
                    "If not purchased, retry from the order detail page after confirmation.",
                ],
            }

        return {
            "state": "failed",
            "status_code": response.status_code,
            "response": response.data,
            "error": response.error,
        }

    def build_email_dns_records(self, domain: str) -> list[dict[str, Any]]:
        selector = current_app.config["DKIM_SELECTOR"]
        dkim_public_key = current_app.config["DKIM_PUBLIC_KEY"]
        spf_include = current_app.config["SPF_INCLUDE"]
        dmarc_policy = current_app.config["DMARC_POLICY"]

        return [
            {"type": "MX", "name": "@", "priority": 10, "value": "mx1.hostinger.com", "ttl": 300},
            {"type": "MX", "name": "@", "priority": 20, "value": "mx2.hostinger.com", "ttl": 300},
            {"type": "TXT", "name": "@", "value": f"v=spf1 {spf_include} ~all", "ttl": 300},
            {
                "type": "TXT",
                "name": f"{selector}._domainkey",
                "value": f"v=DKIM1; k=rsa; p={dkim_public_key}",
                "ttl": 300,
            },
            {
                "type": "TXT",
                "name": "_dmarc",
                "value": f"v=DMARC1; p={dmarc_policy}; rua=mailto:dmarc@{domain}",
                "ttl": 300,
            },
        ]

    def configure_dns_for_email(self, domain: str) -> dict[str, Any]:
        records = self.build_email_dns_records(domain)
        response = self.client.upsert_dns_records(domain=domain, records=records)
        return {
            "ok": response.ok,
            "status_code": response.status_code,
            "records": records,
            "response": response.data,
            "error": response.error,
        }

    def verify_dns_records(self, domain: str) -> dict[str, Any]:
        if current_app.config["DRY_RUN"]:
            return {
                "ok": True,
                "details": {
                    "mx_found": True,
                    "spf_found": True,
                    "dmarc_found": True,
                },
            }

        resolver = dns.resolver.Resolver()
        result = {
            "mx_found": False,
            "spf_found": False,
            "dmarc_found": False,
            "errors": [],
        }

        try:
            mx_answers = resolver.resolve(domain, "MX")
            result["mx_found"] = len(mx_answers) > 0
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"mx_lookup_failed: {exc}")

        try:
            txt_answers = resolver.resolve(domain, "TXT")
            txt_values = [
                b"".join(answer.strings).decode("utf-8", errors="ignore")
                for answer in txt_answers
            ]
            result["spf_found"] = any(value.startswith("v=spf1") for value in txt_values)
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"txt_lookup_failed: {exc}")

        try:
            dmarc_answers = resolver.resolve(f"_dmarc.{domain}", "TXT")
            dmarc_values = [
                b"".join(answer.strings).decode("utf-8", errors="ignore")
                for answer in dmarc_answers
            ]
            result["dmarc_found"] = any(value.startswith("v=DMARC1") for value in dmarc_values)
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(f"dmarc_lookup_failed: {exc}")

        return {"ok": all([result["mx_found"], result["spf_found"], result["dmarc_found"]]), "details": result}

    def mailbox_api_supported(self) -> bool:
        return bool(current_app.config["MAILBOX_API_SUPPORTED"])

    def manual_mailbox_steps(self, domain: str, mailboxes: list[str]) -> list[str]:
        mailbox_list = ", ".join(f"{mailbox}@{domain}" for mailbox in mailboxes)
        return [
            "Mailbox API is not enabled for this account.",
            f"Create mailboxes manually in Hostinger Email panel: {mailbox_list}",
            "After creation, test inbound/outbound mail and mark order complete.",
        ]
