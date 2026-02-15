from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import current_app
from redis import Redis

from ..extensions import db
from ..models import (
    ORDER_STATUS_AWAITING_DNS,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_MANUAL,
    ORDER_STATUS_PAID,
    ORDER_STATUS_PENDING_PAYMENT,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_QUEUED,
    Order,
    add_audit_log,
)
from .hostinger_service import HostingerService
from .locks import order_lock


RETRYABLE_HTTP_CODES = {0, 429, 500, 502, 503, 504}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _coerce_decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None


def _report(order: Order) -> dict:
    data = order.report_json if isinstance(order.report_json, dict) else {}
    data.setdefault("steps", {})
    data.setdefault("manual_actions", [])
    data.setdefault("events", [])
    return data


def _set_step(report: dict, step: str, status: str, details: dict | None = None) -> None:
    report["steps"][step] = {
        "status": status,
        "updated_at": _utcnow_iso(),
        "details": details or {},
    }


def _record_event(report: dict, event: str, details: dict | None = None) -> None:
    report["events"].append(
        {
            "event": event,
            "created_at": _utcnow_iso(),
            "details": details or {},
        }
    )


def _should_skip_step(report: dict, step: str) -> bool:
    step_data = report.get("steps", {}).get(step, {})
    return step_data.get("status") == "done"


def process_order_workflow(order_id: str, trigger: str = "payment") -> None:
    redis_conn = Redis.from_url(current_app.config["REDIS_URL"])
    lock_ttl = int(current_app.config["WORKFLOW_LOCK_TTL_SECONDS"])

    with order_lock(redis_conn, order_id=order_id, ttl_seconds=lock_ttl) as acquired:
        if not acquired:
            current_app.logger.warning(
                "Order lock busy",
                extra={"extra": {"order_id": order_id, "trigger": trigger}},
            )
            return

        order = (
            db.session.query(Order)
            .filter(Order.id == order_id)
            .with_for_update(nowait=False)
            .first()
        )

        if not order:
            return

        if order.status == ORDER_STATUS_PENDING_PAYMENT:
            return

        if order.status in {ORDER_STATUS_COMPLETED, ORDER_STATUS_MANUAL} and trigger != "dns_recheck":
            return

        report = _report(order)
        service = HostingerService()

        order.workflow_attempts += 1
        order.status = ORDER_STATUS_PROCESSING
        order.error_json = None
        order.last_step = "start"
        _record_event(report, "workflow_started", {"attempt": order.workflow_attempts, "trigger": trigger})

        request_json = order.request_json or {}
        brand_name = str(request_json.get("brand_name", ""))
        tlds = list(request_json.get("tlds") or [])
        mailboxes = list(request_json.get("mailboxes") or [])
        period = str(request_json.get("period") or current_app.config["DEFAULT_PERIOD"]).lower()
        currency = str(request_json.get("currency") or current_app.config["DEFAULT_CURRENCY"]).lower()
        use_default_whois = bool(request_json.get("use_default_whois", True))
        whois_contact_ids = request_json.get("whois_contact_ids")
        payment_method_id = request_json.get("payment_method_id")

        try:
            if not _should_skip_step(report, "select_domain"):
                order.last_step = "select_domain"
                selected = service.choose_best_domain(brand_name, tlds)
                if not selected.get("selected_domain"):
                    order.status = ORDER_STATUS_FAILED
                    order.error_json = {
                        "reason": "no_available_domain",
                        "availability": selected.get("availability"),
                    }
                    _set_step(report, "select_domain", "failed", order.error_json)
                    _record_event(report, "workflow_failed", order.error_json)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.failed",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=order.error_json,
                    )
                    db.session.commit()
                    return

                order.selected_domain = selected["selected_domain"]
                selected_price = _coerce_decimal(selected.get("price"))
                if selected_price is not None:
                    order.total_cost_usd = selected_price
                _set_step(
                    report,
                    "select_domain",
                    "done",
                    {
                        "selected_domain": order.selected_domain,
                        "price": str(order.total_cost_usd) if order.total_cost_usd is not None else None,
                        "availability": selected.get("availability"),
                    },
                )

            if not _should_skip_step(report, "resolve_item_id"):
                order.last_step = "resolve_item_id"
                domain_tld = "." + order.selected_domain.split(".")[-1]
                item_id = service.resolve_item_id(domain_tld, period, currency)
                if not item_id:
                    message = {
                        "reason": "missing_item_id_mapping",
                        "domain_tld": domain_tld,
                        "period": period,
                        "currency": currency,
                        "manual_steps": [
                            "Add HOSTINGER_ITEM_ID_MAP entry in .env for this TLD/period/currency.",
                            "Retry order workflow from the order detail page.",
                        ],
                    }
                    order.status = ORDER_STATUS_MANUAL
                    order.error_json = message
                    report["manual_actions"].extend(message["manual_steps"])
                    _set_step(report, "resolve_item_id", "manual_required", message)
                    _record_event(report, "workflow_manual_action", message)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.manual_required",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=message,
                    )
                    db.session.commit()
                    return

                order.item_id = item_id
                _set_step(
                    report,
                    "resolve_item_id",
                    "done",
                    {"item_id": item_id, "domain": order.selected_domain},
                )

            if not _should_skip_step(report, "purchase_domain"):
                order.last_step = "purchase_domain"
                purchase = service.purchase_domain_with_reconciliation(
                    domain=order.selected_domain,
                    item_id=order.item_id,
                    use_default_whois=use_default_whois,
                    whois_contact_ids=whois_contact_ids,
                    payment_method_id=payment_method_id,
                    idempotency_key=order.idempotency_key,
                )

                if purchase["state"] in {"done", "reconciled"}:
                    _set_step(report, "purchase_domain", "done", purchase)
                elif purchase["state"] == "manual_required":
                    order.status = ORDER_STATUS_MANUAL
                    order.error_json = {
                        "reason": "purchase_timeout_requires_reconciliation",
                        "details": purchase,
                    }
                    report["manual_actions"].extend(purchase.get("manual_steps", []))
                    _set_step(report, "purchase_domain", "manual_required", purchase)
                    _record_event(report, "workflow_manual_action", order.error_json)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.manual_required",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=order.error_json,
                    )
                    db.session.commit()
                    return
                else:
                    status_code = int(purchase.get("status_code") or 0)
                    if status_code in RETRYABLE_HTTP_CODES and order.workflow_attempts < 5:
                        from ..tasks.jobs import enqueue_order_processing

                        order.status = ORDER_STATUS_QUEUED
                        _set_step(
                            report,
                            "purchase_domain",
                            "retrying",
                            {
                                "attempt": order.workflow_attempts,
                                "status_code": status_code,
                                "error": purchase.get("error"),
                            },
                        )
                        order.report_json = report
                        db.session.commit()
                        enqueue_order_processing(
                            order.id,
                            trigger="retry",
                            delay_seconds=60 * order.workflow_attempts,
                        )
                        return

                    order.status = ORDER_STATUS_FAILED
                    order.error_json = {
                        "reason": "purchase_failed",
                        "details": purchase,
                    }
                    _set_step(report, "purchase_domain", "failed", order.error_json)
                    _record_event(report, "workflow_failed", order.error_json)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.failed",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=order.error_json,
                    )
                    db.session.commit()
                    return

            if not _should_skip_step(report, "configure_dns"):
                order.last_step = "configure_dns"
                dns_config = service.configure_dns_for_email(order.selected_domain)
                if not dns_config["ok"]:
                    status_code = int(dns_config.get("status_code") or 0)
                    if status_code in RETRYABLE_HTTP_CODES and order.workflow_attempts < 5:
                        from ..tasks.jobs import enqueue_order_processing

                        order.status = ORDER_STATUS_QUEUED
                        _set_step(
                            report,
                            "configure_dns",
                            "retrying",
                            {
                                "attempt": order.workflow_attempts,
                                "status_code": status_code,
                                "error": dns_config.get("error"),
                            },
                        )
                        order.report_json = report
                        db.session.commit()
                        enqueue_order_processing(
                            order.id,
                            trigger="retry",
                            delay_seconds=60 * order.workflow_attempts,
                        )
                        return

                    order.status = ORDER_STATUS_FAILED
                    order.error_json = {
                        "reason": "dns_configuration_failed",
                        "details": dns_config,
                    }
                    _set_step(report, "configure_dns", "failed", order.error_json)
                    _record_event(report, "workflow_failed", order.error_json)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.failed",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=order.error_json,
                    )
                    db.session.commit()
                    return

                _set_step(report, "configure_dns", "done", dns_config)

            order.last_step = "verify_dns"
            dns_verify = service.verify_dns_records(order.selected_domain)
            if dns_verify["ok"]:
                _set_step(report, "verify_dns", "done", dns_verify)
            else:
                order.dns_recheck_attempts += 1
                max_attempts = int(current_app.config["DNS_RECHECK_MAX_ATTEMPTS"])
                delay_seconds = int(current_app.config["DNS_RECHECK_DELAY_SECONDS"])

                details = {
                    "attempt": order.dns_recheck_attempts,
                    "max_attempts": max_attempts,
                    "next_retry_at": (
                        datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
                    ).isoformat(),
                    "dns": dns_verify,
                }

                _set_step(report, "verify_dns", "pending", details)
                order.status = ORDER_STATUS_AWAITING_DNS
                order.error_json = {
                    "reason": "dns_propagation_pending",
                    "details": details,
                }
                order.report_json = report

                add_audit_log(
                    event_type="workflow.awaiting_dns",
                    order_id=order.id,
                    user_id=order.user_id,
                    payload=details,
                )

                db.session.commit()

                if order.dns_recheck_attempts < max_attempts:
                    from ..tasks.jobs import enqueue_dns_recheck

                    enqueue_dns_recheck(order.id, delay_seconds=delay_seconds)
                return

            if not _should_skip_step(report, "mailbox_provisioning"):
                order.last_step = "mailbox_provisioning"
                if not service.mailbox_api_supported():
                    manual_steps = service.manual_mailbox_steps(order.selected_domain, mailboxes)
                    report["manual_actions"].extend(manual_steps)
                    _set_step(
                        report,
                        "mailbox_provisioning",
                        "manual_required",
                        {"manual_steps": manual_steps},
                    )
                    order.status = ORDER_STATUS_MANUAL
                    order.error_json = {
                        "reason": "mailbox_api_not_supported",
                        "manual_steps": manual_steps,
                    }
                    _record_event(report, "workflow_manual_action", order.error_json)
                    order.report_json = report
                    add_audit_log(
                        event_type="workflow.manual_required",
                        order_id=order.id,
                        user_id=order.user_id,
                        payload=order.error_json,
                    )
                    db.session.commit()
                    return

                _set_step(
                    report,
                    "mailbox_provisioning",
                    "done",
                    {"mailboxes": mailboxes, "provider": "hostinger"},
                )

            order.last_step = "generate_report"
            _set_step(
                report,
                "generate_report",
                "done",
                {
                    "selected_domain": order.selected_domain,
                    "status": "completed",
                },
            )
            _record_event(report, "workflow_completed", {"order_id": order.id})

            order.status = ORDER_STATUS_COMPLETED
            order.error_json = None
            order.report_json = report

            add_audit_log(
                event_type="workflow.completed",
                order_id=order.id,
                user_id=order.user_id,
                payload={"selected_domain": order.selected_domain},
            )
            db.session.commit()
        except Exception as exc:  # noqa: BLE001
            current_app.logger.exception(
                "Order workflow failed unexpectedly",
                extra={"extra": {"order_id": order.id, "step": order.last_step, "error": str(exc)}},
            )
            order.status = ORDER_STATUS_FAILED
            order.error_json = {
                "reason": "unhandled_exception",
                "message": str(exc),
                "step": order.last_step,
            }
            _set_step(report, order.last_step or "unknown", "failed", order.error_json)
            _record_event(report, "workflow_failed", order.error_json)
            order.report_json = report
            add_audit_log(
                event_type="workflow.failed",
                order_id=order.id,
                user_id=order.user_id,
                payload=order.error_json,
            )
            db.session.commit()
