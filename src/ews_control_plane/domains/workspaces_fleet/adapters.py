"""Swappable Data Plane Provisioning Adapters (Unified DMS, XT.OneDriveServices shim, Mock)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ews_control_plane.core.config import get_settings
from ews_control_plane.domains.catalog_cpq.models import RegionCell


@dataclass(frozen=True)
class ProvisionedWorkspaceRef:
    external_workspace_id: str
    workspace_url: str


@dataclass(frozen=True)
class SyncedMemberRef:
    external_user_id: str


class DataPlaneAdapter(Protocol):
    """Standard idempotent contract between Control Plane and any Regional DMS Cell."""

    async def create_workspace(
        self,
        *,
        workspace_id: str,
        org_name: str,
        slug: str,
        residency_zone: str,
        idempotency_key: str,
    ) -> ProvisionedWorkspaceRef: ...

    async def deprovision_workspace(
        self, *, external_workspace_id: str, idempotency_key: str
    ) -> None: ...

    async def push_entitlements(
        self,
        *,
        external_workspace_id: str,
        capability_jwt: str,
        snapshot_summary: dict[str, Any],
        idempotency_key: str,
    ) -> None: ...

    async def sync_member(
        self,
        *,
        external_workspace_id: str,
        email: str,
        full_name: str,
        role: str,
        is_active: bool,
        idempotency_key: str,
    ) -> SyncedMemberRef: ...

    async def verify_health(self, *, external_workspace_id: str, workspace_url: str) -> bool: ...


class UnifiedDmsAdapter:
    """Clean target Data Plane REST contract (/dp/v1/workspaces) with Idempotency-Key."""

    def __init__(self, cell: RegionCell) -> None:
        self._base_url = cell.dp_api_base_url.rstrip("/")
        self._workspace_domain = cell.workspace_base_domain

    async def create_workspace(
        self,
        *,
        workspace_id: str,
        org_name: str,
        slug: str,
        residency_zone: str,
        idempotency_key: str,
    ) -> ProvisionedWorkspaceRef:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self._base_url}/dp/v1/workspaces",
                headers={"Idempotency-Key": idempotency_key},
                json={
                    "controlPlaneWorkspaceId": workspace_id,
                    "organizationName": org_name,
                    "slug": slug,
                    "residencyZone": residency_zone,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return ProvisionedWorkspaceRef(
                external_workspace_id=str(data["externalWorkspaceId"]),
                workspace_url=str(
                    data.get("workspaceUrl") or f"https://{slug}.{self._workspace_domain}"
                ),
            )

    async def deprovision_workspace(
        self, *, external_workspace_id: str, idempotency_key: str
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.delete(
                f"{self._base_url}/dp/v1/workspaces/{external_workspace_id}",
                headers={"Idempotency-Key": idempotency_key},
            )
            if resp.status_code not in (200, 202, 204, 404):
                resp.raise_for_status()

    async def push_entitlements(
        self,
        *,
        external_workspace_id: str,
        capability_jwt: str,
        snapshot_summary: dict[str, Any],
        idempotency_key: str,
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.put(
                f"{self._base_url}/dp/v1/workspaces/{external_workspace_id}/entitlements",
                headers={"Idempotency-Key": idempotency_key},
                json={"capabilityToken": capability_jwt, "entitlements": snapshot_summary},
            )
            resp.raise_for_status()

    async def sync_member(
        self,
        *,
        external_workspace_id: str,
        email: str,
        full_name: str,
        role: str,
        is_active: bool,
        idempotency_key: str,
    ) -> SyncedMemberRef:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self._base_url}/dp/v1/workspaces/{external_workspace_id}/users/sync",
                headers={"Idempotency-Key": idempotency_key},
                json={
                    "email": email,
                    "fullName": full_name,
                    "role": role,
                    "isActive": is_active,
                },
            )
            resp.raise_for_status()
            return SyncedMemberRef(external_user_id=str(resp.json()["externalUserId"]))

    async def verify_health(self, *, external_workspace_id: str, workspace_url: str) -> bool:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{self._base_url}/dp/v1/workspaces/{external_workspace_id}/health"
            )
            return resp.status_code == 200


class XtOneDriveAdapter:
    """Legacy compatibility shim for XT.OneDriveServices (HTTP 200 + status === 1 quirk)."""

    def __init__(self, cell: RegionCell) -> None:
        self._base_url = cell.dp_api_base_url.rstrip("/")
        self._workspace_domain = cell.workspace_base_domain

    @staticmethod
    def _assert_xt_ok(resp: httpx.Response) -> dict[str, Any]:
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        if data.get("status") != 1:
            raise RuntimeError(f"XT.OneDriveServices error: {data.get('errorMessage', 'unknown')}")
        return data

    async def create_workspace(
        self,
        *,
        workspace_id: str,
        org_name: str,
        slug: str,
        residency_zone: str,
        idempotency_key: str,
    ) -> ProvisionedWorkspaceRef:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self._base_url}/api/Company",
                headers={"Idempotency-Key": idempotency_key},
                json={"companyName": org_name, "slug": slug, "externalRef": workspace_id},
            )
            data = self._assert_xt_ok(resp)
            ext_id = str(data.get("data", {}).get("companyId") or data.get("companyId"))
            return ProvisionedWorkspaceRef(
                external_workspace_id=ext_id,
                workspace_url=f"https://{slug}.{self._workspace_domain}",
            )

    async def deprovision_workspace(
        self, *, external_workspace_id: str, idempotency_key: str
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(
                f"{self._base_url}/api/Company/{external_workspace_id}/deactivate",
                headers={"Idempotency-Key": idempotency_key},
            )

    async def push_entitlements(
        self,
        *,
        external_workspace_id: str,
        capability_jwt: str,
        snapshot_summary: dict[str, Any],
        idempotency_key: str,
    ) -> None:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self._base_url}/api/License/apply",
                headers={"Idempotency-Key": idempotency_key},
                json={
                    "companyId": external_workspace_id,
                    "seatLimit": snapshot_summary.get("seatLimit", 1),
                    "capabilityToken": capability_jwt,
                },
            )
            self._assert_xt_ok(resp)

    async def sync_member(
        self,
        *,
        external_workspace_id: str,
        email: str,
        full_name: str,
        role: str,
        is_active: bool,
        idempotency_key: str,
    ) -> SyncedMemberRef:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{self._base_url}/api/Users",
                headers={"Idempotency-Key": idempotency_key},
                json={
                    "companyId": external_workspace_id,
                    "email": email,
                    "loginId": email,
                    "fullName": full_name,
                    "active": is_active,
                },
            )
            data = self._assert_xt_ok(resp)
            ext_user = str(data.get("data", {}).get("userId") or secrets.token_hex(6))
            return SyncedMemberRef(external_user_id=ext_user)

    async def verify_health(self, *, external_workspace_id: str, workspace_url: str) -> bool:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{self._base_url}/api/Company/{external_workspace_id}")
            return resp.status_code == 200 and resp.json().get("status") == 1


@dataclass
class MockDataPlaneAdapter:
    """Deterministic in-memory adapter for local dev and Saga rollback verification."""

    workspace_domain: str = "dev.ews.xectec.in"
    fail_on_step: str | None = None
    created_workspaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    deprovisioned_workspaces: list[str] = field(default_factory=list)
    pushed_entitlements: list[dict[str, Any]] = field(default_factory=list)
    synced_members: list[dict[str, Any]] = field(default_factory=list)

    async def create_workspace(
        self,
        *,
        workspace_id: str,
        org_name: str,
        slug: str,
        residency_zone: str,
        idempotency_key: str,
    ) -> ProvisionedWorkspaceRef:
        if self.fail_on_step == "create_dp_workspace":
            raise RuntimeError("Injected failure during create_dp_workspace")
        ext_id = f"dp-ws-{secrets.token_hex(4)}"
        url = f"https://{slug}.{self.workspace_domain}"
        self.created_workspaces[ext_id] = {
            "workspace_id": workspace_id,
            "org_name": org_name,
            "slug": slug,
            "residency_zone": residency_zone,
            "url": url,
        }
        return ProvisionedWorkspaceRef(external_workspace_id=ext_id, workspace_url=url)

    async def deprovision_workspace(
        self, *, external_workspace_id: str, idempotency_key: str
    ) -> None:
        self.created_workspaces.pop(external_workspace_id, None)
        self.deprovisioned_workspaces.append(external_workspace_id)

    async def push_entitlements(
        self,
        *,
        external_workspace_id: str,
        capability_jwt: str,
        snapshot_summary: dict[str, Any],
        idempotency_key: str,
    ) -> None:
        if self.fail_on_step == "push_entitlement_snapshot":
            raise RuntimeError("Injected failure during push_entitlement_snapshot")
        self.pushed_entitlements.append(
            {
                "external_workspace_id": external_workspace_id,
                "capability_jwt": capability_jwt,
                "summary": snapshot_summary,
            }
        )

    async def sync_member(
        self,
        *,
        external_workspace_id: str,
        email: str,
        full_name: str,
        role: str,
        is_active: bool,
        idempotency_key: str,
    ) -> SyncedMemberRef:
        if self.fail_on_step == "bootstrap_org_admin":
            raise RuntimeError("Injected failure during bootstrap_org_admin")
        ext_uid = f"dp-usr-{secrets.token_hex(4)}"
        self.synced_members.append(
            {
                "external_workspace_id": external_workspace_id,
                "email": email,
                "role": role,
                "is_active": is_active,
                "external_user_id": ext_uid,
            }
        )
        return SyncedMemberRef(external_user_id=ext_uid)

    async def verify_health(self, *, external_workspace_id: str, workspace_url: str) -> bool:
        if self.fail_on_step == "verify_workspace_health":
            raise RuntimeError("Injected failure during verify_workspace_health")
        return external_workspace_id in self.created_workspaces


_override_adapter: DataPlaneAdapter | None = None


def set_data_plane_adapter_override(adapter: DataPlaneAdapter | None) -> None:
    """Allow tests to inject a mock/fault-injecting DataPlaneAdapter."""
    global _override_adapter
    _override_adapter = adapter


def resolve_data_plane_adapter(cell: RegionCell) -> DataPlaneAdapter:
    """Select the appropriate DataPlaneAdapter for a regional cell."""
    if _override_adapter is not None:
        return _override_adapter
    if get_settings().data_plane_use_mock:
        return MockDataPlaneAdapter(workspace_domain=cell.workspace_base_domain)
    if cell.adapter_type == "xt_onedrive_shim":
        return XtOneDriveAdapter(cell)
    return UnifiedDmsAdapter(cell)
