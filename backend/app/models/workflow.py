import uuid
from decimal import Decimal

from sqlalchemy import CheckConstraint, Index, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, FirmMixin, TimestampMixin, UUIDMixin
from app.models.common import fk_index, one_of, tenant_fk


class ValidationIssue(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "validation_issues"

    invoice_id: Mapped[uuid.UUID]
    field_name: Mapped[str | None] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(500))
    severity: Mapped[str] = mapped_column(String(10))
    is_resolved: Mapped[bool] = mapped_column(default=False, server_default="false")

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        one_of("severity", "info", "warning", "error"),
        fk_index("validation_issues", "invoice_id"),
    )


class DuplicateMatch(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "duplicate_matches"

    invoice_id: Mapped[uuid.UUID]
    matched_invoice_id: Mapped[uuid.UUID]
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")

    __table_args__ = (
        tenant_fk("invoice_id", "invoices", ondelete="CASCADE"),
        tenant_fk("matched_invoice_id", "invoices", ondelete="CASCADE"),
        UniqueConstraint("invoice_id", "matched_invoice_id"),
        CheckConstraint("invoice_id <> matched_invoice_id", name="not_self"),
        CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        one_of("status", "open", "confirmed", "dismissed"),
        fk_index("duplicate_matches", "invoice_id"),
        fk_index("duplicate_matches", "matched_invoice_id"),
    )


class Approval(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """History of review decisions. Add new rows; do not edit old ones."""

    __tablename__ = "approvals"

    invoice_id: Mapped[uuid.UUID]
    user_id: Mapped[uuid.UUID]
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[str | None] = mapped_column(String(1000))

    __table_args__ = (
        tenant_fk("invoice_id", "invoices"),
        tenant_fk("user_id", "users"),
        one_of("decision", "approved", "returned", "rejected", "reopened"),
        fk_index("approvals", "invoice_id"),
        fk_index("approvals", "user_id"),
    )


class ExportLog(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "export_logs"

    user_id: Mapped[uuid.UUID]
    export_format: Mapped[str] = mapped_column(String(20))
    invoice_ids: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20))

    __table_args__ = (
        tenant_fk("user_id", "users"),
        one_of("export_format", "xlsx", "csv", "tally_xml"),
        one_of("status", "success", "failed"),
        fk_index("export_logs", "user_id"),
    )


class AuditLog(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """Who did what, and when. Add new rows; never edit or delete old ones."""

    __tablename__ = "audit_logs"

    user_id: Mapped[uuid.UUID | None]  # empty when the system did it
    action: Mapped[str] = mapped_column(String(50))
    entity_type: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[uuid.UUID]
    summary: Mapped[str] = mapped_column(String(500))
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")

    __table_args__ = (
        tenant_fk("user_id", "users"),
        Index("ix_audit_logs_firm_id_created_at", "firm_id", "created_at"),
        Index("ix_audit_logs_firm_id_entity_id", "firm_id", "entity_id"),
    )
