"""Pydantic schemas for AI Portal Chatbot, Escalation, Feedback, KB Ingest & Ops Copilot."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import EmailStr, Field

from ews_control_plane.core.pagination import CamelModel


class PortalChatRequest(CamelModel):
    conversation_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=1000)
    locale: Literal["en", "th"] = "en"
    route_context: str | None = Field(default="/", max_length=128)
    currency_code: Literal["USD", "INR", "THB"] = "USD"


class PortalChatResponse(CamelModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID
    reply: str
    citations: list[dict[str, Any]]
    cta_actions: list[dict[str, str]]
    redacted_pii_types: list[str]
    provider: str
    model: str


class PortalEscalateRequest(CamelModel):
    conversation_id: uuid.UUID | None = None
    lead_name: str = Field(min_length=2, max_length=200)
    lead_email: EmailStr
    lead_company: str | None = Field(default=None, max_length=255)
    country_code: str = Field(default="US", min_length=2, max_length=2)
    summary: str = Field(min_length=5, max_length=2000)


class PortalEscalateResponse(CamelModel):
    id: uuid.UUID
    status: str
    country_code: str
    created_utc: datetime


class PortalFeedbackRequest(CamelModel):
    message_id: uuid.UUID
    score: Literal[-1, 1]


class KbDocumentIngestRequest(CamelModel):
    slug: str = Field(min_length=3, max_length=128)
    domain: Literal["product", "plans", "onboarding", "faq", "legal"] = "product"
    locale: Literal["en", "th"] = "en"
    title: str = Field(min_length=3, max_length=255)
    body: str = Field(min_length=10, max_length=20_000)


class OpsCopilotAssessmentResponse(CamelModel):
    id: uuid.UUID
    deal_id: uuid.UUID
    assessment_type: str
    risk_level: str
    signals_jsonb: list[dict[str, Any]]
    output_text: str
    model: str
    prompt_version: str
    created_utc: datetime
