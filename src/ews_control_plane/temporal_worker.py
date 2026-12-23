"""Standalone Temporal Python Worker hosting EWS Control Plane workflows & activities."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import structlog

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.observability import configure_logging
from ews_control_plane.domains.onboarding_workflows.temporal_workflows import (
    ProvisioningSagaInput,
    run_provisioning_saga_activity,
)

logger = structlog.get_logger(__name__)


async def main() -> None:
    from temporalio import activity, workflow  # type: ignore[import-not-found]
    from temporalio.client import Client  # type: ignore[import-not-found]
    from temporalio.common import RetryPolicy  # type: ignore[import-not-found]
    from temporalio.worker import Worker  # type: ignore[import-not-found]

    settings = get_settings()
    configure_logging(debug=settings.app_debug)

    @activity.defn(name="run_provisioning_saga_activity")
    async def _provision_activity(params: ProvisioningSagaInput) -> str:
        return await run_provisioning_saga_activity(params)

    @workflow.defn(name="WorkspaceProvisioningSagaWorkflow")
    class WorkspaceProvisioningSagaWorkflow:
        @workflow.run
        async def run(self, params: ProvisioningSagaInput) -> str:
            return await workflow.execute_activity(
                _provision_activity,
                params,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=5),
                    backoff_coefficient=2.0,
                    maximum_attempts=4,
                ),
            )

    client = await Client.connect(settings.temporal_address, namespace=settings.temporal_namespace)
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        workflows=[WorkspaceProvisioningSagaWorkflow],
        activities=[_provision_activity],
    )
    logger.info(
        "temporal_worker.started",
        address=settings.temporal_address,
        task_queue=settings.temporal_task_queue,
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
