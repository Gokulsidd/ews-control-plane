"""Stripe Checkout integration and constant-time HMAC-SHA256 webhook signature verifier."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

import httpx

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.errors import UnauthorizedError


@dataclass(frozen=True)
class CheckoutSessionResult:
    session_id: str
    checkout_url: str


def build_stripe_signature_header(
    payload_bytes: bytes, secret: str, *, timestamp: int | None = None
) -> str:
    """Compute a standard Stripe-Signature header ('t=...,v1=...') for webhook signing/testing."""
    ts = timestamp or int(time.time())
    signed_payload = f"{ts}.".encode("ascii") + payload_bytes
    sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def verify_stripe_signature(
    payload_bytes: bytes,
    sig_header: str | None,
    secret: str,
    *,
    tolerance_seconds: int = 300,
) -> None:
    """Verify Stripe-Signature HMAC-SHA256 header with replay timestamp tolerance."""
    if not sig_header:
        raise UnauthorizedError(
            "Missing Stripe-Signature header.", code="INVALID_WEBHOOK_SIGNATURE"
        )

    parts: dict[str, list[str]] = {}
    for item in sig_header.split(","):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            parts.setdefault(k, []).append(v)

    timestamps = parts.get("t", [])
    v1_sigs = parts.get("v1", [])
    if not timestamps or not v1_sigs:
        raise UnauthorizedError(
            "Malformed Stripe-Signature header.", code="INVALID_WEBHOOK_SIGNATURE"
        )

    try:
        ts = int(timestamps[0])
    except ValueError as exc:
        raise UnauthorizedError(
            "Invalid timestamp in Stripe-Signature.", code="INVALID_WEBHOOK_SIGNATURE"
        ) from exc

    if abs(int(time.time()) - ts) > tolerance_seconds:
        raise UnauthorizedError(
            "Stripe webhook timestamp outside replay tolerance.",
            code="WEBHOOK_TIMESTAMP_EXPIRED",
        )

    signed_payload = f"{ts}.".encode("ascii") + payload_bytes
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, candidate) for candidate in v1_sigs):
        raise UnauthorizedError(
            "Stripe webhook signature mismatch.", code="INVALID_WEBHOOK_SIGNATURE"
        )


class StripeCheckoutGateway:
    """Creates Stripe Billing Checkout sessions (or deterministic dev checkout URLs)."""

    @classmethod
    async def create_checkout_session(
        cls,
        *,
        subscription_id: str,
        workspace_id: str,
        customer_email: str,
        plan_code: str,
        seats: int,
        currency_code: str,
        total_minor: int,
        billing_interval: str,
    ) -> CheckoutSessionResult:
        settings = get_settings()
        success_url = (
            f"{settings.portal_base_url}/console?checkout=success&workspaceId={workspace_id}"
        )
        cancel_url = f"{settings.portal_base_url}/signup?checkout=cancelled"

        if not settings.stripe_api_key:
            session_id = f"cs_test_{secrets.token_hex(12)}"
            return CheckoutSessionResult(
                session_id=session_id,
                checkout_url=f"{success_url}&sessionId={session_id}&mode=dev_checkout",
            )

        interval_map = {"monthly": "month", "annual": "year"}
        stripe_interval = interval_map.get(billing_interval, "month")

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.stripe.com/v1/checkout/sessions",
                auth=(settings.stripe_api_key, ""),
                data={
                    "mode": "subscription",
                    "customer_email": customer_email,
                    "success_url": success_url,
                    "cancel_url": cancel_url,
                    "client_reference_id": subscription_id,
                    "metadata[subscription_id]": subscription_id,
                    "metadata[workspace_id]": workspace_id,
                    "line_items[0][quantity]": str(seats),
                    "line_items[0][price_data][currency]": currency_code.lower(),
                    "line_items[0][price_data][unit_amount]": str(max(1, total_minor // seats)),
                    "line_items[0][price_data][recurring][interval]": stripe_interval,
                    "line_items[0][price_data][product_data][name]": f"EWS {plan_code.title()}",
                },
            )
            resp.raise_for_status()
            body = resp.json()
            return CheckoutSessionResult(
                session_id=str(body["id"]),
                checkout_url=str(body["url"]),
            )
