"""Pydantic schemas for Invoices, Maker-Checker Payments, S3 Receipts & Credit Notes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from ews_control_plane.core.pagination import CamelModel


class InvoiceLineResponse(CamelModel):
    id: uuid.UUID
    description: str
    item_code: str
    quantity: int
    unit_amount_minor: int
    line_total_minor: int


class InvoiceResponse(CamelModel):
    id: uuid.UUID
    invoice_number: str
    organization_id: uuid.UUID
    organization_name: str | None = None
    quote_id: uuid.UUID | None = None
    deal_id: uuid.UUID | None = None
    subscription_id: uuid.UUID | None = None
    invoice_type: str
    status: str
    currency_code: str
    subtotal_minor: int
    discount_minor: int
    tax_name: str
    tax_rate_bps: int
    tax_minor: int
    total_minor: int
    amount_paid_minor: int
    balance_due_minor: int
    erp_export_status: str
    issued_utc: datetime
    due_utc: datetime
    paid_utc: datetime | None = None
    lines: list[InvoiceLineResponse] = Field(default_factory=list)


class ManualPaymentSubmitRequest(CamelModel):
    method: Literal["BankTransfer", "WireACH", "CorporatePO", "Cheque"] = "BankTransfer"
    transaction_ref: str = Field(min_length=3, max_length=160)
    claimed_amount_minor: int = Field(gt=0)
    notes: str | None = Field(default=None, max_length=1000)
    receipt_storage_key: str | None = Field(default=None, max_length=512)
    receipt_filename: str | None = Field(default=None, max_length=255)
    receipt_content_type: str | None = Field(default=None, max_length=128)


class PaymentVerifyRequest(CamelModel):
    decision: Literal["Settled", "ShortPaid", "Rejected"]
    received_minor: int = Field(ge=0)
    note: str = Field(min_length=2, max_length=1000)
    accept_wire_fee_tolerance: bool = False


class ReceiptUploadUrlRequest(CamelModel):
    filename: str = Field(min_length=3, max_length=255)
    content_type: str = Field(default="application/pdf", max_length=128)


class ReceiptUploadUrlResponse(CamelModel):
    storage_key: str
    upload_url: str
    expires_in_seconds: int


class PaymentAttachmentResponse(CamelModel):
    id: uuid.UUID
    storage_key: str
    filename: str
    content_type: str
    uploaded_by_actor: str
    created_utc: datetime


class PaymentResponse(CamelModel):
    id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_number: str | None = None
    organization_id: uuid.UUID
    organization_name: str | None = None
    provider: str
    method: str
    status: str
    currency_code: str
    expected_minor: int
    received_minor: int
    transaction_ref: str | None = None
    submitted_by_actor: str
    verified_by_admin_id: uuid.UUID | None = None
    verified_utc: datetime | None = None
    rejection_reason: str | None = None
    notes: str | None = None
    created_utc: datetime
    attachments: list[PaymentAttachmentResponse] = Field(default_factory=list)


class CreditNoteCreateRequest(CamelModel):
    amount_minor: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=1000)


class CreditNoteResponse(CamelModel):
    id: uuid.UUID
    credit_note_number: str
    invoice_id: uuid.UUID
    organization_id: uuid.UUID
    amount_minor: int
    currency_code: str
    reason: str
    issued_by_admin_id: uuid.UUID
    issued_utc: datetime
