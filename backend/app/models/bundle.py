import uuid

from sqlalchemy import CheckConstraint, Float, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, FirmMixin, TimestampMixin, UUIDMixin
from app.models.common import fk_index, one_of, tenant_fk, tenant_key


class PageGroup(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """The pages of one bill inside a PDF of several pages. Each group is read on its own."""

    __tablename__ = "page_groups"

    document_id: Mapped[uuid.UUID]
    position: Mapped[int]  # the order of the bills in the file, from 1
    status: Mapped[str] = mapped_column(String(20), default="waiting", server_default="waiting")
    # sure: several signs agree. check: a person must look. confirmed: a person did.
    certainty: Mapped[str] = mapped_column(String(10), default="sure", server_default="sure")
    reason: Mapped[str | None] = mapped_column(String(500))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    error_message: Mapped[str | None] = mapped_column(String(500))

    __table_args__ = (
        tenant_key(),
        tenant_fk("document_id", "documents", ondelete="CASCADE"),
        one_of("status", "waiting", "processing", "extracted", "failed"),
        one_of("certainty", "sure", "check", "confirmed"),
        fk_index("page_groups", "document_id"),
        Index("ix_page_groups_status", "status"),
    )


class DocumentPage(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """One page of a PDF of several pages: its OCR result, and the one bill it belongs to."""

    __tablename__ = "document_pages"

    document_id: Mapped[uuid.UUID]
    page_number: Mapped[int]  # as in the original file, from 1
    ocr_status: Mapped[str] = mapped_column(String(20))
    ocr_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    ocr_lines: Mapped[list] = mapped_column(JSONB)  # [text, confidence] of each line
    ocr_confidence: Mapped[float] = mapped_column(Float)
    is_exact: Mapped[bool]  # ocr_text is the PDF's own text, confirmed by the OCR
    rotation: Mapped[int]
    assignment: Mapped[str] = mapped_column(String(10), default="review", server_default="review")
    group_id: Mapped[uuid.UUID | None]
    certainty: Mapped[str] = mapped_column(String(10), default="check", server_default="check")
    reason: Mapped[str | None] = mapped_column(String(300))

    __table_args__ = (
        # One row for each page and one group in each row: a page can never be in two bills.
        UniqueConstraint("document_id", "page_number"),
        tenant_fk("document_id", "documents", ondelete="CASCADE"),
        tenant_fk("group_id", "page_groups", ondelete="NO ACTION"),
        one_of("ocr_status", "read", "little_text", "unclear", "blank", "failed"),
        one_of("assignment", "bill", "review", "not_a_bill"),
        one_of("certainty", "sure", "check", "confirmed"),
        CheckConstraint("(assignment = 'bill') = (group_id IS NOT NULL)", name="group_matches_assignment"),
        CheckConstraint("page_number > 0", name="page_number_positive"),
        fk_index("document_pages", "group_id"),
    )
