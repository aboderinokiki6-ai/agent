from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

import requests
from flask import current_app


RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


@dataclass
class HostingerResponse:
    ok: bool
    status_code: int
    data: dict[str, Any]
    text: str
    headers: dict[str, Any]
    error: str | None = None


class HostingerClient:
    def __init__(self) -> None:
        self.session = requests.Session()

    @property
    def _base_url(self) -> str:
        return current_app.config["HOSTINGER_BASE_URL"].rstrip("/")

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        token = current_app.config.get("HOSTINGER_API_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"

        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        return headers

    def _safe_json(self, response: requests.Response) -> dict:
        try:
            parsed = response.json()
            return parsed if isinstance(parsed, dict) else {"data": parsed}
        except ValueError:
            return {}

    def _dry_run_response(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> HostingerResponse:
        domain = ""
        if json_body:
            domain = str(json_body.get("domain") or "")

        if path.startswith("/api/domains/v1/availability"):
            available = not domain.startswith("taken")
            price = "11.99"
            return HostingerResponse(
                ok=True,
                status_code=200,
                data={"available": available, "price": price, "domain": domain},
                text="",
                headers={},
            )

        if method.upper() == "POST" and path == "/api/domains/v1/portfolio":
            return HostingerResponse(
                ok=True,
                status_code=201,
                data={"status": "created", "domain": domain, "id": "dryrun-portfolio-item"},
                text="",
                headers={},
            )

        if method.upper() == "GET" and path.startswith("/api/domains/v1/portfolio"):
            return HostingerResponse(
                ok=True,
                status_code=200,
                data={"items": [{"domain": domain}] if domain else []},
                text="",
                headers={},
            )

        if path.startswith("/api/dns/v1/zones/"):
            return HostingerResponse(
                ok=True,
                status_code=200,
                data={"status": "updated", "records": json_body.get("records", []) if json_body else []},
                text="",
                headers={},
            )

        return HostingerResponse(ok=True, status_code=200, data={}, text="", headers={})

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> HostingerResponse:
        if current_app.config["DRY_RUN"]:
            return self._dry_run_response(method, path, json_body=json_body or {})

        max_retries = max(int(current_app.config["HOSTINGER_MAX_RETRIES"]), 0)
        timeout = int(current_app.config["HOSTINGER_TIMEOUT_SECONDS"])
        base_backoff = float(current_app.config["HOSTINGER_RETRY_BASE_SECONDS"])

        url = f"{self._base_url}{path}"
        headers = self._headers(idempotency_key=idempotency_key)

        for attempt in range(max_retries + 1):
            try:
                response = self.session.request(
                    method=method.upper(),
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=timeout,
                )
                data = self._safe_json(response)
                text = response.text[:1000]
                correlation_id = (
                    response.headers.get("X-Correlation-ID")
                    or response.headers.get("x-correlation-id")
                    or response.headers.get("X-Request-ID")
                    or response.headers.get("x-request-id")
                )

                if response.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                    delay = (base_backoff * (2 ** attempt)) + random.uniform(0, 0.2)
                    current_app.logger.warning(
                        "Hostinger request retry",
                        extra={
                            "extra": {
                                "path": path,
                                "status_code": response.status_code,
                                "attempt": attempt + 1,
                                "max_retries": max_retries,
                                "correlation_id": correlation_id,
                                "delay_seconds": round(delay, 3),
                            }
                        },
                    )
                    time.sleep(delay)
                    continue

                return HostingerResponse(
                    ok=200 <= response.status_code < 300,
                    status_code=response.status_code,
                    data=data,
                    text=text,
                    headers=dict(response.headers),
                )
            except requests.RequestException as exc:
                if attempt >= max_retries:
                    return HostingerResponse(
                        ok=False,
                        status_code=0,
                        data={},
                        text="",
                        headers={},
                        error=str(exc),
                    )

                delay = (base_backoff * (2 ** attempt)) + random.uniform(0, 0.2)
                current_app.logger.warning(
                    "Hostinger request network retry",
                    extra={
                        "extra": {
                            "path": path,
                            "attempt": attempt + 1,
                            "max_retries": max_retries,
                            "error": str(exc),
                            "delay_seconds": round(delay, 3),
                        }
                    },
                )
                time.sleep(delay)

        return HostingerResponse(
            ok=False,
            status_code=0,
            data={},
            text="",
            headers={},
            error="retry_exhausted",
        )

    def check_domain_availability(self, domain: str) -> dict[str, Any]:
        response = self.request(
            "GET",
            "/api/domains/v1/availability",
            params={"domain": domain},
            json_body={"domain": domain},
        )
        if response.status_code == 404:
            return {
                "ok": False,
                "available": None,
                "price": None,
                "reason": "availability_endpoint_unavailable",
                "raw": response.data,
            }

        return {
            "ok": response.ok,
            "available": response.data.get("available"),
            "price": response.data.get("price"),
            "currency": response.data.get("currency", "usd"),
            "raw": response.data,
            "status_code": response.status_code,
            "error": response.error,
        }

    def purchase_domain(
        self,
        *,
        domain: str,
        item_id: str,
        use_default_whois: bool,
        whois_contact_ids: dict[str, Any] | None,
        payment_method_id: str | None,
        idempotency_key: str,
    ) -> HostingerResponse:
        payload: dict[str, Any] = {
            "domain": domain,
            "item_id": item_id,
        }

        if payment_method_id:
            payload["payment_method_id"] = payment_method_id

        if not use_default_whois and whois_contact_ids:
            payload["whois_contact_ids"] = whois_contact_ids

        return self.request(
            "POST",
            "/api/domains/v1/portfolio",
            json_body=payload,
            idempotency_key=idempotency_key,
        )

    def get_portfolio_items(self, domain: str | None = None) -> HostingerResponse:
        params = {"domain": domain} if domain else None
        return self.request("GET", "/api/domains/v1/portfolio", params=params, json_body={"domain": domain or ""})

    def domain_exists_in_portfolio(self, domain: str) -> tuple[bool, dict]:
        response = self.get_portfolio_items(domain=domain)
        if not response.ok:
            return False, {"status_code": response.status_code, "error": response.error, "raw": response.data}

        items = response.data.get("items") or []
        domain_lower = domain.lower()
        exists = any(str(item.get("domain", "")).lower() == domain_lower for item in items)
        return exists, {"status_code": response.status_code, "count": len(items), "raw": response.data}

    def upsert_dns_records(self, domain: str, records: list[dict[str, Any]]) -> HostingerResponse:
        return self.request(
            "PUT",
            f"/api/dns/v1/zones/{domain}",
            json_body={"records": records},
        )

    def get_dns_records(self, domain: str) -> HostingerResponse:
        return self.request("GET", f"/api/dns/v1/zones/{domain}")
