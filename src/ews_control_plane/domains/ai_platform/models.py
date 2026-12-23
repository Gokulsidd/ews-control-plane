"""ORM models for Hybrid-RAG Knowledge Base, Conversations, Escalations & Ops Copilot."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, TimestampMixin, UUIDType, utc_now
from ews_control_plane.core.ids import new_uuid7


class AiKbDocument(Base, TimestampMixin):
    """Versioned EWS product, pricing, compliance, or onboarding knowledge document."""

    __tablename__ = "ai_kb_documents"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    domain: Mapped[str] = mapped_column(String(32), nullable=False)  # product|plans|onboarding|faq
    locale: Mapped[str] = mapped_column(String(8), default="en", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AiKbChunk(Base):
    """Searchable chunk with lexical text & vector embedding for Hybrid RAG (RRF)."""

    __tablename__ = "ai_kb_chunks"
    __table_args__ = (Index("ix_ai_kb_chunks_doc_idx", "document_id", "chunk_index"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("ai_kb_documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    locale: Mapped[str] = mapped_column(String(8), default="en", nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_json: Mapped[list[float]] = mapped_column(JSONType, nullable=False)
    metadata_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AiConversation(Base):
    """Portal Chatbot or Enterprise Ops Copilot conversation thread."""

    __tablename__ = "ai_conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    surface: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # portal_chatbot | admin_copilot
    session_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    locale: Mapped[str] = mapped_column(String(8), default="en", nullable=False)
    route_context: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    last_message_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AiMessage(Base):
    """PII-redacted AI message with citations, allowlisted CTAs, telemetry & CSAT feedback."""

    __tablename__ = "ai_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    citations_jsonb: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    cta_actions_jsonb: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), default="local_grounded", nullable=False)
    model: Mapped[str] = mapped_column(String(64), default="grounded-rag-v1", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1.0", nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    feedback_score: Mapped[int | None] = mapped_column(Integer, nullable=True)  # -1 | 1
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AiEscalation(Base, TimestampMixin):
    """In-chat sales escalation lead routed to regional Enterprise Ops."""

    __tablename__ = "ai_escalations"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("ai_conversations.id", ondelete="SET NULL"), nullable=True
    )
    lead_name: Mapped[str] = mapped_column(String(200), nullable=False)
    lead_email: Mapped[str] = mapped_column(String(255), nullable=False)
    lead_company: Mapped[str | None] = mapped_column(String(255), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)


class AiRiskAssessment(Base):
    """Enterprise Ops Copilot output (KYC risk scan, call summary, HITL draft reply)."""

    __tablename__ = "ai_risk_assessments"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    deal_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assessment_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # kyc_risk | call_summary | reply_draft
    risk_level: Mapped[str] = mapped_column(String(16), default="low", nullable=False)
    signals_jsonb: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    output_text: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(64), default="ews-copilot-v1", nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1.0", nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
