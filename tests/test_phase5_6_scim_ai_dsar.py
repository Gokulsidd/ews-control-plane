"""Phase 5 & 6 tests: SCIM 2.0, PII Scrubber, Hybrid-RAG Chatbot, Ops Copilot & DSAR."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from tests.conftest import auth_headers_for

from ews_control_plane.core.db import DatabaseManager
from ews_control_plane.domains.ai_platform.pii_scrubber import scrub_pii
from ews_control_plane.domains.workspaces_fleet.adapters import (
    MockDataPlaneAdapter,
    set_data_plane_adapter_override,
)


def test_pii_scrubber_redacts_secrets_and_personal_data() -> None:
    raw = (
        "Contact jane.doe@acme.com or +91-98765-43210 about key EWS-ABCD-1234-EFGH "
        "and GSTIN 27AABCB1234F1Z5 wire UTR-HDFC-887766"
    )
    res = scrub_pii(raw)
    assert "jane.doe@acme.com" not in res.redacted_text
    assert "98765" not in res.redacted_text
    assert "EWS-ABCD-1234-EFGH" not in res.redacted_text
    assert "27AABCB1234F1Z5" not in res.redacted_text
    assert "UTR-HDFC-887766" not in res.redacted_text
    assert set(res.redacted_types) >= {"EMAIL", "PHONE", "LICENSE_KEY", "GSTIN", "BANK_REF"}


async def _auth_customer(client: AsyncClient, email: str, name: str) -> tuple[str, dict[str, str]]:
    send = await client.post(
        "/api/v1/auth/otp/send",
        json={"email": email, "fullName": name, "purpose": "signup"},
    )
    cid, code = send.json()["challengeId"], send.json()["devCode"]
    ver = await client.post(
        "/api/v1/auth/otp/verify",
        json={"challengeId": cid, "email": email, "code": code, "fullName": name},
    )
    return ver.json()["userId"], {"Authorization": f"Bearer {ver.json()['accessToken']}"}


@pytest.mark.asyncio
async def test_scim_v2_provisioning_seat_cap_and_instant_offboarding(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client
    set_data_plane_adapter_override(MockDataPlaneAdapter(workspace_domain="eu.ews.xectec.in"))

    try:
        _, cust_headers = await _auth_customer(client, "admin@eurocorp.de", "Hans Admin")

        # Create 2-seat Enterprise Net-30 workspace cleanly via PLG Free (1 seat) then test cap
        signup = await client.post(
            "/api/v1/plg/signup",
            headers=cust_headers,
            json={
                "organizationName": "EuroCorp GmbH",
                "countryCode": "DE",
                "workspaceSlug": "eurocorp-de",
                "cellCode": "eu-fra-01",
                "residencyZone": "EU-GDPR",
                "planCode": "free",
                "seats": 1,
            },
        )
        ws_id = signup.json()["workspaceId"]

        # Create SCIM 2.0 Bearer token
        tok_resp = await client.post(
            f"/api/v1/console/workspaces/{ws_id}/scim-tokens", headers=cust_headers
        )
        assert tok_resp.status_code == 201
        scim_headers = {"Authorization": f"Bearer {tok_resp.json()['rawToken']}"}

        # List existing SCIM users (founder is already occupying 1/1 seat!)
        scim_list = await client.get("/scim/v2/Users", headers=scim_headers)
        assert scim_list.status_code == 200
        assert scim_list.json()["totalResults"] == 1
        founder_id = scim_list.json()["Resources"][0]["id"]

        # Attempt SCIM POST new active user when 1/1 seat full -> 403 SEAT_LIMIT_REACHED
        seat_full = await client.post(
            "/scim/v2/Users",
            headers=scim_headers,
            json={
                "userName": "new.hire@eurocorp.de",
                "name": {"formatted": "New Hire"},
                "active": True,
            },
        )
        assert seat_full.status_code == 403
        assert seat_full.json()["code"] == "SEAT_LIMIT_REACHED"

        # SCIM PATCH offboards founder (active=false) -> frees 1 seat!
        offboard = await client.patch(
            f"/scim/v2/Users/{founder_id}",
            headers=scim_headers,
            json={"Operations": [{"op": "replace", "path": "active", "value": False}]},
        )
        assert offboard.status_code == 200
        assert offboard.json()["active"] is False

        # Now SCIM POST new active user SUCCEEDS using the freed seat!
        created = await client.post(
            "/scim/v2/Users",
            headers=scim_headers,
            json={
                "externalId": "entra-ext-002",
                "userName": "new.hire@eurocorp.de",
                "name": {"formatted": "New Hire"},
                "active": True,
            },
        )
        assert created.status_code == 201
        assert created.json()["userName"] == "new.hire@eurocorp.de"
        assert created.json()["active"] is True
    finally:
        set_data_plane_adapter_override(None)


@pytest.mark.asyncio
async def test_ai_portal_hybrid_rag_chatbot_escalation_and_ops_copilot(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client

    # 1. Portal Chatbot: Hybrid RAG + live USD catalog pricing + PII redaction + allowlisted CTAs
    chat = await client.post(
        "/api/v1/ai/portal/chat",
        json={
            "message": "What is the Bronze plan price? My email is leak@example.com",
            "locale": "en",
            "currencyCode": "USD",
        },
    )
    assert chat.status_code == 200
    body = chat.json()
    assert "EMAIL" in body["redactedPiiTypes"]
    assert "Bronze" in body["reply"]
    assert "24.00" in body["reply"]  # Live catalog price grounded (zero hallucination!)
    assert len(body["citations"]) >= 1
    assert all(c["href"].startswith("/") for c in body["ctaActions"])

    # CSAT feedback + Sales escalation
    fb = await client.post(
        "/api/v1/ai/portal/feedback", json={"messageId": body["messageId"], "score": 1}
    )
    assert fb.status_code == 200

    esc = await client.post(
        "/api/v1/ai/portal/escalate",
        json={
            "conversationId": body["conversationId"],
            "leadName": "Arjun Enterprise",
            "leadEmail": "arjun@bigbank.in",
            "leadCompany": "BigBank India",
            "countryCode": "IN",
            "summary": "Interested in 200-seat Gold dedicated cloud in Mumbai.",
        },
    )
    assert esc.status_code == 201

    # 2. Enterprise Ops Copilot: KYC Risk Scan, Activity Summary & Grounded HITL Draft Reply
    _, buyer_headers = await _auth_customer(client, "risk@mailinator.com", "Risk Buyer")
    super_headers = auth_headers_for(entra_oid="dev-super-admin-oid", email="superadmin@xectec.in")

    intake = await client.post(
        "/api/v1/enterprise/intake",
        headers=buyer_headers,
        json={
            "organizationName": "Risky Disposable Org",
            "countryCode": "US",
            "workspaceSlug": "risky-org",
            "cellCode": "us-east-01",
            "residencyZone": "US",
            "deploymentModel": "dedicated_cloud",
            "requestedPlanCode": "gold",
            "requestedSeats": 75,
        },
    )
    deal_id = intake.json()["id"]

    risk = await client.post(
        f"/api/v1/ai/ops/deals/{deal_id}/risk-assessment", headers=super_headers
    )
    assert risk.status_code == 200
    assert risk.json()["riskLevel"] == "high"
    signal_codes = {s["code"] for s in risk.json()["signalsJsonb"]}
    assert "DISPOSABLE_EMAIL_DOMAIN" in signal_codes
    assert "MISSING_TAX_ID" in signal_codes

    summary = await client.post(
        f"/api/v1/ai/ops/deals/{deal_id}/summarize-activities", headers=super_headers
    )
    assert summary.status_code == 200

    draft = await client.post(f"/api/v1/ai/ops/deals/{deal_id}/draft-reply", headers=super_headers)
    assert draft.status_code == 200
    # Must NOT claim sign-in is live while deal is still DiscoveryKYC!
    assert "now active and ready for sign-in" not in draft.json()["outputText"]


@pytest.mark.asyncio
async def test_dsar_export_and_cascading_erasure_preserves_audit_chain(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client
    set_data_plane_adapter_override(MockDataPlaneAdapter(workspace_domain="eu.ews.xectec.in"))

    try:
        user_id, cust_headers = await _auth_customer(client, "gdpr@privacy.eu", "Clara GDPR")
        super_headers = auth_headers_for(
            entra_oid="dev-super-admin-oid", email="superadmin@xectec.in"
        )

        signup = await client.post(
            "/api/v1/plg/signup",
            headers=cust_headers,
            json={
                "organizationName": "Privacy EU GmbH",
                "countryCode": "DE",
                "workspaceSlug": "privacy-eu",
                "cellCode": "eu-fra-01",
                "residencyZone": "EU-GDPR",
                "planCode": "free",
                "seats": 1,
            },
        )
        ws_id = signup.json()["workspaceId"]

        # 1. DSAR Data Portability Export
        export = await client.post(
            "/api/v1/ops/governance/dsar",
            headers=super_headers,
            json={"userId": user_id, "requestType": "export", "reason": "GDPR Art 15"},
        )
        assert export.status_code == 201
        assert export.json()["exportPayloadJsonb"]["user"]["email"] == "gdpr@privacy.eu"

        # 2. DSAR Cascading Erasure -> anonymizes PII, frees workspace seat & keeps audit intact!
        erasure = await client.post(
            "/api/v1/ops/governance/dsar",
            headers=super_headers,
            json={"userId": user_id, "requestType": "erasure", "reason": "GDPR Art 17"},
        )
        assert erasure.status_code == 201

        # Verify workspace active_seats dropped from 1 -> 0
        fleet = await client.get("/api/v1/ops/workspaces", headers=super_headers)
        ws_row = next(w for w in fleet.json() if w["id"] == ws_id)
        assert ws_row["activeSeats"] == 0

        # Verify immutable hash-chained audit ledger is STILL 100% cryptographically valid!
        chain = await client.post("/api/v1/ops/audit-logs/verify-chain", headers=super_headers)
        assert chain.status_code == 200
        assert chain.json()["valid"] is True
        assert uuid.UUID(user_id)
    finally:
        set_data_plane_adapter_override(None)
