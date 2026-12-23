"""AI Platform services: Hybrid-RAG Portal Chatbot & Enterprise Ops Deal/KYC Copilot."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.errors import NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.redis_client import get_ephemeral_store
from ews_control_plane.core.security import sha256_hex
from ews_control_plane.domains.ai_platform.models import (
    AiConversation,
    AiEscalation,
    AiKbChunk,
    AiKbDocument,
    AiMessage,
    AiRiskAssessment,
)
from ews_control_plane.domains.ai_platform.pii_scrubber import scrub_pii
from ews_control_plane.domains.ai_platform.rag import (
    AiGateway,
    compute_embedding,
    filter_allowlisted_ctas,
    hybrid_rrf_rank,
)
from ews_control_plane.domains.ai_platform.schemas import (
    KbDocumentIngestRequest,
    OpsCopilotAssessmentResponse,
    PortalChatRequest,
    PortalChatResponse,
    PortalEscalateRequest,
    PortalEscalateResponse,
)
from ews_control_plane.domains.catalog_cpq.deals_models import Deal, DealActivity
from ews_control_plane.domains.catalog_cpq.service import CatalogService
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.organizations.models import Organization

DISPOSABLE_EMAIL_DOMAINS = frozenset(
    {"mailinator.com", "tempmail.com", "guerrillamail.com", "10minutemail.com", "yopmail.com"}
)


class AiPlatformService:
    """Powers Portal Hybrid-RAG Chatbot and HITL Enterprise Ops Copilot."""

    @classmethod
    async def ingest_kb_document(cls, session: AsyncSession, req: KbDocumentIngestRequest) -> int:
        slug = req.slug.strip().lower()
        body_hash = sha256_hex(req.body)
        doc = (
            await session.execute(select(AiKbDocument).where(AiKbDocument.slug == slug))
        ).scalar_one_or_none()
        if doc is None:
            doc = AiKbDocument(
                id=new_uuid7(),
                slug=slug,
                domain=req.domain,
                locale=req.locale,
                title=req.title,
                content_sha256=body_hash,
                version=1,
                is_active=True,
            )
            session.add(doc)
            await session.flush()
        else:
            doc.title = req.title
            doc.domain = req.domain
            doc.locale = req.locale
            doc.content_sha256 = body_hash
            doc.version += 1
            await session.execute(delete(AiKbChunk).where(AiKbChunk.document_id == doc.id))

        paragraphs = [p.strip() for p in req.body.split("\n\n") if p.strip()]
        for idx, para in enumerate(paragraphs):
            session.add(
                AiKbChunk(
                    id=new_uuid7(),
                    document_id=doc.id,
                    chunk_index=idx,
                    locale=req.locale,
                    content=para,
                    embedding_json=compute_embedding(f"{req.title} {para}"),
                    metadata_jsonb={"title": req.title, "slug": slug, "domain": req.domain},
                )
            )
        await session.commit()
        return len(paragraphs)

    @classmethod
    async def portal_chat(
        cls, session: AsyncSession, req: PortalChatRequest, *, client_ip: str
    ) -> PortalChatResponse:
        # Rate-limit public AI chat per IP
        await get_ephemeral_store().check_rate_limit(
            f"ai_chat:{client_ip}", limit=30, window_seconds=300
        )

        # 1. Mandatory PII Scrubbing before any LLM or DB persistence
        scrubbed = scrub_pii(req.message)

        conv: AiConversation | None = None
        if req.conversation_id is not None:
            conv = (
                await session.execute(
                    select(AiConversation).where(AiConversation.id == req.conversation_id)
                )
            ).scalar_one_or_none()
        if conv is None:
            conv = AiConversation(
                id=new_uuid7(),
                surface="portal_chatbot",
                session_fingerprint=sha256_hex(client_ip)[:32],
                locale=req.locale,
                route_context=req.route_context,
            )
            session.add(conv)
            await session.flush()

        session.add(
            AiMessage(
                id=new_uuid7(),
                conversation_id=conv.id,
                role="user",
                content_redacted=scrubbed.redacted_text,
            )
        )

        # 2. Hybrid RAG (Vector Cosine + Lexical BM25 via RRF)
        chunk_rows = (
            (await session.execute(select(AiKbChunk).where(AiKbChunk.locale == req.locale)))
            .scalars()
            .all()
        )
        if not chunk_rows:
            chunk_rows = (await session.execute(select(AiKbChunk))).scalars().all()

        chunk_dicts = [
            {
                "id": str(c.id),
                "content": c.content,
                "embedding": c.embedding_json,
                "metadata": c.metadata_jsonb,
            }
            for c in chunk_rows
        ]
        top_chunks = hybrid_rrf_rank(scrubbed.redacted_text, chunk_dicts, top_k=3)
        citations = [
            {
                "slug": c["metadata"].get("slug", "ews-kb"),
                "title": c["metadata"].get("title", "EWS Knowledge Base"),
            }
            for c in top_chunks
        ]

        # 3. Live Catalog Pricing Tool Grounding (zero hallucinated pricing!)
        q_lower = scrubbed.redacted_text.lower()
        live_pricing_lines: list[str] = []
        if any(w in q_lower for w in ("price", "cost", "plan", "bronze", "silver", "gold", "free")):
            plans = await CatalogService.list_plans(session, currency_code=req.currency_code)
            for p in plans:
                if p.code == "free":
                    live_pricing_lines.append(
                        f"- {p.name}: 0 {req.currency_code} ({p.included_storage_gb} GB storage)"
                    )
                else:
                    annual = next(
                        (pr for pr in p.prices if pr.billing_interval == "annual"),
                        p.prices[0] if p.prices else None,
                    )
                    if annual:
                        amt = annual.unit_amount_minor / 100
                        live_pricing_lines.append(
                            f"- {p.name}: {amt:,.2f} {annual.currency_code}/seat/mo "
                            f"({annual.billing_interval}, {p.included_storage_gb} GB)"
                        )

        kb_snippets = "\n".join(f"• {c['content']}" for c in top_chunks)
        pricing_block = (
            "\n\nLive Catalog Pricing:\n" + "\n".join(live_pricing_lines)
            if live_pricing_lines
            else ""
        )
        fallback_reply = (
            f"Here is what XecTec EWS provides based on our verified documentation:\n"
            f"{kb_snippets or 'EWS offers Free, Bronze, Silver, and Gold multi-region DMS plans.'}"
            f"{pricing_block}"
        )

        completion = await AiGateway.complete(
            system_prompt=(
                "You are the XecTec EWS product & licensing assistant. Answer strictly from the "
                "provided context and live catalog pricing. Never invent prices or features."
            ),
            user_prompt=(
                f"Context:\n{kb_snippets}{pricing_block}\n\n"
                f"User Question ({req.locale}): {scrubbed.redacted_text}"
            ),
            grounded_fallback=fallback_reply,
        )

        raw_ctas = [
            {"label": "Launch Free Workspace", "href": "/signup"},
            {"label": "Compare Plans", "href": "/pricing"},
            {"label": "Request Enterprise Quote", "href": "/enterprise"},
        ]
        safe_ctas = filter_allowlisted_ctas(raw_ctas)

        assistant_msg = AiMessage(
            id=new_uuid7(),
            conversation_id=conv.id,
            role="assistant",
            content_redacted=completion.text,
            citations_jsonb=citations,
            cta_actions_jsonb=safe_ctas,
            provider=completion.provider,
            model=completion.model,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            latency_ms=completion.latency_ms,
        )
        session.add(assistant_msg)
        conv.last_message_utc = utc_now()
        await session.commit()

        return PortalChatResponse(
            conversation_id=conv.id,
            message_id=assistant_msg.id,
            reply=completion.text,
            citations=citations,
            cta_actions=safe_ctas,
            redacted_pii_types=scrubbed.redacted_types,
            provider=completion.provider,
            model=completion.model,
        )

    @classmethod
    async def escalate_lead(
        cls, session: AsyncSession, req: PortalEscalateRequest
    ) -> PortalEscalateResponse:
        esc = AiEscalation(
            id=new_uuid7(),
            conversation_id=req.conversation_id,
            lead_name=req.lead_name,
            lead_email=str(req.lead_email).lower(),
            lead_company=req.lead_company,
            country_code=req.country_code.upper(),
            summary=req.summary,
            status="open",
        )
        session.add(esc)
        await session.flush()

        await OutboxService.enqueue(
            session,
            subject=f"ews.v1.ai.escalations.{esc.country_code.lower()}.created",
            aggregate_type="ai_escalation",
            aggregate_id=str(esc.id),
            event_type="ews.ai.lead_escalated.v1",
            data={
                "escalationId": str(esc.id),
                "leadName": esc.lead_name,
                "countryCode": esc.country_code,
            },
        )
        await session.commit()
        return PortalEscalateResponse.model_validate(esc)

    @classmethod
    async def record_feedback(
        cls, session: AsyncSession, *, message_id: uuid.UUID, score: int
    ) -> dict[str, Any]:
        msg = (
            await session.execute(select(AiMessage).where(AiMessage.id == message_id))
        ).scalar_one_or_none()
        if msg is None:
            raise NotFoundError("AI message not found.", code="MESSAGE_NOT_FOUND")
        msg.feedback_score = score
        await session.commit()
        return {"messageId": str(msg.id), "feedbackScore": score}

    # === Enterprise Ops Copilot (Human-In-The-Loop) ===

    @classmethod
    async def run_deal_kyc_risk_scan(
        cls, session: AsyncSession, *, deal_id: uuid.UUID, principal: OpsPrincipal
    ) -> OpsCopilotAssessmentResponse:
        deal = (await session.execute(select(Deal).where(Deal.id == deal_id))).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        signals: list[dict[str, Any]] = []
        risk_points = 0

        if not org.tax_id:
            signals.append(
                {"code": "MISSING_TAX_ID", "severity": "medium", "detail": "Tax ID/GSTIN missing."}
            )
            risk_points += 2

        billing_domain = (org.billing_email or "").split("@")[-1].lower()
        if billing_domain in DISPOSABLE_EMAIL_DOMAINS:
            signals.append(
                {
                    "code": "DISPOSABLE_EMAIL_DOMAIN",
                    "severity": "high",
                    "detail": f"Disposable email domain detected ({billing_domain}).",
                }
            )
            risk_points += 5

        if deal.requested_deployment_model in ("dedicated_cloud", "on_premises"):
            signals.append(
                {
                    "code": "DEDICATED_DEPLOYMENT_REVIEW",
                    "severity": "low",
                    "detail": (
                        f"Requires Solutions Architect check ({deal.requested_deployment_model})."
                    ),
                }
            )
            risk_points += 1

        if deal.requested_seats >= 50:
            signals.append(
                {
                    "code": "HIGH_VOLUME_ENTERPRISE_DEAL",
                    "severity": "low",
                    "detail": (
                        f"{deal.requested_seats} seats requested — verify credit & Net terms."
                    ),
                }
            )
            risk_points += 1

        risk_level = "high" if risk_points >= 5 else "medium" if risk_points >= 2 else "low"
        summary = f"KYC Risk Level: {risk_level.upper()} ({len(signals)} signal(s)). " + (
            " | ".join(s["detail"] for s in signals)
            if signals
            else "No anomalies detected on org profile."
        )

        assessment = AiRiskAssessment(
            id=new_uuid7(),
            deal_id=deal.id,
            assessment_type="kyc_risk",
            risk_level=risk_level,
            signals_jsonb=signals,
            output_text=summary,
        )
        session.add(assessment)
        await session.commit()
        return OpsCopilotAssessmentResponse.model_validate(assessment)

    @classmethod
    async def summarize_deal_activities(
        cls, session: AsyncSession, *, deal_id: uuid.UUID, principal: OpsPrincipal
    ) -> OpsCopilotAssessmentResponse:
        deal = (await session.execute(select(Deal).where(Deal.id == deal_id))).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        acts = (
            (
                await session.execute(
                    select(DealActivity)
                    .where(DealActivity.deal_id == deal.id, DealActivity.deleted_utc.is_(None))
                    .order_by(DealActivity.created_utc.asc())
                )
            )
            .scalars()
            .all()
        )
        scrubbed_lines = [
            f"- [{a.activity_type}/{a.outcome or 'note'}] {scrub_pii(a.body).redacted_text}"
            for a in acts
        ]
        fallback = (
            f"Deal {deal.deal_code} ({org.display_name}, stage={deal.stage}) — "
            f"{len(acts)} logged activity item(s):\n"
            + ("\n".join(scrubbed_lines) if scrubbed_lines else "- No activities logged yet.")
        )
        comp = await AiGateway.complete(
            system_prompt="Summarize enterprise deal KYC/call activities into concise bullets.",
            user_prompt=fallback,
            grounded_fallback=fallback,
        )
        assessment = AiRiskAssessment(
            id=new_uuid7(),
            deal_id=deal.id,
            assessment_type="call_summary",
            risk_level="low",
            signals_jsonb=[{"activityCount": len(acts)}],
            output_text=comp.text,
            model=comp.model,
        )
        session.add(assessment)
        await session.commit()
        return OpsCopilotAssessmentResponse.model_validate(assessment)

    @classmethod
    async def draft_buyer_reply(
        cls,
        session: AsyncSession,
        *,
        deal_id: uuid.UUID,
        locale: str,
        principal: OpsPrincipal,
    ) -> OpsCopilotAssessmentResponse:
        deal = (await session.execute(select(Deal).where(Deal.id == deal_id))).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        # Strict grounding: NEVER claim sign-in is live before stage == ClosedWon!
        if deal.stage == "ClosedWon":
            status_sentence = (
                "Your dedicated EWS workspace is now active and ready for sign-in from your "
                "Customer Console."
            )
        elif deal.stage == "AwaitingSignatureOrPayment":
            status_sentence = (
                "Your commercial quote has passed all internal reviews and is ready for review "
                "and Purchase Order acceptance in your Customer Console."
            )
        else:
            status_sentence = (
                f"Your enterprise onboarding request ({deal.deal_code}) is currently in "
                f"'{deal.stage}'. Our team is finalizing your configuration and will notify you "
                f"once your quote is ready."
            )

        fallback = (
            f"Hello {org.display_name} Team,\n\n{status_sentence}\n\n"
            f"Best regards,\nXecTec Enterprise Onboarding Team"
        )
        comp = await AiGateway.complete(
            system_prompt=(
                f"Draft a concise, polite customer reply in locale '{locale}'. "
                "Never claim workspace sign-in is live unless stage is ClosedWon."
            ),
            user_prompt=f"Stage: {deal.stage}\nDraft base:\n{fallback}",
            grounded_fallback=fallback,
        )
        assessment = AiRiskAssessment(
            id=new_uuid7(),
            deal_id=deal.id,
            assessment_type="reply_draft",
            risk_level="low",
            signals_jsonb=[{"stage": deal.stage, "locale": locale, "hitlRequired": True}],
            output_text=comp.text,
            model=comp.model,
        )
        session.add(assessment)
        await session.commit()
        return OpsCopilotAssessmentResponse.model_validate(assessment)
