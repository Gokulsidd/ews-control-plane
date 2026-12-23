"""Enterprise AR Invoicing, Maker-Checker Wire Reconciliation, Credit Notes & ERP Export."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import ensure_utc, utc_now
from ews_control_plane.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.billing_finance.models import (
    CreditNote,
    Invoice,
    InvoiceLineItem,
    Payment,
    PaymentAttachment,
)
from ews_control_plane.domains.billing_finance.schemas import (
    CreditNoteCreateRequest,
    CreditNoteResponse,
    InvoiceLineResponse,
    InvoiceResponse,
    ManualPaymentSubmitRequest,
    PaymentAttachmentResponse,
    PaymentResponse,
    PaymentVerifyRequest,
)
from ews_control_plane.domains.catalog_cpq.deals_models import Deal, Quote, QuoteLineItem
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.onboarding_workflows.saga import WorkspaceProvisioningSaga
from ews_control_plane.domains.organizations.models import Organization
from ews_control_plane.domains.subscriptions_entitlements.models import (
    Subscription,
    SubscriptionItem,
)
from ews_control_plane.domains.workspaces_fleet.service import WorkspaceService

DUE_DAYS_BY_TERMS: dict[str, int] = {
    "immediate": 15,
    "net_15": 15,
    "net_30": 30,
    "net_60": 60,
    "free_trial": 30,
    "waived": 0,
}


class BillingFinanceService:
    """Enterprise AR ledger enforcing DB + Service Maker-Checker and unique transaction_ref."""

    @staticmethod
    def _gen_number(prefix: str) -> str:
        year = datetime.now(UTC).year
        return f"{prefix}-{year}-{secrets.token_hex(3).upper()}"

    @classmethod
    async def _hydrate_invoice(
        cls, session: AsyncSession, inv: Invoice, *, org_name: str | None = None
    ) -> InvoiceResponse:
        if org_name is None:
            org = (
                await session.execute(
                    select(Organization).where(Organization.id == inv.organization_id)
                )
            ).scalar_one_or_none()
            org_name = org.display_name if org else None
        lines = (
            (
                await session.execute(
                    select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == inv.id)
                )
            )
            .scalars()
            .all()
        )
        return InvoiceResponse(
            id=inv.id,
            invoice_number=inv.invoice_number,
            organization_id=inv.organization_id,
            organization_name=org_name,
            quote_id=inv.quote_id,
            deal_id=inv.deal_id,
            subscription_id=inv.subscription_id,
            invoice_type=inv.invoice_type,
            status=inv.status,
            currency_code=inv.currency_code,
            subtotal_minor=inv.subtotal_minor,
            discount_minor=inv.discount_minor,
            tax_name=inv.tax_name,
            tax_rate_bps=inv.tax_rate_bps,
            tax_minor=inv.tax_minor,
            total_minor=inv.total_minor,
            amount_paid_minor=inv.amount_paid_minor,
            balance_due_minor=max(0, inv.total_minor - inv.amount_paid_minor),
            erp_export_status=inv.erp_export_status,
            issued_utc=inv.issued_utc,
            due_utc=inv.due_utc,
            paid_utc=inv.paid_utc,
            lines=[InvoiceLineResponse.model_validate(line) for line in lines],
        )

    @classmethod
    async def _hydrate_payment(cls, session: AsyncSession, pay: Payment) -> PaymentResponse:
        inv = (
            await session.execute(select(Invoice).where(Invoice.id == pay.invoice_id))
        ).scalar_one_or_none()
        org = (
            await session.execute(
                select(Organization).where(Organization.id == pay.organization_id)
            )
        ).scalar_one_or_none()
        atts = (
            (
                await session.execute(
                    select(PaymentAttachment).where(PaymentAttachment.payment_id == pay.id)
                )
            )
            .scalars()
            .all()
        )
        return PaymentResponse(
            id=pay.id,
            invoice_id=pay.invoice_id,
            invoice_number=inv.invoice_number if inv else None,
            organization_id=pay.organization_id,
            organization_name=org.display_name if org else None,
            provider=pay.provider,
            method=pay.method,
            status=pay.status,
            currency_code=pay.currency_code,
            expected_minor=pay.expected_minor,
            received_minor=pay.received_minor,
            transaction_ref=pay.transaction_ref,
            submitted_by_actor=pay.submitted_by_actor,
            verified_by_admin_id=pay.verified_by_admin_id,
            verified_utc=pay.verified_utc,
            rejection_reason=pay.rejection_reason,
            notes=pay.notes,
            created_utc=pay.created_utc,
            attachments=[PaymentAttachmentResponse.model_validate(a) for a in atts],
        )

    @classmethod
    async def issue_invoice_for_quote(
        cls, session: AsyncSession, *, quote_id: uuid.UUID, actor: OpsPrincipal
    ) -> InvoiceResponse:
        quote = (
            await session.execute(select(Quote).where(Quote.id == quote_id))
        ).scalar_one_or_none()
        if quote is None:
            raise NotFoundError("Quote not found.", code="QUOTE_NOT_FOUND")
        if quote.status not in ("IssuedToBuyer", "Accepted"):
            raise ConflictError(
                f"Cannot issue invoice for quote in status '{quote.status}'.",
                code="INVALID_QUOTE_FOR_INVOICE",
            )

        existing = (
            await session.execute(
                select(Invoice).where(Invoice.quote_id == quote.id, Invoice.status != "Voided")
            )
        ).scalar_one_or_none()
        if existing is not None:
            return await cls._hydrate_invoice(session, existing)

        org = (
            await session.execute(
                select(Organization).where(Organization.id == quote.organization_id)
            )
        ).scalar_one()

        now = utc_now()
        due_days = DUE_DAYS_BY_TERMS.get(quote.payment_terms, 30)
        inv = Invoice(
            id=new_uuid7(),
            invoice_number=cls._gen_number("INV"),
            organization_id=org.id,
            quote_id=quote.id,
            deal_id=quote.deal_id,
            invoice_source="enterprise_ar",
            invoice_type="initial",
            status="Open",
            currency_code=quote.currency_code,
            subtotal_minor=quote.subtotal_minor,
            discount_minor=quote.discount_minor,
            tax_name=quote.tax_name,
            tax_rate_bps=quote.tax_rate_bps,
            tax_minor=quote.tax_minor,
            total_minor=quote.total_minor,
            amount_paid_minor=0,
            service_period_start_utc=now,
            service_period_end_utc=now + timedelta(days=30 * quote.contract_term_months),
            customer_tax_snapshot_jsonb={
                "legalName": org.legal_name,
                "countryCode": org.country_code,
                "taxId": org.tax_id,
                "billingEmail": org.billing_email,
                "poNumber": quote.po_number,
            },
            issued_utc=now,
            due_utc=now + timedelta(days=due_days),
        )
        session.add(inv)
        await session.flush()

        q_lines = (
            (
                await session.execute(
                    select(QuoteLineItem)
                    .where(QuoteLineItem.quote_id == quote.id)
                    .order_by(QuoteLineItem.sort_order.asc())
                )
            )
            .scalars()
            .all()
        )
        for ql in q_lines:
            session.add(
                InvoiceLineItem(
                    id=new_uuid7(),
                    invoice_id=inv.id,
                    description=ql.description,
                    item_code=ql.item_code,
                    quantity=ql.quantity,
                    unit_amount_minor=ql.unit_price_minor,
                    line_total_minor=ql.line_total_minor,
                )
            )

        await OutboxService.enqueue(
            session,
            subject="ews.v1.billing.invoice.issued",
            aggregate_type="invoice",
            aggregate_id=str(inv.id),
            event_type="ews.invoice.issued.v1",
            data={
                "invoiceId": str(inv.id),
                "invoiceNumber": inv.invoice_number,
                "organizationId": str(org.id),
                "totalMinor": inv.total_minor,
                "currency": inv.currency_code,
            },
        )
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="invoice.issued",
            entity_type="invoice",
            entity_id=str(inv.id),
            after={"invoiceNumber": inv.invoice_number, "totalMinor": inv.total_minor},
        )
        await session.commit()
        return await cls._hydrate_invoice(session, inv, org_name=org.display_name)

    @classmethod
    async def submit_manual_payment(
        cls,
        session: AsyncSession,
        *,
        invoice_id: uuid.UUID,
        req: ManualPaymentSubmitRequest,
        actor_type: str,
        actor_id: str,
        actor_email: str,
    ) -> PaymentResponse:
        inv = (
            await session.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
        ).scalar_one_or_none()
        if inv is None:
            raise NotFoundError("Invoice not found.", code="INVOICE_NOT_FOUND")
        if inv.status in ("Paid", "Voided"):
            raise ConflictError(
                f"Cannot record payment on invoice in status '{inv.status}'.",
                code="INVOICE_ALREADY_CLOSED",
            )

        txn_ref = req.transaction_ref.strip()
        dup = (
            await session.execute(
                select(Payment).where(
                    Payment.transaction_ref == txn_ref,
                    Payment.status.in_(["PendingReconciliation", "Settled"]),
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(
                f"Transaction reference '{txn_ref}' is already used on another payment.",
                code="DUPLICATE_TRANSACTION_REF",
            )

        balance_due = max(0, inv.total_minor - inv.amount_paid_minor)
        pay = Payment(
            id=new_uuid7(),
            invoice_id=inv.id,
            organization_id=inv.organization_id,
            provider="manual_wire" if req.method != "CorporatePO" else "corporate_po",
            method=req.method,
            status="PendingReconciliation",
            currency_code=inv.currency_code,
            expected_minor=balance_due,
            received_minor=req.claimed_amount_minor,
            transaction_ref=txn_ref,
            submitted_by_actor=f"{actor_type}:{actor_id}",
            notes=req.notes,
        )
        session.add(pay)
        await session.flush()

        if req.receipt_storage_key:
            session.add(
                PaymentAttachment(
                    id=new_uuid7(),
                    payment_id=pay.id,
                    storage_key=req.receipt_storage_key,
                    filename=req.receipt_filename or "receipt.pdf",
                    content_type=req.receipt_content_type or "application/pdf",
                    uploaded_by_actor=f"{actor_type}:{actor_id}",
                )
            )

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="payment.manual_submitted",
            entity_type="payment",
            entity_id=str(pay.id),
            after={
                "invoiceNumber": inv.invoice_number,
                "transactionRef": txn_ref,
                "claimedMinor": req.claimed_amount_minor,
            },
        )
        await session.commit()
        return await cls._hydrate_payment(session, pay)

    @classmethod
    async def verify_manual_payment(
        cls,
        session: AsyncSession,
        *,
        payment_id: uuid.UUID,
        req: PaymentVerifyRequest,
        principal: OpsPrincipal,
    ) -> PaymentResponse:
        pay = (
            await session.execute(select(Payment).where(Payment.id == payment_id).with_for_update())
        ).scalar_one_or_none()
        if pay is None:
            raise NotFoundError("Payment not found.", code="PAYMENT_NOT_FOUND")
        if pay.status != "PendingReconciliation":
            raise ConflictError(
                f"Payment is already finalized ('{pay.status}').", code="PAYMENT_ALREADY_VERIFIED"
            )

        # HARD MAKER-CHECKER ENFORCEMENT (mirrored by DB CHECK constraint!)
        if pay.submitted_by_actor == f"admin:{principal.admin_id}":
            raise ForbiddenError(
                "Maker-Checker violation: the admin who recorded a payment cannot verify it.",
                code="MAKER_CHECKER_VIOLATION",
            )

        inv = (
            await session.execute(
                select(Invoice).where(Invoice.id == pay.invoice_id).with_for_update()
            )
        ).scalar_one()

        now = utc_now()
        pay.verified_by_admin_id = principal.admin_id
        pay.verified_utc = now
        pay.version += 1

        if req.decision == "Rejected":
            pay.status = "Rejected"
            pay.received_minor = 0
            pay.rejection_reason = req.note
        else:
            pay.received_minor = req.received_minor
            inv.amount_paid_minor += req.received_minor
            remaining = inv.total_minor - inv.amount_paid_minor
            # Wire-fee tolerance up to 2% if explicitly accepted by Key Accountant
            tolerance_minor = (inv.total_minor * 200) // 10_000
            fully_settled = remaining <= 0 or (
                req.accept_wire_fee_tolerance and remaining <= tolerance_minor
            )

            if req.decision == "Settled" and fully_settled:
                pay.status = "Settled"
                pay.settled_utc = now
                inv.status = "Paid"
                inv.paid_utc = now
                inv.version += 1
                await OutboxService.enqueue(
                    session,
                    subject="ews.v1.billing.invoice.settled",
                    aggregate_type="invoice",
                    aggregate_id=str(inv.id),
                    event_type="ews.invoice.settled.v1",
                    data={
                        "invoiceId": str(inv.id),
                        "invoiceNumber": inv.invoice_number,
                        "paymentId": str(pay.id),
                        "receivedMinor": req.received_minor,
                        "currency": inv.currency_code,
                    },
                )
                # Auto-provision Enterprise Workspace if linked to Accepted immediate-pay Quote!
                await cls._maybe_provision_on_settlement(session, inv=inv, verifier=principal)
            else:
                pay.status = "ShortPaid"
                pay.settled_utc = now
                inv.status = "PartiallyPaid"
                inv.version += 1

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action=f"payment.{pay.status.lower()}",
            entity_type="payment",
            entity_id=str(pay.id),
            after={
                "invoiceStatus": inv.status,
                "receivedMinor": pay.received_minor,
                "amountPaidMinor": inv.amount_paid_minor,
            },
            reason=req.note,
        )
        await session.commit()
        return await cls._hydrate_payment(session, pay)

    @classmethod
    async def _maybe_provision_on_settlement(
        cls, session: AsyncSession, *, inv: Invoice, verifier: OpsPrincipal
    ) -> None:
        if inv.quote_id is None or inv.deal_id is None:
            return
        deal = (
            await session.execute(select(Deal).where(Deal.id == inv.deal_id))
        ).scalar_one_or_none()
        if deal is None or deal.provisioned_workspace_id is not None:
            return
        quote = (
            await session.execute(select(Quote).where(Quote.id == inv.quote_id))
        ).scalar_one_or_none()
        if quote is None or quote.status != "Accepted":
            return
        org = (
            await session.execute(
                select(Organization).where(Organization.id == inv.organization_id)
            )
        ).scalar_one()
        owner_id = quote.accepted_by_user_id or org.primary_contact_user_id
        if owner_id is None:
            return

        ws, _cell = await WorkspaceService.create_workspace_record(
            session,
            org_id=org.id,
            slug=deal.workspace_slug,
            cell_code=deal.requested_cell_code,
            residency_zone=deal.requested_residency_zone,
            environment="production",
            deployment_model=deal.requested_deployment_model,
            seat_limit=quote.seats,
            actor_type="admin",
            actor_id=str(verifier.admin_id),
            actor_email=verifier.email,
        )
        now = utc_now()
        sub = Subscription(
            id=new_uuid7(),
            organization_id=org.id,
            workspace_id=ws.id,
            source_quote_id=quote.id,
            billing_engine="enterprise_contract",
            plan_code=quote.plan_code,
            status="Active",
            billing_interval=quote.billing_interval,
            currency_code=quote.currency_code,
            seat_count=quote.seats,
            current_period_start_utc=now,
            current_period_end_utc=now + timedelta(days=30 * quote.contract_term_months),
            auto_renew=True,
        )
        session.add(sub)
        await session.flush()

        q_lines = (
            (await session.execute(select(QuoteLineItem).where(QuoteLineItem.quote_id == quote.id)))
            .scalars()
            .all()
        )
        for ql in q_lines:
            session.add(
                SubscriptionItem(
                    id=new_uuid7(),
                    subscription_id=sub.id,
                    item_type=ql.item_type,
                    item_code=ql.item_code,
                    quantity=ql.quantity,
                    unit_amount_minor=ql.unit_price_minor,
                    currency_code=quote.currency_code,
                )
            )
        inv.subscription_id = sub.id
        await session.flush()

        ws = await WorkspaceProvisioningSaga.execute(
            session,
            workspace_id=ws.id,
            subscription_id=sub.id,
            owner_user_id=owner_id,
            actor_type="system",
            actor_id=f"invoice-settled:{inv.invoice_number}",
        )
        deal.provisioned_workspace_id = ws.id
        deal.stage = "ClosedWon"
        deal.version += 1

    @classmethod
    async def issue_credit_note(
        cls,
        session: AsyncSession,
        *,
        invoice_id: uuid.UUID,
        req: CreditNoteCreateRequest,
        principal: OpsPrincipal,
    ) -> CreditNoteResponse:
        inv = (
            await session.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
        ).scalar_one_or_none()
        if inv is None:
            raise NotFoundError("Invoice not found.", code="INVOICE_NOT_FOUND")
        if req.amount_minor > inv.total_minor:
            raise BadRequestError(
                "Credit note amount cannot exceed invoice total.", code="CREDIT_EXCEEDS_INVOICE"
            )

        cn = CreditNote(
            id=new_uuid7(),
            credit_note_number=cls._gen_number("CN"),
            invoice_id=inv.id,
            organization_id=inv.organization_id,
            amount_minor=req.amount_minor,
            currency_code=inv.currency_code,
            reason=req.reason,
            issued_by_admin_id=principal.admin_id,
        )
        session.add(cn)
        if req.amount_minor == inv.total_minor and inv.amount_paid_minor == 0:
            inv.status = "Voided"
            inv.version += 1
        await session.flush()

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="credit_note.issued",
            entity_type="credit_note",
            entity_id=str(cn.id),
            after={"creditNoteNumber": cn.credit_note_number, "amountMinor": cn.amount_minor},
            reason=req.reason,
        )
        await session.commit()
        return CreditNoteResponse.model_validate(cn)

    @classmethod
    async def list_invoices(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID | None = None,
        status_filter: str | None = None,
    ) -> list[InvoiceResponse]:
        stmt = select(Invoice).order_by(Invoice.issued_utc.desc())
        if org_id is not None:
            stmt = stmt.where(Invoice.organization_id == org_id)
        if status_filter:
            stmt = stmt.where(Invoice.status == status_filter)
        rows = (await session.execute(stmt)).scalars().all()
        return [await cls._hydrate_invoice(session, r) for r in rows]

    @classmethod
    async def list_payments(
        cls, session: AsyncSession, *, status_filter: str | None = None
    ) -> list[PaymentResponse]:
        stmt = select(Payment).order_by(Payment.created_utc.desc())
        if status_filter:
            stmt = stmt.where(Payment.status == status_filter)
        rows = (await session.execute(stmt)).scalars().all()
        return [await cls._hydrate_payment(session, r) for r in rows]

    @classmethod
    async def export_erp_batch(
        cls, session: AsyncSession, *, principal: OpsPrincipal
    ) -> dict[str, Any]:
        rows = (
            (
                await session.execute(
                    select(Invoice).where(
                        Invoice.erp_export_status == "pending",
                        Invoice.status.in_(["Open", "PartiallyPaid", "Paid"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        exported_items: list[dict[str, Any]] = []
        for inv in rows:
            inv.erp_export_status = "exported"
            exported_items.append(
                {
                    "invoiceNumber": inv.invoice_number,
                    "organizationId": str(inv.organization_id),
                    "currency": inv.currency_code,
                    "subtotalMinor": inv.subtotal_minor,
                    "taxMinor": inv.tax_minor,
                    "totalMinor": inv.total_minor,
                    "amountPaidMinor": inv.amount_paid_minor,
                    "status": inv.status,
                    "servicePeriodStartUtc": ensure_utc(inv.service_period_start_utc).isoformat(),
                    "servicePeriodEndUtc": ensure_utc(inv.service_period_end_utc).isoformat(),
                }
            )
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="finance.erp_batch_exported",
            entity_type="invoice",
            entity_id="batch",
            after={"exportedCount": len(exported_items)},
        )
        await session.commit()
        return {"exportedCount": len(exported_items), "records": exported_items}
