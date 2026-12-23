"""Idempotency-Key persistence and payload-hash verification."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, utc_now
from ews_control_plane.core.errors import UnprocessableError
from ews_control_plane.core.security import sha256_hex


class IdempotencyRecord(Base):
    """Stores completed mutating responses keyed by client Idempotency-Key."""

    __tablename__ = "idempotency_records"

    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    route_key: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IdempotencyService:
    """Guards mutating operations against duplicate retries and payload tampering."""

    @staticmethod
    def hash_payload(payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
        return sha256_hex(canonical)

    async def lookup(
        self,
        session: AsyncSession,
        *,
        idempotency_key: str,
        route_key: str,
        actor_fingerprint: str,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any]] | None:
        stmt = select(IdempotencyRecord).where(IdempotencyRecord.idempotency_key == idempotency_key)
        record = (await session.execute(stmt)).scalar_one_or_none()
        if record is None:
            return None

        req_hash = self.hash_payload(payload)
        if (
            record.route_key != route_key
            or record.actor_fingerprint != actor_fingerprint
            or record.request_sha256 != req_hash
        ):
            raise UnprocessableError(
                "Idempotency-Key was already used with a different request payload.",
                code="IDEMPOTENCY_PAYLOAD_MISMATCH",
            )
        return record.status_code, record.response_jsonb

    async def store(
        self,
        session: AsyncSession,
        *,
        idempotency_key: str,
        route_key: str,
        actor_fingerprint: str,
        payload: dict[str, Any],
        status_code: int,
        response_body: dict[str, Any],
        ttl_hours: int = 24,
    ) -> None:
        now = utc_now()
        record = IdempotencyRecord(
            idempotency_key=idempotency_key,
            route_key=route_key,
            actor_fingerprint=actor_fingerprint,
            request_sha256=self.hash_payload(payload),
            status_code=status_code,
            response_jsonb=response_body,
            created_utc=now,
            expires_utc=now + timedelta(hours=ttl_hours),
        )
        session.add(record)
