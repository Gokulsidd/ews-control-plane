"""EventBus protocol (NATS JetStream + InMemory test bus) and Transactional Outbox Relay."""

from __future__ import annotations

import contextlib
import json
import uuid
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.observability import get_request_id
from ews_control_plane.core.pagination import CamelModel
from ews_control_plane.domains.events_outbox.models import OutboxEvent


class OutboxEventResponse(CamelModel):
    id: uuid.UUID
    event_id: uuid.UUID
    subject: str
    aggregate_type: str
    aggregate_id: str
    event_type: str
    schema_version: str
    status: str
    attempts: int
    last_error: str | None = None
    created_utc: Any
    published_utc: Any | None = None


class EventBus(Protocol):
    """Abstract durable event publisher (NATS JetStream in prod, InMemory in tests)."""

    async def publish(self, *, subject: str, event_id: str, payload: dict[str, Any]) -> None: ...


class InMemoryEventBus:
    """In-memory EventBus capturing published CloudEvents for local dev & tests."""

    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    async def publish(self, *, subject: str, event_id: str, payload: dict[str, Any]) -> None:
        self.published.append({"subject": subject, "event_id": event_id, "payload": payload})


class NatsJetStreamBus:
    """Production NATS JetStream publisher using CloudEvents JSON payloads & Nats-Msg-Id dedup."""

    def __init__(self, nats_url: str, *, stream_name: str = "EWS_CONTROL_PLANE") -> None:
        self._nats_url = nats_url
        self._stream_name = stream_name
        self._nc: Any = None
        self._js: Any = None

    async def connect(self) -> None:
        import nats  # type: ignore[import-not-found]

        self._nc = await nats.connect(self._nats_url)
        self._js = self._nc.jetstream()
        with contextlib.suppress(Exception):
            await self._js.add_stream(
                name=self._stream_name,
                subjects=["ews.v1.>"],
            )

    async def publish(self, *, subject: str, event_id: str, payload: dict[str, Any]) -> None:
        if self._js is None:
            await self.connect()
        body = json.dumps(payload, default=str, separators=(",", ":")).encode("utf-8")
        await self._js.publish(subject, body, headers={"Nats-Msg-Id": event_id})

    async def close(self) -> None:
        if self._nc is not None:
            await self._nc.drain()


_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    global _event_bus
    if _event_bus is None:
        _event_bus = InMemoryEventBus()
    return _event_bus


def set_event_bus(bus: EventBus | None) -> None:
    global _event_bus
    _event_bus = bus


class OutboxService:
    """Writes CloudEvents v1.0 outbox rows atomically and relays pending batches."""

    MAX_ATTEMPTS = 5

    @classmethod
    async def enqueue(
        cls,
        session: AsyncSession,
        *,
        subject: str,
        aggregate_type: str,
        aggregate_id: str,
        event_type: str,
        data: dict[str, Any],
        schema_version: str = "1.0",
    ) -> OutboxEvent:
        """Insert a CloudEvents v1.0 outbox row inside the active DB transaction."""
        event_uuid = new_uuid7()
        now = utc_now()
        cloudevent = {
            "specversion": "1.0",
            "id": str(event_uuid),
            "source": "urn:xectec:ews:control-plane",
            "type": event_type,
            "subject": subject,
            "time": now.isoformat(),
            "datacontenttype": "application/json",
            "traceid": get_request_id(),
            "schemaversion": schema_version,
            "data": data,
        }
        row = OutboxEvent(
            id=new_uuid7(),
            event_id=event_uuid,
            subject=subject,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            schema_version=schema_version,
            payload_jsonb=cloudevent,
            status="pending",
            attempts=0,
            next_attempt_utc=now,
            created_utc=now,
        )
        session.add(row)
        await session.flush()
        return row

    @classmethod
    async def relay_pending_batch(
        cls, session: AsyncSession, *, bus: EventBus | None = None, batch_size: int = 50
    ) -> int:
        """Publish due pending outbox events with retry backoff and DLQ transition."""
        publisher = bus or get_event_bus()
        now = utc_now()
        stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.status == "pending", OutboxEvent.next_attempt_utc <= now)
            .order_by(OutboxEvent.created_utc.asc())
            .limit(batch_size)
        )
        rows = (await session.execute(stmt)).scalars().all()
        published_count = 0

        for row in rows:
            try:
                await publisher.publish(
                    subject=row.subject,
                    event_id=str(row.event_id),
                    payload=row.payload_jsonb,
                )
                row.status = "published"
                row.published_utc = utc_now()
                row.last_error = None
                published_count += 1
            except Exception as exc:  # noqa: BLE001
                row.attempts += 1
                row.last_error = str(exc)[:1000]
                if row.attempts >= cls.MAX_ATTEMPTS:
                    row.status = "dead_letter"
                else:
                    backoff_seconds = min(300, 5 * (2 ** (row.attempts - 1)))
                    row.next_attempt_utc = utc_now() + timedelta(seconds=backoff_seconds)

        if rows:
            await session.commit()
        return published_count

    @classmethod
    async def list_events(
        cls, session: AsyncSession, *, status_filter: str | None = None, limit: int = 50
    ) -> list[OutboxEventResponse]:
        stmt = select(OutboxEvent).order_by(OutboxEvent.created_utc.desc()).limit(limit)
        if status_filter:
            stmt = stmt.where(OutboxEvent.status == status_filter)
        rows = (await session.execute(stmt)).scalars().all()
        return [OutboxEventResponse.model_validate(r) for r in rows]
