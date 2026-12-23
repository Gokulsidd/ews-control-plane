"""Temporal Durable Workflow definitions & worker entrypoint (optional runtime extra)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import get_db_manager
from ews_control_plane.domains.onboarding_workflows.saga import WorkspaceProvisioningSaga


@dataclass
class ProvisioningSagaInput:
    workspace_id: str
    subscription_id: str
    owner_user_id: str
    actor_type: str = "system"
    actor_id: str = "temporal-worker"


async def run_provisioning_saga_activity(params: ProvisioningSagaInput) -> str:
    """Temporal Activity executing our deterministic WorkspaceProvisioningSaga."""
    manager = get_db_manager()
    async with manager.session_factory() as session:
        ws = await WorkspaceProvisioningSaga.execute(
            session,
            workspace_id=uuid.UUID(params.workspace_id),
            subscription_id=uuid.UUID(params.subscription_id),
            owner_user_id=uuid.UUID(params.owner_user_id),
            actor_type=params.actor_type,
            actor_id=params.actor_id,
        )
        return ws.status


async def dispatch_temporal_provisioning_workflow(params: ProvisioningSagaInput) -> str:
    """Submit WorkspaceProvisioningSagaWorkflow to Temporal Server when TEMPORAL_ENABLED=true."""
    from temporalio.client import Client  # type: ignore[import-not-found]

    settings = get_settings()
    client = await Client.connect(settings.temporal_address, namespace=settings.temporal_namespace)
    workflow_id = f"ews-provision-ws-{params.workspace_id}"
    await client.start_workflow(
        "WorkspaceProvisioningSagaWorkflow",
        params,
        id=workflow_id,
        task_queue=settings.temporal_task_queue,
        execution_timeout=timedelta(minutes=15),
    )
    return workflow_id
