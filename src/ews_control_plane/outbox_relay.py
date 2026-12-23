"""Standalone Outbox Relay Worker process publishing PostgreSQL Outbox -> NATS JetStream."""

from __future__ import annotations

import asyncio

import structlog

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import get_db_manager
from ews_control_plane.core.observability import configure_logging
from ews_control_plane.domains.events_outbox.service import NatsJetStreamBus, OutboxService

logger = structlog.get_logger(__name__)


async def run_relay_loop(poll_interval_seconds: float = 1.0) -> None:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    bus = NatsJetStreamBus(settings.nats_url)
    await bus.connect()
    db_manager = get_db_manager()
    logger.info("outbox_relay.started", nats_url=settings.nats_url)
    try:
        while True:
            async with db_manager.session_factory() as session:
                published = await OutboxService.relay_pending_batch(session, bus=bus)
                if published > 0:
                    logger.info("outbox_relay.published_batch", count=published)
            await asyncio.sleep(poll_interval_seconds)
    finally:
        await bus.close()
        await db_manager.dispose()


if __name__ == "__main__":
    asyncio.run(run_relay_loop())
