"""Comprehensive Phase 1 verification tests (Security, RBAC/ABAC, Estimator, Orgs, Audit)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from tests.conftest import auth_headers_for

from ews_control_plane.core.db import DatabaseManager
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.security import Ed25519KeyManager, EnvelopeCipher


def test_uuidv7_monotonic_ordering() -> None:
    ids = [new_uuid7() for _ in range(100)]
    assert len(set(ids)) == 100
    assert ids == sorted(ids)
    assert all(u.version == 7 for u in ids)


def test_ed25519_capability_token_and_envelope_cipher() -> None:
    km = Ed25519KeyManager()
    token = km.sign_capability_token({"workspace_id": "ws-1", "seat_limit": 50, "ocr": True})
    claims = km.verify_capability_token(token)
    assert claims["workspace_id"] == "ws-1"
    assert claims["seat_limit"] == 50
    jwks = km.public_jwks()
    assert jwks["keys"][0]["crv"] == "Ed25519"

    cipher = EnvelopeCipher()
    blob = cipher.encrypt_json({"clientSecret": "super-secret-idp-value"})
    assert b"super-secret-idp-value" not in blob
    assert cipher.decrypt_json(blob) == {"clientSecret": "super-secret-idp-value"}


@pytest.mark.asyncio
async def test_health_and_jwks_discovery(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client
    live = await client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"
    assert "X-Request-ID" in live.headers

    ready = await client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"postgres": "ok", "redis": "ok"}

    jwks = await client.get("/.well-known/ews-entitlement-jwks.json")
    assert jwks.status_code == 200
    assert jwks.json()["keys"][0]["alg"] == "EdDSA"


@pytest.mark.asyncio
async def test_multi_currency_quote_estimator_and_tax_rules(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client

    # India GST 18% + 10% discount + 1 TB storage add-on
    resp_in = await client.post(
        "/api/v1/catalog/estimate",
        json={
            "planCode": "silver",
            "seats": 10,
            "billingInterval": "annual",
            "currencyCode": "INR",
            "countryCode": "IN",
            "discountBps": 1000,
            "addons": [{"code": "storage_1tb", "quantity": 2}],
        },
    )
    assert resp_in.status_code == 200
    data = resp_in.json()
    # Plan: 450_000 * 10 * 12 = 54_000_000; Addon: 400_000 * 2 * 12 = 9_600_000 (sub=63_600_000)
    assert data["subtotalMinor"] == 63_600_000
    assert data["discountMinor"] == 6_360_000
    assert data["taxableMinor"] == 57_240_000
    assert data["taxName"] == "GST"
    assert data["taxRateBps"] == 1800
    assert data["taxMinor"] == 10_303_200
    assert data["totalMinor"] == 67_543_200
    assert data["requiresFinanceApproval"] is False

    # Germany B2B Reverse Charge + 20% discount -> triggers Finance Approval flag
    resp_de = await client.post(
        "/api/v1/catalog/estimate",
        json={
            "planCode": "gold",
            "seats": 10,
            "billingInterval": "annual",
            "currencyCode": "USD",
            "countryCode": "DE",
            "isB2bWithValidTaxId": True,
            "discountBps": 2000,
        },
    )
    assert resp_de.status_code == 200
    de_data = resp_de.json()
    assert de_data["reverseChargeApplied"] is True
    assert de_data["taxRateBps"] == 0
    assert de_data["taxMinor"] == 0
    assert de_data["requiresFinanceApproval"] is True

    # Below plan minimum seats -> RFC 9457 ProblemDetails
    resp_err = await client.post(
        "/api/v1/catalog/estimate",
        json={"planCode": "silver", "seats": 2, "currencyCode": "USD", "countryCode": "US"},
    )
    assert resp_err.status_code == 400
    assert resp_err.headers["content-type"].startswith("application/problem+json")
    assert resp_err.json()["code"] == "SEATS_BELOW_PLAN_MINIMUM"


@pytest.mark.asyncio
async def test_ops_rbac_region_abac_and_optimistic_locking(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client
    super_headers = auth_headers_for(entra_oid="dev-super-admin-oid", email="superadmin@xectec.in")
    in_ops_headers = auth_headers_for(entra_oid="dev-ops-in-oid", email="ops-in@xectec.in")

    # 1. Verify /ops/me returns exact roles & region scopes
    me = await client.get("/api/v1/ops/me", headers=in_ops_headers)
    assert me.status_code == 200
    assert me.json()["allowedCountries"] == ["IN"]
    assert me.json()["isGlobal"] is False

    # 2. Region Ops (IN) is blocked from staff management (RBAC)
    staff_attempt = await client.get("/api/v1/ops/staff-users", headers=in_ops_headers)
    assert staff_attempt.status_code == 403
    assert staff_attempt.json()["code"] == "PERMISSION_DENIED"

    # 3. Super Admin creates one IN org and one TH org
    in_org = await client.post(
        "/api/v1/ops/organizations",
        headers={**super_headers, "Idempotency-Key": "idem-org-in-001"},
        json={"legalName": "Tata Cloud India Pvt Ltd", "countryCode": "IN"},
    )
    assert in_org.status_code == 201
    in_org_id = in_org.json()["id"]

    # Idempotency replay returns identical org ID
    in_org_replay = await client.post(
        "/api/v1/ops/organizations",
        headers={**super_headers, "Idempotency-Key": "idem-org-in-001"},
        json={"legalName": "Tata Cloud India Pvt Ltd", "countryCode": "IN"},
    )
    assert in_org_replay.status_code == 201
    assert in_org_replay.json()["id"] == in_org_id

    # Idempotency key reused with different payload -> 422
    in_org_mismatch = await client.post(
        "/api/v1/ops/organizations",
        headers={**super_headers, "Idempotency-Key": "idem-org-in-001"},
        json={"legalName": "Different Legal Name", "countryCode": "IN"},
    )
    assert in_org_mismatch.status_code == 422
    assert in_org_mismatch.json()["code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"

    th_org = await client.post(
        "/api/v1/ops/organizations",
        headers=super_headers,
        json={"legalName": "Bangkok Bank Digital Co., Ltd.", "countryCode": "TH"},
    )
    assert th_org.status_code == 201
    th_org_id = th_org.json()["id"]

    # 4. Region Ops (IN) sees ONLY IN org; direct GET on TH org returns 403 REGION_SCOPE_FORBIDDEN
    in_list = await client.get("/api/v1/ops/organizations", headers=in_ops_headers)
    assert in_list.status_code == 200
    assert in_list.json()["total"] == 1
    assert in_list.json()["items"][0]["id"] == in_org_id

    th_forbidden = await client.get(
        f"/api/v1/ops/organizations/{th_org_id}", headers=in_ops_headers
    )
    assert th_forbidden.status_code == 403
    assert th_forbidden.json()["code"] == "REGION_SCOPE_FORBIDDEN"

    # 5. Optimistic locking: update succeeds on v1 -> v2, then stale v1 fails with 409
    upd_ok = await client.patch(
        f"/api/v1/ops/organizations/{in_org_id}",
        headers=in_ops_headers,
        json={"version": 1, "taxId": "27AAACT2727Q1ZW"},
    )
    assert upd_ok.status_code == 200
    assert upd_ok.json()["version"] == 2

    upd_stale = await client.patch(
        f"/api/v1/ops/organizations/{in_org_id}",
        headers=in_ops_headers,
        json={"version": 1, "taxId": "STALE"},
    )
    assert upd_stale.status_code == 409
    assert upd_stale.json()["code"] == "STALE_VERSION_CONFLICT"


@pytest.mark.asyncio
async def test_customer_otp_domain_verification_sso_and_home_realm(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client

    # 1. Send OTP & verify
    send_resp = await client.post(
        "/api/v1/auth/otp/send",
        json={"email": "cto@acme-corp.io", "fullName": "Jane CTO", "purpose": "signup"},
    )
    assert send_resp.status_code == 200
    challenge_id = send_resp.json()["challengeId"]
    dev_code = send_resp.json()["devCode"]
    assert dev_code is not None and len(dev_code) == 6

    bad_verify = await client.post(
        "/api/v1/auth/otp/verify",
        json={"challengeId": challenge_id, "email": "cto@acme-corp.io", "code": "000000"},
    )
    if dev_code != "000000":
        assert bad_verify.status_code == 400
        assert bad_verify.json()["code"] == "INVALID_OTP"

    verify_resp = await client.post(
        "/api/v1/auth/otp/verify",
        json={
            "challengeId": challenge_id,
            "email": "cto@acme-corp.io",
            "code": dev_code,
            "fullName": "Jane CTO",
        },
    )
    assert verify_resp.status_code == 200
    cust_headers = {"Authorization": f"Bearer {verify_resp.json()['accessToken']}"}

    # 2. Customer creates org & claims domain (public gmail.com blocked)
    org_resp = await client.post(
        "/api/v1/console/orgs",
        headers=cust_headers,
        json={"legalName": "Acme Corp Global", "countryCode": "US"},
    )
    assert org_resp.status_code == 201
    org_id = org_resp.json()["id"]

    gmail_resp = await client.post(
        f"/api/v1/console/orgs/{org_id}/domains",
        headers=cust_headers,
        json={"domain": "gmail.com"},
    )
    assert gmail_resp.status_code == 400
    assert gmail_resp.json()["code"] == "PUBLIC_DOMAIN_NOT_CLAIMABLE"

    dom_resp = await client.post(
        f"/api/v1/console/orgs/{org_id}/domains",
        headers=cust_headers,
        json={"domain": "acme-corp.io"},
    )
    assert dom_resp.status_code == 201
    dom_id = dom_resp.json()["id"]
    txt_record = dom_resp.json()["dnsTxtRecord"]

    # 3. Verify DNS TXT + configure encrypted OIDC IdP -> Home-Realm routes to enterprise_sso
    ver_dom = await client.post(
        f"/api/v1/console/orgs/{org_id}/domains/{dom_id}/verify",
        headers=cust_headers,
        json={"proofToken": txt_record, "ssoEnforced": True},
    )
    assert ver_dom.status_code == 200
    assert ver_dom.json()["status"] == "Verified"

    idp_resp = await client.post(
        f"/api/v1/console/orgs/{org_id}/sso-providers",
        headers=cust_headers,
        json={
            "protocol": "oidc",
            "providerName": "entra_id",
            "issuerUrl": "https://login.microsoftonline.com/acme-tid/v2.0",
            "clientId": "acme-client-id",
            "secretConfig": {"clientSecret": "very-secret-value"},
        },
    )
    assert idp_resp.status_code == 201
    assert "very-secret-value" not in idp_resp.text

    realm = await client.get("/api/v1/auth/home-realm", params={"email": "bob@acme-corp.io"})
    assert realm.status_code == 200
    assert realm.json()["authMode"] == "enterprise_sso"
    assert realm.json()["ssoEnforced"] is True
    assert len(realm.json()["providers"]) == 1


@pytest.mark.asyncio
async def test_hash_chained_audit_ledger_integrity_and_tamper_detection(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    super_headers = auth_headers_for(entra_oid="dev-super-admin-oid", email="superadmin@xectec.in")

    # Generate 2 audited mutations
    await client.post(
        "/api/v1/ops/organizations",
        headers=super_headers,
        json={"legalName": "Audit Test Org 1", "countryCode": "SG"},
    )
    await client.post(
        "/api/v1/ops/tax-rules",
        headers=super_headers,
        json={"countryCode": "GB", "taxName": "VAT", "rateBps": 2000},
    )

    verify_ok = await client.post("/api/v1/ops/audit-logs/verify-chain", headers=super_headers)
    assert verify_ok.status_code == 200
    assert verify_ok.json()["valid"] is True
    assert verify_ok.json()["checkedCount"] >= 2

    # Simulate direct SQL tampering of an audit row -> verify-chain MUST catch it!
    async with db_manager.engine.begin() as conn:
        await conn.execute(
            text("UPDATE audit_logs SET action = 'tampered.action' WHERE seq_num = 1")
        )

    verify_broken = await client.post("/api/v1/ops/audit-logs/verify-chain", headers=super_headers)
    assert verify_broken.status_code == 200
    assert verify_broken.json()["valid"] is False
    assert verify_broken.json()["brokenAtSeq"] == 1
