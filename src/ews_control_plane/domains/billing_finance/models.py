"""ORM models for Enterprise Invoices, Maker-Checker Payments, S3 Receipts & Credit Notes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import (
    Base,
    JSONType,
    TimestampMixin,
    UUIDType,
    VersionedMixin,
    utc_now,
)
from ews_control_plane.core.ids import new_uuid7


class Invoice(Base, TimestampMixin, VersionedMixin):
    """Immutable Enterprise AR or Stripe-mirrored Invoice in integer minor units."""

    __tablename__ = "invoices"
    __table_args__ = (
        Index("ix_invoices_org_status", "organization_id", "status"),
        Index("ix_invoices_due_status", "status", "due_utc"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    invoice_number: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    quote_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("quotes.id", ondelete="SET NULL"), nullable=True
    )
    deal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("deals.id", ondelete="SET NULL"), nullable=True
    )
    invoice_source: Mapped[str] = mapped_column(
        String(24), default="enterprise_ar", nullable=False
    )  # enterprise_ar | stripe_mirror
    invoice_type: Mapped[str] = mapped_column(
        String(24), default="initial", nullable=False
    )  # initial | renewal | proration | addon
    supersedes_invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), default="Open", nullable=False
    )  # Draft | Open | PartiallyPaid | Paid | Overdue | Voided | Uncollectible
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tax_name: Mapped[str] = mapped_column(String(32), default="None", nullable=False)
    tax_rate_bps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount_paid_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    service_period_start_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    service_period_end_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    customer_tax_snapshot_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, nullable=False
    )
    pdf_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    erp_export_status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    issued_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    due_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InvoiceLineItem(Base):
    """Immutable line item on an Invoice."""

    __tablename__ = "invoice_line_items"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    item_code: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)


class Payment(Base, TimestampMixin, VersionedMixin):
    """Payment record with DB-enforced Maker-Checker constraint and unique active TxnRef."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(
            "verified_by_admin_id IS NULL "
            "OR submitted_by_actor <> ('admin:' || verified_by_admin_id)",
            name="ck_payments_maker_checker",
        ),
        Index("ix_payments_invoice_status", "invoice_id", "status"),
        Index("ix_payments_txn_ref", "transaction_ref"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(
        String(32), default="manual_wire", nullable=False
    )  # manual_wire | corporate_po | stripe | razorpay | system_waiver
    method: Mapped[str] = mapped_column(String(32), default="BankTransfer", nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="PendingReconciliation", nullable=False
    )  # PendingReconciliation | Settled | ShortPaid | Rejected | Refunded
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    expected_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    received_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    transaction_ref: Mapped[str | None] = mapped_column(String(160), nullable=True)
    submitted_by_actor: Mapped[str] = mapped_column(String(128), nullable=False)
    verified_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    verified_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    settled_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class PaymentAttachment(Base):
    """Proof of payment receipt / bank slip stored in private S3 / MinIO Vault."""

    __tablename__ = "payment_attachments"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    sha256_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    uploaded_by_actor: Mapped[str] = mapped_column(String(128), nullable=False)
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class CreditNote(Base):
    """Immutable financial credit adjustment issued against an Invoice."""

    __tablename__ = "credit_notes"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    credit_note_number: Mapped[str] = mapped_column(
        String(48), unique=True, nullable=False, index=True
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    issued_by_admin_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=False
    )
    issued_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
