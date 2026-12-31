import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Index, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, FirmMixin, TimestampMixin, UUIDMixin
from app.models.common import fk_index, one_of, tenant_fk, tenant_key
from app.models.invoice import MONEY


class TaxReview(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """What a person decided about the tax on one purchase. Suggestions are never stored here."""

    __tablename__ = "tax_reviews"

    invoice_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    decided_by: Mapped[uuid.UUID]
    itc: Mapped[str] = mapped_column(String(10))
    # Part of the credit that is claimed when itc is "claim"; the rest is reversed for good.
    claim_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=100, server_default="100")
    rcm_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))  # empty: no reverse charge
    rcm_value: Mapped[Decimal | None] = mapped_column(MONEY)
    rcm_interstate: Mapped[bool] = mapped_column(default=False, server_default="false")
    tds_nature: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    tds_rate: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    tds_value: Mapped[Decimal | None] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(String(1000))
    # The invoice figures the decision was based on. A later correction makes it out of date.
    basis: Mapped[dict] = mapped_column(JSONB)

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        tenant_fk("decided_by", "users"),
        one_of("itc", "claim", "blocked", "hold", "none", "reverse"),
        CheckConstraint("claim_percent BETWEEN 0 AND 100", name="claim_percent_range"),
        fk_index("tax_reviews", "decided_by"),
    )


class Gstr2bImport(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """The GSTR-2B file of one client for one month. Uploading again replaces it."""

    __tablename__ = "gstr2b_imports"

    client_id: Mapped[uuid.UUID]
    uploaded_by: Mapped[uuid.UUID]
    period: Mapped[date]  # the first day of the month
    filename: Mapped[str] = mapped_column(String(255))
    # Rows in parts of the statement that are not read, such as amendments and imports.
    not_read: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")

    __table_args__ = (
        tenant_key(),
        tenant_fk("client_id", "clients"),
        tenant_fk("uploaded_by", "users"),
        UniqueConstraint("client_id", "period"),
        CheckConstraint("extract(day from period) = 1", name="period_first_day"),
        fk_index("gstr2b_imports", "client_id"),
        fk_index("gstr2b_imports", "uploaded_by"),
    )


class Gstr2bEntry(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "gstr2b_entries"

    import_id: Mapped[uuid.UUID]
    supplier_gstin: Mapped[str] = mapped_column(String(15))
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(12))
    number: Mapped[str] = mapped_column(String(64))
    document_date: Mapped[date | None]
    total_amount: Mapped[Decimal] = mapped_column(MONEY)
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY)
    igst_amount: Mapped[Decimal] = mapped_column(MONEY)
    cgst_amount: Mapped[Decimal] = mapped_column(MONEY)
    sgst_amount: Mapped[Decimal] = mapped_column(MONEY)
    cess_amount: Mapped[Decimal] = mapped_column(MONEY)
    itc_available: Mapped[bool]
    reason: Mapped[str | None] = mapped_column(String(300))
    reverse_charge: Mapped[bool]
    # Set only when a person says this row is that invoice; other matches are worked out live.
    linked_invoice_id: Mapped[uuid.UUID | None]

    __table_args__ = (
        tenant_fk("import_id", "gstr2b_imports", ondelete="CASCADE"),
        tenant_fk("linked_invoice_id", "invoices"),
        one_of("kind", "invoice", "credit_note", "debit_note"),
        fk_index("gstr2b_entries", "import_id"),
        Index("uq_gstr2b_entries_linked_invoice_id", "linked_invoice_id", unique=True),
    )
