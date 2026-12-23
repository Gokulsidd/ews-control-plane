"""Phase 2 integration tests: PLG Free/Stripe, Saga Rollback, Outbox, Seats, Tenant Resolve."""

from __future__ import annotations

import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from tests.conftest import auth_headers_for

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import DatabaseManager
from ews_control_plane.core.security import get_ed25519_manager
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.events_outbox.service import (
    InMemoryEventBus,
    OutboxService,
    set_event_bus,
)
from ews_control_plane.domains.onboarding_workflows.saga import WorkspaceProvisioningSaga
from ews_control_plane.domains.onboarding_workflows.stripe_gateway import (
    build_stripe_signature_header,
)
from ews_control_plane.domains.subscriptions_entitlements.models import LicenseArtifact
from ews_control_plane.domains.workspaces_fleet.adapters import (
    MockDataPlaneAdapter,
    set_data_plane_adapter_override,
)
from ews_control_plane.domains.workspaces_fleet.models import ProvisioningStepLog, Workspace


async def _authenticate_customer(client: AsyncClient, email: str, full_name: str) -> dict[str, str]:
    send = await client.post(
        "/api/v1/auth/otp/send",
        json={"email": email, "fullName": full_name, "purpose": "signup"},
    )
    assert send.status_code == 200
    cid = send.json()["challengeId"]
    code = send.json()["devCode"]
    ver = await client.post(
        "/api/v1/auth/otp/verify",
        json={"challengeId": cid, "email": email, "code": code, "fullName": full_name},
    )
    assert ver.status_code == 200
    return {"Authorization": f"Bearer {ver.json()['accessToken']}"}


@pytest.mark.asyncio
async def test_plg_free_instant_provisioning_ed25519_outbox_seats_and_tenant_resolve(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    bus = InMemoryEventBus()
    set_event_bus(bus)
    adapter = MockDataPlaneAdapter(workspace_domain="in.ews.xectec.in")
    set_data_plane_adapter_override(adapter)

    try:
        headers = await _authenticate_customer(client, "founder@inditech.in", "Aarav Founder")

        # Residency mismatch is rejected cleanly
        bad_res = await client.post(
            "/api/v1/plg/signup",
            headers=headers,
            json={
                "organizationName": "IndiTech Labs",
                "countryCode": "IN",
                "workspaceSlug": "inditech-bad",
                "cellCode": "in-mum-01",
                "residencyZone": "EU-GDPR",
                "planCode": "free",
                "seats": 1,
            },
        )
        assert bad_res.status_code == 400
        assert bad_res.json()["code"] == "RESIDENCY_ZONE_MISMATCH"

        # Enterprise-only Gold plan cannot bypass Quote-to-Cash via PLG
        gold_res = await client.post(
            "/api/v1/plg/signup",
            headers=headers,
            json={
                "organizationName": "IndiTech Labs",
                "countryCode": "IN",
                "workspaceSlug": "inditech-gold",
                "cellCode": "in-mum-01",
                "residencyZone": "IN-DPDP",
                "planCode": "gold",
                "seats": 10,
            },
        )
        assert gold_res.status_code == 400
        assert gold_res.json()["code"] == "ENTERPRISE_QUOTE_REQUIRED"

        # Free PLG signup -> instant Active workspace + signed Ed25519 capability token + 6 steps
        resp = await client.post(
            "/api/v1/plg/signup",
            headers={**headers, "Idempotency-Key": "plg-free-001"},
            json={
                "organizationName": "IndiTech Labs",
                "accountSegment": "individual_plg",
                "countryCode": "IN",
                "workspaceSlug": "inditech-hq",
                "cellCode": "in-mum-01",
                "residencyZone": "IN-DPDP",
                "planCode": "free",
                "seats": 1,
            },
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "Active"
        assert body["workspaceUrl"] == "https://inditech-hq.in.ews.xectec.in"
        assert len(body["provisioningSteps"]) == 6
        assert all(s["status"] == "completed" for s in body["provisioningSteps"])

        # Verify signed Ed25519 capability token offline using Ed25519 public key
        claims = get_ed25519_manager().verify_capability_token(body["capabilityToken"])
        assert claims["plan"] == "free"
        assert claims["seat_limit"] == 1
        assert claims["residency_zone"] == "IN-DPDP"

        ws_id = body["workspaceId"]

        # Seat concurrency cap: 1/1 seat taken -> adding 2nd seat-consuming user fails with 409
        seat_full = await client.post(
            f"/api/v1/console/workspaces/{ws_id}/members",
            headers=headers,
            json={
                "email": "second@inditech.in",
                "fullName": "Second User",
                "role": "member",
                "seatConsuming": True,
            },
        )
        assert seat_full.status_code == 409
        assert seat_full.json()["code"] == "SEAT_LIMIT_REACHED"

        # Non-seat-consuming billing admin succeeds cleanly
        billing_obs = await client.post(
            f"/api/v1/console/workspaces/{ws_id}/members",
            headers=headers,
            json={
                "email": "billing@inditech.in",
                "fullName": "Billing Observer",
                "role": "billing_admin",
                "seatConsuming": False,
            },
        )
        assert billing_obs.status_code == 201

        # DMS Data Plane tenant-resolve verifies founder and returns capability JWT
        resolve = await client.post(
            "/api/v1/dp/auth/tenant-resolve",
            json={"email": "founder@inditech.in", "workspaceSlug": "inditech-hq"},
        )
        assert resolve.status_code == 200
        assert resolve.json()["allowed"] is True
        assert resolve.json()["memberRole"] == "org_owner"

        # Relay Outbox -> NATS EventBus publishes entitlement + membership + workspace events
        async with db_manager.session_factory() as session:
            count = await OutboxService.relay_pending_batch(session, bus=bus)
        assert count >= 3
        subjects = {evt["subject"] for evt in bus.published}
        assert "ews.v1.entitlements.in-mum-01.updated" in subjects
        assert "ews.v1.workspaces.in-mum-01.provisioned" in subjects
    finally:
        set_data_plane_adapter_override(None)
        set_event_bus(None)


@pytest.mark.asyncio
async def test_plg_paid_stripe_checkout_webhook_dedup_and_legacy_xt_artifact(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    adapter = MockDataPlaneAdapter(workspace_domain="th.ews.xectec.in")
    set_data_plane_adapter_override(adapter)

    try:
        headers = await _authenticate_customer(client, "ceo@siamdocs.th", "Somchai CEO")

        # Choose th-bkk-01 (xt_onedrive_shim) to also verify derived LicenseArtifact generation!
        signup = await client.post(
            "/api/v1/plg/signup",
            headers=headers,
            json={
                "organizationName": "SiamDocs Co",
                "accountSegment": "smb_plg",
                "countryCode": "TH",
                "workspaceSlug": "siamdocs",
                "cellCode": "th-bkk-01",
                "residencyZone": "TH-PDPA",
                "planCode": "bronze",
                "seats": 5,
                "billingInterval": "annual",
                "currencyCode": "THB",
            },
        )
        assert signup.status_code == 201
        data = signup.json()
        assert data["status"] == "AwaitingPayment"
        assert data["checkoutUrl"] is not None
        session_id = data["stripeSessionId"]
        ws_id = data["workspaceId"]

        event_payload = {
            "id": "evt_test_stripe_001",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": session_id,
                    "subscription": "sub_stripe_live_999",
                    "metadata": {"subscription_id": data["subscriptionId"]},
                }
            },
        }
        raw_bytes = json.dumps(event_payload).encode("utf-8")

        # Invalid signature rejected with 401
        bad_sig = await client.post(
            "/api/v1/webhooks/stripe",
            content=raw_bytes,
            headers={"Stripe-Signature": "t=12345,v1=deadbeef"},
        )
        assert bad_sig.status_code == 401

        # Valid HMAC signature activates subscription & provisions workspace
        sig_header = build_stripe_signature_header(raw_bytes, get_settings().stripe_webhook_secret)
        ok_wh = await client.post(
            "/api/v1/webhooks/stripe",
            content=raw_bytes,
            headers={"Stripe-Signature": sig_header},
        )
        assert ok_wh.status_code == 200
        assert ok_wh.json()["status"] == "processed"
        assert ok_wh.json()["deduplicated"] is False

        # Replaying the exact same Stripe webhook is idempotently deduplicated
        dup_wh = await client.post(
            "/api/v1/webhooks/stripe",
            content=raw_bytes,
            headers={"Stripe-Signature": sig_header},
        )
        assert dup_wh.status_code == 200
        assert dup_wh.json()["deduplicated"] is True

        # Workspace is Active + legacy XT cell automatically received a derived LicenseArtifact
        ws_resp = await client.get(f"/api/v1/console/workspaces/{ws_id}", headers=headers)
        assert ws_resp.status_code == 200
        assert ws_resp.json()["status"] == "Active"
        assert ws_resp.json()["seatLimit"] == 5

        async with db_manager.session_factory() as session:
            artifacts = (
                (
                    await session.execute(
                        select(LicenseArtifact).where(
                            LicenseArtifact.workspace_id == uuid.UUID(ws_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(artifacts) == 1
            assert artifacts[0].masked_code.startswith("EWS-****-")

        # Super Admin can inspect fleet & outbox events
        super_headers = auth_headers_for(
            entra_oid="dev-super-admin-oid", email="superadmin@xectec.in"
        )
        fleet = await client.get("/api/v1/ops/workspaces", headers=super_headers)
        assert fleet.status_code == 200
        assert any(w["id"] == ws_id for w in fleet.json())
    finally:
        set_data_plane_adapter_override(None)


@pytest.mark.asyncio
async def test_provisioning_saga_compensating_rollback_on_step_4_failure(
    app_client: tuple[AsyncClient, DatabaseManager],
) -> None:
    client, db_manager = app_client
    # Inject a failure at step 4 (bootstrap_org_admin) AFTER capacity reserved & remote WS created!
    failing_adapter = MockDataPlaneAdapter(
        workspace_domain="sg.ews.xectec.in",
        fail_on_step="bootstrap_org_admin",
    )
    set_data_plane_adapter_override(failing_adapter)

    try:
        headers = await _authenticate_customer(client, "ops@failtest.sg", "Saga Rollback")

        # Create paid signup first (status AwaitingPayment) so we can invoke Saga directly
        signup = await client.post(
            "/api/v1/plg/signup",
            headers=headers,
            json={
                "organizationName": "Rollback Test Pte",
                "accountSegment": "smb_plg",
                "countryCode": "SG",
                "workspaceSlug": "rollback-test",
                "cellCode": "sg-sin-01",
                "residencyZone": "SG-PDPA",
                "planCode": "bronze",
                "seats": 3,
                "billingInterval": "monthly",
                "currencyCode": "USD",
            },
        )
        assert signup.status_code == 201
        ws_id = uuid.UUID(signup.json()["workspaceId"])
        sub_id = uuid.UUID(signup.json()["subscriptionId"])

        async with db_manager.session_factory() as session:
            ws_obj = (
                await session.execute(select(Workspace).where(Workspace.id == ws_id))
            ).scalar_one()
            from ews_control_plane.domains.organizations.models import Organization

            org_obj = (
                await session.execute(
                    select(Organization).where(Organization.id == ws_obj.organization_id)
                )
            ).scalar_one()
            owner_id = org_obj.primary_contact_user_id
            assert owner_id is not None

            with pytest.raises(RuntimeError, match="Injected failure during bootstrap_org_admin"):
                await WorkspaceProvisioningSaga.execute(
                    session,
                    workspace_id=ws_id,
                    subscription_id=sub_id,
                    owner_user_id=owner_id,
                )

        # Verify reverse-order compensations ran cleanly:
        # 1. Remote workspace was deprovisioned (zero orphan tenants!)
        assert len(failing_adapter.deprovisioned_workspaces) == 1
        assert len(failing_adapter.created_workspaces) == 0

        # 2. RegionCell capacity returned to 0 and Workspace marked Failed with compensation logs
        async with db_manager.session_factory() as session:
            cell = (
                await session.execute(select(RegionCell).where(RegionCell.cell_code == "sg-sin-01"))
            ).scalar_one()
            assert cell.active_workspaces == 0

            ws_final = (
                await session.execute(select(Workspace).where(Workspace.id == ws_id))
            ).scalar_one()
            assert ws_final.status == "Failed"
            assert ws_final.external_dp_workspace_id is None

            steps = (
                (
                    await session.execute(
                        select(ProvisioningStepLog)
                        .where(ProvisioningStepLog.workspace_id == ws_id)
                        .order_by(ProvisioningStepLog.step_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            comp_codes = [s.step_code for s in steps if s.status == "compensated"]
            assert comp_codes == ["deprovision_dp_workspace", "release_cell_capacity"]
    finally:
        set_data_plane_adapter_override(None)
