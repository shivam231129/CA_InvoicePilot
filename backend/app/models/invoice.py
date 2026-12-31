import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, FirmMixin, TimestampMixin, UUIDMixin
from app.models.common import fk_index, one_of, tenant_fk, tenant_key

MONEY = Numeric(18, 2)


class Document(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """An uploaded file. The file lives on disk; only its details are stored here."""

    __tablename__ = "documents"

    client_id: Mapped[uuid.UUID]
    uploaded_by: Mapped[uuid.UUID]
    original_filename: Mapped[str] = mapped_column(String(255))  # for display only
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)  # server-generated
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    invoice_type: Mapped[str] = mapped_column(
        String(10), default="purchase", server_default="purchase"
    )
    page_count: Mapped[int] = mapped_column(default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(20), default="uploaded", server_default="uploaded")
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    error_message: Mapped[str | None] = mapped_column(String(500))
    # Goes up when pages are regrouped, so two people cannot undo each other's work.
    grouping_version: Mapped[int] = mapped_column(default=0, server_default="0")

    __table_args__ = (
        tenant_key(),
        tenant_fk("client_id", "clients"),
        tenant_fk("uploaded_by", "users"),
        one_of("status", "uploaded", "processing", "extracted", "failed"),
        one_of("invoice_type", "purchase", "sales"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        Index("ix_documents_firm_id_sha256", "firm_id", "sha256"),
        Index("ix_documents_firm_id_status", "firm_id", "status"),
        fk_index("documents", "client_id"),
        fk_index("documents", "uploaded_by"),
    )


class Invoice(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """extracted_data keeps the original extraction; the columns hold the reviewed values."""

    __tablename__ = "invoices"

    client_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    page_group_id: Mapped[uuid.UUID | None]  # its pages, when the file has more than one page
    extracted_data: Mapped[dict | None] = mapped_column(JSONB)

    invoice_type: Mapped[str] = mapped_column(
        String(10), default="purchase", server_default="purchase"
    )
    document_type: Mapped[str] = mapped_column(
        String(20), default="invoice", server_default="invoice"
    )
    reverse_charge: Mapped[bool] = mapped_column(default=False, server_default="false")
    is_sez: Mapped[bool] = mapped_column(default=False, server_default="false")
    invoice_number: Mapped[str | None] = mapped_column(String(64))
    invoice_date: Mapped[date | None]
    irn: Mapped[str | None] = mapped_column(String(64))
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    supplier_pan: Mapped[str | None] = mapped_column(String(10))
    supplier_gstin: Mapped[str | None] = mapped_column(String(15))
    buyer_name: Mapped[str | None] = mapped_column(String(200))
    buyer_gstin: Mapped[str | None] = mapped_column(String(15))
    place_of_supply: Mapped[str | None] = mapped_column(String(100))
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    taxable_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    sgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    igst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cess_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    # Deducted from the sum of the line values before tax.
    discount_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    tcs_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    round_off_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    total_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    ledger_name: Mapped[str | None] = mapped_column(String(100))
    # Goes up on every change, so two people cannot overwrite each other unknowingly.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(20), default="pending_review", server_default="pending_review"
    )

    __table_args__ = (
        tenant_key(),
        tenant_fk("client_id", "clients"),
        tenant_fk("document_id", "documents"),
        tenant_fk("page_group_id", "page_groups"),
        one_of(
            "status", "pending_review", "corrected", "returned", "approved", "rejected", "exported"
        ),
        one_of("invoice_type", "purchase", "sales"),
        one_of("document_type", "invoice", "bill_of_supply", "retail_receipt", "unregistered_bill",
               "credit_note", "debit_note"),
        Index("ix_invoices_firm_id_status", "firm_id", "status"),
        Index("ix_invoices_duplicate_lookup", "firm_id", "supplier_gstin", "invoice_number"),
        fk_index("invoices", "client_id"),
        fk_index("invoices", "document_id"),
        fk_index("invoices", "page_group_id"),
    )


class InvoiceItem(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "invoice_items"

    invoice_id: Mapped[uuid.UUID]
    line_number: Mapped[int]
    description: Mapped[str | None] = mapped_column(String(500))
    hsn_sac: Mapped[str | None] = mapped_column(String(8))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    unit: Mapped[str | None] = mapped_column(String(20))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4))
    discount_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    taxable_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    sgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    igst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cess_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    total_amount: Mapped[Decimal | None] = mapped_column(MONEY)

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        UniqueConstraint("invoice_id", "line_number"),
        fk_index("invoice_items", "invoice_id"),
    )


class InvoiceTaxLine(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """One row of the printed tax table, per rate or per HSN and rate."""

    __tablename__ = "invoice_tax_lines"

    invoice_id: Mapped[uuid.UUID]
    line_number: Mapped[int]
    hsn_sac: Mapped[str | None] = mapped_column(String(8))
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    taxable_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    sgst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    igst_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    cess_amount: Mapped[Decimal | None] = mapped_column(MONEY)

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        UniqueConstraint("invoice_id", "line_number"),
        fk_index("invoice_tax_lines", "invoice_id"),
    )


class InvoiceCharge(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """Freight, packing and similar. Negative for a discount given after tax."""

    __tablename__ = "invoice_charges"

    invoice_id: Mapped[uuid.UUID]
    line_number: Mapped[int]
    label: Mapped[str | None] = mapped_column(String(100))
    amount: Mapped[Decimal | None] = mapped_column(MONEY)
    is_taxable: Mapped[bool | None]  # empty when the invoice does not make it clear
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        UniqueConstraint("invoice_id", "line_number"),
        fk_index("invoice_charges", "invoice_id"),
    )
