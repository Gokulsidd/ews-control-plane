"""FastAPI routes for Customer Console Billing & Ops Finance Maker-Checker Reconciliation."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.storage import ObjectVaultService
from ews_control_plane.domains.billing_finance.schemas import (
    CreditNoteCreateRequest,
    CreditNoteResponse,
    InvoiceResponse,
    ManualPaymentSubmitRequest,
    PaymentResponse,
    PaymentVerifyRequest,
    ReceiptUploadUrlRequest,
    ReceiptUploadUrlResponse,
)
from ews_control_plane.domains.billing_finance.service import BillingFinanceService
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)

console_billing_router = APIRouter(
    prefix="/console", tags=["Customer Console — Billing & Invoices"]
)
ops_finance_router = APIRouter(prefix="/ops/finance", tags=["Ops — Finance & Maker-Checker"])


@console_billing_router.get("/orgs/{org_id}/invoices", response_model=list[InvoiceResponse])
async def list_console_invoices(
    org_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[InvoiceResponse]:
    return await BillingFinanceService.list_invoices(session, org_id=org_id)


@console_billing_router.post(
    "/invoices/{invoice_id}/receipt-upload-url", response_model=ReceiptUploadUrlResponse
)
async def get_console_receipt_upload_url(
    invoice_id: uuid.UUID,
    req: ReceiptUploadUrlRequest,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
) -> ReceiptUploadUrlResponse:
    res = ObjectVaultService.create_presigned_upload(
        category="payment-receipts", owner_id=str(invoice_id), filename=req.filename
    )
    return ReceiptUploadUrlResponse(
        storage_key=res.storage_key,
        upload_url=res.upload_url,
        expires_in_seconds=res.expires_in_seconds,
    )


@console_billing_router.post(
    "/invoices/{invoice_id}/submit-wire",
    response_model=PaymentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_customer_wire_payment(
    invoice_id: uuid.UUID,
    req: ManualPaymentSubmitRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> PaymentResponse:
    return await BillingFinanceService.submit_manual_payment(
        session,
        invoice_id=invoice_id,
        req=req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@ops_finance_router.post(
    "/quotes/{quote_id}/issue-invoice",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_invoice_from_quote(
    quote_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("invoices:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> InvoiceResponse:
    return await BillingFinanceService.issue_invoice_for_quote(
        session, quote_id=quote_id, actor=principal
    )


@ops_finance_router.get("/invoices", response_model=list[InvoiceResponse])
async def list_ops_invoices(
    status: str | None = Query(default=None),
    _principal: OpsPrincipal = Depends(require_ops_admin("payments:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[InvoiceResponse]:
    return await BillingFinanceService.list_invoices(session, status_filter=status)


@ops_finance_router.post(
    "/invoices/{invoice_id}/payments/manual",
    response_model=PaymentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_ops_manual_payment(
    invoice_id: uuid.UUID,
    req: ManualPaymentSubmitRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("payments:submit_manual")),
    session: AsyncSession = Depends(get_db_session),
) -> PaymentResponse:
    return await BillingFinanceService.submit_manual_payment(
        session,
        invoice_id=invoice_id,
        req=req,
        actor_type="admin",
        actor_id=str(principal.admin_id),
        actor_email=principal.email,
    )


@ops_finance_router.get("/payments", response_model=list[PaymentResponse])
async def list_ops_payments(
    status: str | None = Query(default=None),
    _principal: OpsPrincipal = Depends(require_ops_admin("payments:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[PaymentResponse]:
    return await BillingFinanceService.list_payments(session, status_filter=status)


@ops_finance_router.post("/payments/{payment_id}/verify", response_model=PaymentResponse)
async def verify_ops_manual_payment(
    payment_id: uuid.UUID,
    req: PaymentVerifyRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("payments:verify_manual")),
    session: AsyncSession = Depends(get_db_session),
) -> PaymentResponse:
    return await BillingFinanceService.verify_manual_payment(
        session, payment_id=payment_id, req=req, principal=principal
    )


@ops_finance_router.post(
    "/invoices/{invoice_id}/credit-notes",
    response_model=CreditNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_ops_credit_note(
    invoice_id: uuid.UUID,
    req: CreditNoteCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("credit_notes:issue")),
    session: AsyncSession = Depends(get_db_session),
) -> CreditNoteResponse:
    return await BillingFinanceService.issue_credit_note(
        session, invoice_id=invoice_id, req=req, principal=principal
    )


@ops_finance_router.post("/erp-export")
async def export_ops_erp_batch(
    principal: OpsPrincipal = Depends(require_ops_admin("invoices:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await BillingFinanceService.export_erp_batch(session, principal=principal)
