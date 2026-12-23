"""ORM models for idempotent Webhook Event deduplication."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, UUIDType, utc_now
from ews_control_plane.core.ids import new_uuid7


class WebhookEvent(Base):
    """Deduplicated log of verified external provider webhooks (Stripe, Razorpay)."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id", name="uq_webhook_provider_event"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    signature_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payload_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="received", nullable=False
    )  # received | processed | failed | ignored
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    processed_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
