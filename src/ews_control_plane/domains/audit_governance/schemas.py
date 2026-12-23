"""Pydantic schemas for audit ledger responses."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from ews_control_plane.core.pagination import CamelModel


class AuditLogResponse(CamelModel):
    id: uuid.UUID
    seq_num: int
    actor_type: str
    actor_id: str
    actor_email: str | None = None
    actor_role: str | None = None
    action: str
    entity_type: str
    entity_id: str
    before_jsonb: dict[str, Any] | None = None
    after_jsonb: dict[str, Any] | None = None
    reason: str | None = None
    ip_address: str | None = None
    trace_id: str
    entry_hash_hex: str
    created_utc: datetime


class AuditChainVerificationResponse(CamelModel):
    valid: bool
    checked_count: int
    broken_at_seq: int | None = None
    detail: str
