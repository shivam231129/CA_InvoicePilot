"""Invoice workflow shared by the worker and the API."""

import uuid

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.db.tenant import firm_select
from app.invoice_processing.duplicates import compare
from app.invoice_processing.validation import validate
from app.models import (
    Client, Document, DuplicateMatch, Invoice, InvoiceCharge, InvoiceItem, InvoiceTaxLine,
    PageGroup, ValidationIssue)

EDITABLE = ("pending_review", "corrected", "returned")


def lock_client(db: Session, client_id: uuid.UUID) -> None:
    """One duplicate check per client at a time, so two workers cannot miss each other."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(str(client_id), 0))))


# The editable lists of an invoice, by their name in the API.
LISTS = {"items": InvoiceItem, "tax_lines": InvoiceTaxLine, "charges": InvoiceCharge}


def rows_of(db: Session, invoice: Invoice, name: str) -> list:
    model = LISTS[name]
    return list(db.scalars(firm_select(model, invoice.firm_id)
                           .where(model.invoice_id == invoice.id).order_by(model.line_number)))


def matches_of(invoice: Invoice):
    return firm_select(DuplicateMatch, invoice.firm_id).where(
        or_(DuplicateMatch.invoice_id == invoice.id,
            DuplicateMatch.matched_invoice_id == invoice.id))


def refresh_checks(db: Session, invoice: Invoice) -> None:
    """Recalculate validation flags and open duplicate matches after any change."""
    db.flush()
    client = db.get_one(Client, invoice.client_id)
    db.execute(delete(ValidationIssue).where(ValidationIssue.firm_id == invoice.firm_id,
                                             ValidationIssue.invoice_id == invoice.id))
    db.add_all(ValidationIssue(firm_id=invoice.firm_id, invoice_id=invoice.id, field_name=i.field,
                               code=i.code, message=i.message, severity=i.severity)
               for i in validate(invoice, client,
                                 **{name: rows_of(db, invoice, name) for name in LISTS}))
    group = db.get(PageGroup, invoice.page_group_id) if invoice.page_group_id else None
    if group and group.certainty == "check":
        db.add(ValidationIssue(firm_id=invoice.firm_id, invoice_id=invoice.id, field_name=None, code="pages_uncertain",
                               message=f"Check which pages belong to this bill. {group.reason or ''}".strip()[:500],
                               severity="warning"))
    _refresh_duplicates(db, invoice)
    db.flush()


def _refresh_duplicates(db: Session, invoice: Invoice) -> None:
    lock_client(db, invoice.client_id)
    decided = set()
    for match in db.scalars(matches_of(invoice)).all():
        if match.status == "open":
            db.delete(match)
        else:
            decided |= {match.invoice_id, match.matched_invoice_id}
    db.flush()
    if invoice.status == "rejected":
        return
    own_hash = db.scalar(select(Document.sha256).where(Document.id == invoice.document_id))
    others = db.execute(
        firm_select(Invoice, invoice.firm_id).add_columns(Document.sha256)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.client_id == invoice.client_id, Invoice.id != invoice.id,
               Invoice.invoice_type == invoice.invoice_type, Invoice.status != "rejected"))
    for other, other_hash in others:
        if other.id in decided:
            continue
        same_file = own_hash == other_hash and other.document_id != invoice.document_id
        if match := compare(invoice, other, same_file):
            db.add(DuplicateMatch(firm_id=invoice.firm_id, invoice_id=invoice.id,
                                  matched_invoice_id=other.id, score=match.score,
                                  reason=match.reason))
