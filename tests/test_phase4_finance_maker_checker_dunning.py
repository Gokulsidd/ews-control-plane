"""Phase 4 tests: Enterprise AR Invoices, Maker-Checker, Short-Pay, Credit Notes & Dunning."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from tests.conftest import auth_headers_for

from ews_control_plane.core.db import DatabaseManager, utc_now
from ews_control_plane.domains.subscriptions_entitlements.models import Subscription
from ews_control_plane.domains.workspaces_fleet.adapters import (
    MockDataPlaneAdapter,
    set_data_plane_adapter_override,
)


async def _auth_buyer(client: AsyncClient, email: str, name: str) -> dict[str, str]:
    send = await client.post(
        "/api/v1/auth/otp/send",
        json={"email": email, "fullName": name, "purpose": "signup"},
    )
    cid, code = send.json()["challengeId"], send.json()["devCode"]
    ver = await client.post(
        "/api/v1/auth/otp/verify",
        json={"challengeId": cid, "email": email, "code": code, "fullName": name},
    )
    return {"Authorization": f"Bearer {ver.json()['accessToken']}"}


@pytest.mark.asyncio
async def test_maker_checker_wire_reconciliation_short_pay_credit_note_and_provision(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, _ = app_client
    set_data_plane_adapter_override(MockDataPlaneAdapter(workspace_domain="in.ews.xectec.in"))

    try:
        buyer = await _auth_buyer(client, "cfo@megacorp.in", "Meera CFO")
        in_ops = auth_headers_for(entra_oid="dev-ops-in-oid", email="ops-in@xectec.in")
        deal_desk = auth_headers_for(entra_oid="dev-dealdesk-oid", email="dealdesk@xectec.in")
        compliance = auth_headers_for(entra_oid="dev-compliance-oid", email="compliance@xectec.in")
        finance = auth_headers_for(entra_oid="dev-finance-oid", email="finance@xectec.in")
        super_admin = auth_headers_for(
            entra_oid="dev-super-admin-oid", email="superadmin@xectec.in"
        )

        # 1. Immediate-prepay Deal -> Quote -> Compliance/Finance Approve -> Buyer Accepts
        intake = await client.post(
            "/api/v1/enterprise/intake",
            headers=buyer,
            json={
                "organizationName": "MegaCorp Industries India",
                "countryCode": "IN",
                "workspaceSlug": "megacorp-in",
                "cellCode": "in-mum-01",
                "residencyZone": "IN-DPDP",
                "requestedPlanCode": "silver",
                "requestedSeats": 10,
            },
        )
        deal_id = intake.json()["id"]
        org_id = intake.json()["organizationId"]

        q = await client.post(
            f"/api/v1/ops/deals/{deal_id}/quotes",
            headers=deal_desk,
            json={
                "planCode": "silver",
                "seats": 10,
                "billingInterval": "annual",
                "currencyCode": "INR",
                "paymentTerms": "immediate",
            },
        )
        q_id = q.json()["id"]
        sub_q = await client.post(
            f"/api/v1/ops/quotes/{q_id}/submit-for-approval", headers=deal_desk
        )
        for g in sub_q.json()["approvalGates"]:
            hdr = compliance if g["gateType"] == "compliance_kyc" else finance
            await client.post(
                f"/api/v1/ops/approvals/{g['id']}/decide",
                headers=hdr,
                json={"decision": "Approved", "note": "Approved"},
            )

        accept = await client.post(
            f"/api/v1/console/orgs/{org_id}/quotes/{q_id}/accept",
            headers=buyer,
            json={"poNumber": "PO-MEGA-001", "acceptTerms": True},
        )
        assert accept.status_code == 200
        assert accept.json()["workspaceId"] is None  # Immediate pay awaits invoice settlement!

        # 2. Key Accountant issues Invoice
        inv_resp = await client.post(
            f"/api/v1/ops/finance/quotes/{q_id}/issue-invoice", headers=finance
        )
        assert inv_resp.status_code == 201
        inv_id = inv_resp.json()["id"]
        total_minor = inv_resp.json()["totalMinor"]

        # 3. Super Admin records manual payment as Maker (with S3 presigned receipt URL)
        up_url = await client.post(
            f"/api/v1/console/invoices/{inv_id}/receipt-upload-url",
            headers=buyer,
            json={"filename": "utr_slip_01.pdf"},
        )
        assert up_url.status_code == 200
        storage_key = up_url.json()["storageKey"]

        # Part 1: Super Admin submits partial payment (50%) -> CANNOT verify own submission!
        half = total_minor // 2
        pay1 = await client.post(
            f"/api/v1/ops/finance/invoices/{inv_id}/payments/manual",
            headers=super_admin,
            json={
                "method": "BankTransfer",
                "transactionRef": "UTR-HDFC-99887766",
                "claimedAmountMinor": half,
                "receiptStorageKey": storage_key,
                "receiptFilename": "utr_slip_01.pdf",
            },
        )
        assert pay1.status_code == 201
        pay1_id = pay1.json()["id"]

        # Duplicate transaction_ref blocked with 409
        dup_pay = await client.post(
            f"/api/v1/ops/finance/invoices/{inv_id}/payments/manual",
            headers=in_ops,
            json={
                "method": "BankTransfer",
                "transactionRef": "UTR-HDFC-99887766",
                "claimedAmountMinor": half,
            },
        )
        assert dup_pay.status_code == 409
        assert dup_pay.json()["code"] == "DUPLICATE_TRANSACTION_REF"

        # Maker-Checker VIOLATION: Super Admin tries to verify their own payment -> 403!
        self_verify = await client.post(
            f"/api/v1/ops/finance/payments/{pay1_id}/verify",
            headers=super_admin,
            json={"decision": "Settled", "receivedMinor": half, "note": "Self approve"},
        )
        assert self_verify.status_code == 403
        assert self_verify.json()["code"] == "MAKER_CHECKER_VIOLATION"

        # Key Accountant (Checker) verifies partial payment -> ShortPaid / PartiallyPaid
        ver1 = await client.post(
            f"/api/v1/ops/finance/payments/{pay1_id}/verify",
            headers=finance,
            json={"decision": "ShortPaid", "receivedMinor": half, "note": "First tranche received"},
        )
        assert ver1.status_code == 200
        assert ver1.json()["status"] == "ShortPaid"

        # 4. Customer submits balance wire in /console -> Key Accountant settles -> Auto-provisions!
        balance = total_minor - half
        pay2 = await client.post(
            f"/api/v1/console/invoices/{inv_id}/submit-wire",
            headers=buyer,
            json={
                "method": "WireACH",
                "transactionRef": "UTR-HDFC-99887767",
                "claimedAmountMinor": balance,
            },
        )
        assert pay2.status_code == 201

        ver2 = await client.post(
            f"/api/v1/ops/finance/payments/{pay2.json()['id']}/verify",
            headers=finance,
            json={"decision": "Settled", "receivedMinor": balance, "note": "Balance cleared"},
        )
        assert ver2.status_code == 200
        assert ver2.json()["status"] == "Settled"

        # Deal is now ClosedWon and Enterprise Workspace is Active!
        deal_after = await client.get(f"/api/v1/ops/deals/{deal_id}", headers=finance)
        assert deal_after.json()["stage"] == "ClosedWon"
        assert deal_after.json()["provisionedWorkspaceId"] is not None

        # 5. Issue Credit Note & Export ERP Batch
        cn = await client.post(
            f"/api/v1/ops/finance/invoices/{inv_id}/credit-notes",
            headers=finance,
            json={"amountMinor": 10_000, "reason": "Goodwill bank wire fee credit"},
        )
        assert cn.status_code == 201
        assert cn.json()["creditNoteNumber"].startswith("CN-")

        erp = await client.post("/api/v1/ops/finance/erp-export", headers=finance)
        assert erp.status_code == 200
        assert erp.json()["exportedCount"] == 1
    finally:
        set_data_plane_adapter_override(None)


@pytest.mark.asyncio
async def test_subscription_dunning_grace_read_only_suspension_and_stacked_renewal(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    set_data_plane_adapter_override(MockDataPlaneAdapter(workspace_domain="us.ews.xectec.in"))

    try:
        buyer = await _auth_buyer(client, "owner@dunning.io", "Dunning Owner")
        finance = auth_headers_for(entra_oid="dev-finance-oid", email="finance@xectec.in")

        signup = await client.post(
            "/api/v1/plg/signup",
            headers=buyer,
            json={
                "organizationName": "Dunning Test LLC",
                "countryCode": "US",
                "workspaceSlug": "dunning-ws",
                "cellCode": "us-east-01",
                "residencyZone": "US",
                "planCode": "free",
                "seats": 1,
            },
        )
        sub_id = uuid.UUID(signup.json()["subscriptionId"])

        # 1. Expire current_period_end_utc -> dunning-sweep moves to GraceReadOnly + Ed25519 push
        async with db_manager.session_factory() as session:
            sub = (
                await session.execute(select(Subscription).where(Subscription.id == sub_id))
            ).scalar_one()
            sub.current_period_end_utc = utc_now() - timedelta(days=1)
            await session.commit()

        sweep1 = await client.post("/api/v1/ops/subscriptions/dunning-sweep", headers=finance)
        assert sweep1.status_code == 200
        assert sweep1.json()["enteredGraceCount"] == 1

        # DMS tenant-resolve confirms readOnlyMode=True while still allowing read access
        res_grace = await client.post(
            "/api/v1/dp/auth/tenant-resolve",
            json={"email": "owner@dunning.io", "workspaceSlug": "dunning-ws"},
        )
        assert res_grace.status_code == 200
        assert res_grace.json()["readOnlyMode"] is True

        # 2. Expire grace_ends_utc -> dunning-sweep transitions to Suspended (DMS login 403!)
        async with db_manager.session_factory() as session:
            sub = (
                await session.execute(select(Subscription).where(Subscription.id == sub_id))
            ).scalar_one()
            sub.grace_ends_utc = utc_now() - timedelta(hours=1)
            await session.commit()

        sweep2 = await client.post("/api/v1/ops/subscriptions/dunning-sweep", headers=finance)
        assert sweep2.json()["suspendedCount"] == 1

        res_susp = await client.post(
            "/api/v1/dp/auth/tenant-resolve",
            json={"email": "owner@dunning.io", "workspaceSlug": "dunning-ws"},
        )
        assert res_susp.status_code == 403
        assert res_susp.json()["code"] == "WORKSPACE_SUSPENDED_OR_INACTIVE"

        # 3. Stacked Renewal reactivates Workspace & clears readOnlyMode!
        renew = await client.post(
            f"/api/v1/ops/subscriptions/{sub_id}/renew",
            params={"duration_months": 12},
            headers=finance,
        )
        assert renew.status_code == 200
        assert renew.json()["status"] == "Active"

        res_ok = await client.post(
            "/api/v1/dp/auth/tenant-resolve",
            json={"email": "owner@dunning.io", "workspaceSlug": "dunning-ws"},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["readOnlyMode"] is False
    finally:
        set_data_plane_adapter_override(None)
