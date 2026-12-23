"""Phase 3 tests: Policy Engine, CPQ Quote Versioning, Parallel Gates, SLA & PO Accept."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from tests.conftest import auth_headers_for

from ews_control_plane.core.db import DatabaseManager, utc_now
from ews_control_plane.domains.approvals_compliance.models import ApprovalGate
from ews_control_plane.domains.approvals_compliance.policy_engine import evaluate_policy_condition
from ews_control_plane.domains.workspaces_fleet.adapters import (
    MockDataPlaneAdapter,
    set_data_plane_adapter_override,
)


def test_policy_engine_combinators() -> None:
    cond = {
        "any": [
            {"discount_bps_gt": 1500},
            {"payment_terms_in": ["net_30", "net_60"]},
            {"all": [{"seats_gte": 50}, {"deployment_model_in": ["dedicated_cloud"]}]},
        ]
    }
    assert evaluate_policy_condition(cond, {"discount_bps": 2000}) is True
    assert evaluate_policy_condition(cond, {"payment_terms": "net_30"}) is True
    assert (
        evaluate_policy_condition(
            cond, {"seats": 60, "deployment_model": "dedicated_cloud", "discount_bps": 0}
        )
        is True
    )
    assert (
        evaluate_policy_condition(
            cond,
            {
                "discount_bps": 500,
                "payment_terms": "immediate",
                "seats": 10,
                "deployment_model": "cloud_shared",
            },
        )
        is False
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
async def test_enterprise_q2c_parallel_gates_revision_loop_and_po_auto_provision(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    set_data_plane_adapter_override(MockDataPlaneAdapter(workspace_domain="in.ews.xectec.in"))

    try:
        buyer_headers = await _auth_buyer(client, "vp@bharatbank.in", "Vikram VP")
        in_ops = auth_headers_for(entra_oid="dev-ops-in-oid", email="ops-in@xectec.in")
        deal_desk = auth_headers_for(entra_oid="dev-dealdesk-oid", email="dealdesk@xectec.in")
        compliance = auth_headers_for(entra_oid="dev-compliance-oid", email="compliance@xectec.in")
        finance = auth_headers_for(entra_oid="dev-finance-oid", email="finance@xectec.in")
        architect = auth_headers_for(entra_oid="dev-architect-oid", email="architect@xectec.in")

        # 1. Buyer submits Enterprise Intake (60 seats, Gold, dedicated_cloud, IN-DPDP)
        intake = await client.post(
            "/api/v1/enterprise/intake",
            headers={**buyer_headers, "Idempotency-Key": "ent-intake-001"},
            json={
                "organizationName": "Bharat Digital Bank Ltd",
                "countryCode": "IN",
                "taxId": "27AABCB1234F1Z5",
                "workspaceSlug": "bharat-bank-prod",
                "cellCode": "in-mum-01",
                "residencyZone": "IN-DPDP",
                "deploymentModel": "dedicated_cloud",
                "requestedPlanCode": "gold",
                "requestedSeats": 60,
                "buyerMessage": "Need Net-30 terms and dedicated Indian residency.",
            },
        )
        assert intake.status_code == 201
        deal_id = intake.json()["id"]
        org_id = intake.json()["organizationId"]

        # 2. Region Ops logs & edits a KYC Call activity (verifying persisted PATCH!)
        act = await client.post(
            f"/api/v1/ops/deals/{deal_id}/activities",
            headers=in_ops,
            json={
                "activityType": "kyc_call",
                "outcome": "ConnectedVerified",
                "body": "Initial call",
            },
        )
        assert act.status_code == 201
        act_id = act.json()["id"]
        upd_act = await client.patch(
            f"/api/v1/ops/deals/{deal_id}/activities/{act_id}",
            headers=in_ops,
            json={"outcome": "ConnectedVerified", "body": "Verified GSTIN & Entra tenant"},
        )
        assert upd_act.status_code == 200
        assert upd_act.json()["body"] == "Verified GSTIN & Entra tenant"

        # 3. Deal Desk creates Quote v1 (20% discount, Net-30) & submits -> spawns 3 PARALLEL gates
        q1 = await client.post(
            f"/api/v1/ops/deals/{deal_id}/quotes",
            headers=deal_desk,
            json={
                "planCode": "gold",
                "seats": 60,
                "billingInterval": "annual",
                "currencyCode": "INR",
                "paymentTerms": "net_30",
                "discountBps": 2000,
                "addons": [{"code": "storage_1tb", "quantity": 2}],
            },
        )
        assert q1.status_code == 201
        assert q1.json()["quoteVersion"] == 1
        q1_id = q1.json()["id"]

        sub_q1 = await client.post(
            f"/api/v1/ops/quotes/{q1_id}/submit-for-approval", headers=deal_desk
        )
        assert sub_q1.status_code == 200
        assert sub_q1.json()["status"] == "PendingInternalApproval"
        gates_q1 = sub_q1.json()["approvalGates"]
        assert {g["gateType"] for g in gates_q1} == {
            "compliance_kyc",
            "finance_credit",
            "tech_readiness",
        }

        # Role isolation: Region Ops is blocked from deciding finance_credit gate
        fin_gate_q1 = next(g for g in gates_q1 if g["gateType"] == "finance_credit")
        bad_decide = await client.post(
            f"/api/v1/ops/approvals/{fin_gate_q1['id']}/decide",
            headers=in_ops,
            json={"decision": "Approved", "note": "Unauthorized attempt"},
        )
        assert bad_decide.status_code == 403

        # 4. Revision Loop: Finance requests changes (20% too high) -> Quote returns to Draft
        req_changes = await client.post(
            f"/api/v1/ops/approvals/{fin_gate_q1['id']}/decide",
            headers=finance,
            json={"decision": "ChangesRequested", "note": "Cap discount at 10% for Net-30"},
        )
        assert req_changes.status_code == 200
        assert req_changes.json()["dealStage"] == "Quoting"
        assert req_changes.json()["quoteStatus"] == "Draft"

        # 5. Deal Desk creates Quote v2 (10% discount, supersedes v1) & submits
        q2 = await client.post(
            f"/api/v1/ops/deals/{deal_id}/quotes",
            headers=deal_desk,
            json={
                "planCode": "gold",
                "seats": 60,
                "billingInterval": "annual",
                "currencyCode": "INR",
                "paymentTerms": "net_30",
                "discountBps": 1000,
                "addons": [{"code": "storage_1tb", "quantity": 2}],
            },
        )
        assert q2.status_code == 201
        assert q2.json()["quoteVersion"] == 2
        q2_id = q2.json()["id"]

        sub_q2 = await client.post(
            f"/api/v1/ops/quotes/{q2_id}/submit-for-approval", headers=deal_desk
        )
        gates_q2 = {g["gateType"]: g["id"] for g in sub_q2.json()["approvalGates"]}

        # 6. Parallel Approvals across Compliance, Architect, and Finance -> auto-issues to buyer!
        d1 = await client.post(
            f"/api/v1/ops/approvals/{gates_q2['compliance_kyc']}/decide",
            headers=compliance,
            json={"decision": "Approved", "note": "KYC & DPDP checks passed"},
        )
        assert d1.json()["remainingPendingGates"] == 2
        assert d1.json()["quoteStatus"] == "PendingInternalApproval"

        d2 = await client.post(
            f"/api/v1/ops/approvals/{gates_q2['tech_readiness']}/decide",
            headers=architect,
            json={"decision": "Approved", "note": "in-mum-01 dedicated capacity verified"},
        )
        assert d2.json()["remainingPendingGates"] == 1

        d3 = await client.post(
            f"/api/v1/ops/approvals/{gates_q2['finance_credit']}/decide",
            headers=finance,
            json={"decision": "Approved", "note": "10% discount & Net-30 approved"},
        )
        assert d3.json()["remainingPendingGates"] == 0
        assert d3.json()["quoteStatus"] == "IssuedToBuyer"
        assert d3.json()["dealStage"] == "AwaitingSignatureOrPayment"

        # 7. Buyer views Quote v2 in Customer Console, uploads PO & accepts -> auto-provisions!
        buyer_quotes = await client.get(
            f"/api/v1/console/orgs/{org_id}/quotes", headers=buyer_headers
        )
        assert buyer_quotes.status_code == 200
        assert len(buyer_quotes.json()) == 1
        assert buyer_quotes.json()[0]["id"] == q2_id

        accept = await client.post(
            f"/api/v1/console/orgs/{org_id}/quotes/{q2_id}/accept",
            headers=buyer_headers,
            json={"poNumber": "PO-BHARAT-2026-8841", "acceptTerms": True},
        )
        assert accept.status_code == 200
        acc_data = accept.json()
        assert acc_data["dealStage"] == "ClosedWon"
        assert acc_data["workspaceStatus"] == "Active"
        assert acc_data["workspaceUrl"] == "https://bharat-bank-prod.in.ews.xectec.in"
    finally:
        set_data_plane_adapter_override(None)


@pytest.mark.asyncio
async def test_approval_sla_escalation_sweep(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    buyer_headers = await _auth_buyer(client, "sla@testcorp.sg", "SLA Buyer")
    deal_desk = auth_headers_for(entra_oid="dev-dealdesk-oid", email="dealdesk@xectec.in")
    super_admin = auth_headers_for(entra_oid="dev-super-admin-oid", email="superadmin@xectec.in")

    intake = await client.post(
        "/api/v1/enterprise/intake",
        headers=buyer_headers,
        json={
            "organizationName": "SLA Test Corp",
            "countryCode": "SG",
            "workspaceSlug": "sla-test-sg",
            "cellCode": "sg-sin-01",
            "residencyZone": "SG-PDPA",
            "requestedPlanCode": "silver",
            "requestedSeats": 10,
        },
    )
    deal_id = intake.json()["id"]
    q = await client.post(
        f"/api/v1/ops/deals/{deal_id}/quotes",
        headers=deal_desk,
        json={"planCode": "silver", "seats": 10, "paymentTerms": "net_30", "currencyCode": "USD"},
    )
    sub = await client.post(
        f"/api/v1/ops/quotes/{q.json()['id']}/submit-for-approval", headers=deal_desk
    )
    gate_id = uuid.UUID(sub.json()["approvalGates"][0]["id"])

    # Simulate 49 hours elapsed by moving sla_escalate_utc into the past
    async with db_manager.session_factory() as session:
        gate = (
            await session.execute(select(ApprovalGate).where(ApprovalGate.id == gate_id))
        ).scalar_one()
        gate.sla_escalate_utc = utc_now() - timedelta(hours=1)
        await session.commit()

    sweep = await client.post("/api/v1/ops/approvals/sweep-sla", headers=super_admin)
    assert sweep.status_code == 200
    assert sweep.json()["escalatedCount"] == 1

    inbox = await client.get(
        "/api/v1/ops/approvals/inbox", params={"status": "Escalated"}, headers=super_admin
    )
    assert inbox.status_code == 200
    assert any(g["id"] == str(gate_id) for g in inbox.json())
