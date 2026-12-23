"""Hash-chained immutable AuditService."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.observability import get_request_id
from ews_control_plane.core.pagination import PageParams, PaginatedResponse
from ews_control_plane.domains.audit_governance.models import AuditLog
from ews_control_plane.domains.audit_governance.schemas import (
    AuditChainVerificationResponse,
    AuditLogResponse,
)

GENESIS_HASH = b"\x00" * 32


class AuditService:
    """Appends tamper-evident hash-chained records to audit_logs."""

    @staticmethod
    def _compute_entry_hash(
        *,
        prev_hash: bytes,
        seq_num: int,
        actor_type: str,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        before_jsonb: dict[str, Any] | None,
        after_jsonb: dict[str, Any] | None,
        reason: str | None,
        trace_id: str,
        created_utc: datetime,
    ) -> bytes:
        normalized_ts = (
            created_utc.replace(tzinfo=UTC)
            if created_utc.tzinfo is None
            else created_utc.astimezone(UTC)
        )
        canonical = json.dumps(
            {
                "seq_num": seq_num,
                "actor_type": actor_type,
                "actor_id": actor_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "before": before_jsonb,
                "after": after_jsonb,
                "reason": reason,
                "trace_id": trace_id,
                "created_utc": normalized_ts.isoformat(),
            },
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(prev_hash + canonical).digest()

    @classmethod
    async def record(
        cls,
        session: AsyncSession,
        *,
        actor_type: str,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        actor_email: str | None = None,
        actor_role: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        reason: str | None = None,
        ip_address: str | None = None,
    ) -> AuditLog:
        """Append a new hash-chained audit entry inside the caller's transaction."""
        last_stmt = select(AuditLog).order_by(AuditLog.seq_num.desc()).limit(1)
        last_row = (await session.execute(last_stmt)).scalar_one_or_none()

        prev_hash = last_row.entry_hash if last_row is not None else GENESIS_HASH
        next_seq = (last_row.seq_num + 1) if last_row is not None else 1
        now = utc_now()
        trace_id = get_request_id()

        entry_hash = cls._compute_entry_hash(
            prev_hash=prev_hash,
            seq_num=next_seq,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_jsonb=before,
            after_jsonb=after,
            reason=reason,
            trace_id=trace_id,
            created_utc=now,
        )

        entry = AuditLog(
            id=new_uuid7(),
            seq_num=next_seq,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_jsonb=before,
            after_jsonb=after,
            reason=reason,
            ip_address=ip_address,
            trace_id=trace_id,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            created_utc=now,
        )
        session.add(entry)
        await session.flush()
        return entry

    @classmethod
    async def verify_chain(cls, session: AsyncSession) -> AuditChainVerificationResponse:
        """Verify cryptographic integrity of the entire audit log hash chain."""
        stmt = select(AuditLog).order_by(AuditLog.seq_num.asc())
        rows = (await session.execute(stmt)).scalars().all()

        expected_prev = GENESIS_HASH
        for row in rows:
            if row.prev_hash != expected_prev:
                return AuditChainVerificationResponse(
                    valid=False,
                    checked_count=len(rows),
                    broken_at_seq=row.seq_num,
                    detail=f"Broken prev_hash link at seq_num={row.seq_num}.",
                )
            recomputed = cls._compute_entry_hash(
                prev_hash=row.prev_hash,
                seq_num=row.seq_num,
                actor_type=row.actor_type,
                actor_id=row.actor_id,
                action=row.action,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                before_jsonb=row.before_jsonb,
                after_jsonb=row.after_jsonb,
                reason=row.reason,
                trace_id=row.trace_id,
                created_utc=row.created_utc,
            )
            if recomputed != row.entry_hash:
                return AuditChainVerificationResponse(
                    valid=False,
                    checked_count=len(rows),
                    broken_at_seq=row.seq_num,
                    detail=f"Tampered payload hash mismatch at seq_num={row.seq_num}.",
                )
            expected_prev = row.entry_hash

        return AuditChainVerificationResponse(
            valid=True,
            checked_count=len(rows),
            broken_at_seq=None,
            detail="Audit log hash chain verified intact.",
        )

    @classmethod
    async def list_logs(
        cls,
        session: AsyncSession,
        *,
        page_params: PageParams,
        entity_type: str | None = None,
        action: str | None = None,
    ) -> PaginatedResponse[AuditLogResponse]:
        base = select(AuditLog)
        count_stmt = select(func.count()).select_from(AuditLog)

        if entity_type:
            base = base.where(AuditLog.entity_type == entity_type)
            count_stmt = count_stmt.where(AuditLog.entity_type == entity_type)
        if action:
            base = base.where(AuditLog.action == action)
            count_stmt = count_stmt.where(AuditLog.action == action)

        total = int((await session.execute(count_stmt)).scalar_one())
        rows = (
            (
                await session.execute(
                    base.order_by(AuditLog.seq_num.desc())
                    .offset(page_params.offset)
                    .limit(page_params.page_size)
                )
            )
            .scalars()
            .all()
        )
        items = [
            AuditLogResponse(
                id=r.id,
                seq_num=r.seq_num,
                actor_type=r.actor_type,
                actor_id=r.actor_id,
                actor_email=r.actor_email,
                actor_role=r.actor_role,
                action=r.action,
                entity_type=r.entity_type,
                entity_id=r.entity_id,
                before_jsonb=r.before_jsonb,
                after_jsonb=r.after_jsonb,
                reason=r.reason,
                ip_address=r.ip_address,
                trace_id=r.trace_id,
                entry_hash_hex=r.entry_hash.hex(),
                created_utc=r.created_utc,
            )
            for r in rows
        ]
        return PaginatedResponse.build(
            items, total=total, page=page_params.page, page_size=page_params.page_size
        )
