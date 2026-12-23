"""ORM model for Transactional Outbox events (CloudEvents v1.0 -> NATS JetStream)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, UUIDType, utc_now
from ews_control_plane.core.ids import new_uuid7


class OutboxEvent(Base):
    """Atomic outbox row written in the same DB transaction as domain state changes."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_pending_poll", "status", "next_attempt_utc"),
        Index("ix_outbox_aggregate", "aggregate_type", "aggregate_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, unique=True, nullable=False, default=new_uuid7
    )
    subject: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0", nullable=False)
    payload_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="pending", nullable=False
    )  # pending | published | dead_letter
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    published_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
