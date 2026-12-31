import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_owned, reviewer
from app.db.session import get_db
from app.db.tenant import firm_select
from app.invoice_processing.schema import json_value
from app.invoice_processing.validation import LABELS
from app.models import (
    Approval, AuditLog, Client, Document, DuplicateMatch, Invoice, PageGroup, User,
    ValidationIssue)
from app.schemas.api import (
    ChargeOut, DecisionIn, DocumentOut, DuplicateIn, DuplicateOut, HistoryOut, InvoiceOut, InvoicePage,
    InvoicePatch, InvoiceRow, InvoiceType, IssueOut, ItemOut, TaxLineOut)
from app.services import bundles
from app.services.audit import record
from app.services.invoices import (
    EDITABLE, LISTS, matches_of, refresh_checks, rows_of)

router = APIRouter(tags=["invoices"])
LIST_VIEWS = {"items": (ItemOut, "Line items"), "tax_lines": (TaxLineOut, "Tax table"),
              "charges": (ChargeOut, "Other charges")}


def _row_extras(db: Session, invoices: list[Invoice]) -> dict:
    """Issue and open-duplicate counts for many invoices in two queries."""
    ids = [i.id for i in invoices]
    extras = {i: {"errors": 0, "warnings": 0, "duplicates": 0} for i in ids}
    if not ids:
        return extras
    for invoice_id, severity, count in db.execute(
            select(ValidationIssue.invoice_id, ValidationIssue.severity, func.count())
            .where(ValidationIssue.invoice_id.in_(ids))
            .group_by(ValidationIssue.invoice_id, ValidationIssue.severity)):
        extras[invoice_id]["errors" if severity == "error" else "warnings"] += count
    for a, b in db.execute(
            select(DuplicateMatch.invoice_id, DuplicateMatch.matched_invoice_id)
            .where(DuplicateMatch.status == "open",
                   or_(DuplicateMatch.invoice_id.in_(ids),
                       DuplicateMatch.matched_invoice_id.in_(ids)))):
        for invoice_id in (a, b):
            if invoice_id in extras:
                extras[invoice_id]["duplicates"] += 1
    return extras


def history(db: Session, firm_id: uuid.UUID, *conditions, limit: int = 100, offset: int = 0):
    rows = db.execute(
        firm_select(AuditLog, firm_id).add_columns(User.full_name, Invoice.id)
        .outerjoin(User, User.id == AuditLog.user_id)
        .outerjoin(Invoice, Invoice.id == AuditLog.entity_id).where(*conditions)
        .order_by(AuditLog.created_at.desc(), AuditLog.id).limit(limit).offset(offset))
    return [HistoryOut(id=a.id, created_at=a.created_at, user_name=name, action=a.action,
                       entity_type=a.entity_type, entity_id=a.entity_id, summary=a.summary,
                       details=a.details, has_invoice=invoice_id is not None) for a, name, invoice_id in rows]


def _detail(db: Session, invoice: Invoice) -> InvoiceOut:
    db.refresh(invoice)
    document = db.get_one(Document, invoice.document_id)
    client = db.get_one(Client, invoice.client_id)
    duplicates = []
    for match in db.scalars(matches_of(invoice).order_by(DuplicateMatch.score.desc())):
        other = db.get_one(Invoice, match.matched_invoice_id if match.invoice_id == invoice.id
                           else match.invoice_id)
        duplicates.append(DuplicateOut(
            id=match.id, score=match.score, reason=match.reason, status=match.status,
            other_id=other.id, other_number=other.invoice_number, other_date=other.invoice_date,
            other_total=other.total_amount, other_status=other.status))
    issues = db.scalars(firm_select(ValidationIssue, invoice.firm_id)
                        .where(ValidationIssue.invoice_id == invoice.id)
                        .order_by(ValidationIssue.severity, ValidationIssue.field_name)).all()
    columns = {c.key: getattr(invoice, c.key) for c in Invoice.__table__.columns}
    document_out = DocumentOut.model_validate(document)
    document_out.client_name = client.name
    document_out.invoice_ids = bundles.invoices_in_page_order(db, document)
    return InvoiceOut(
        **columns, **_row_extras(db, [invoice])[invoice.id], client_name=client.name,
        document=document_out, page_numbers=bundles.page_numbers(db, invoice),
        **{name: [out.model_validate(r) for r in rows_of(db, invoice, name)]
           for name, (out, _) in LIST_VIEWS.items()},
        issues=[IssueOut.model_validate(i) for i in issues],
        duplicate_matches=duplicates,
        history=history(db, invoice.firm_id,
                        AuditLog.entity_id.in_([invoice.id, invoice.document_id])))


def _load(db: Session, user: User, invoice_id: uuid.UUID, version: int) -> Invoice:
    invoice = get_owned(db, Invoice, user.firm_id, invoice_id, lock=True)
    if invoice.version != version:
        raise HTTPException(409, "Someone else changed this invoice. Reload it and try again")
    return invoice


@router.get("/invoices", response_model=InvoicePage)
def list_invoices(status: str | None = None, client_id: uuid.UUID | None = None,
                  invoice_type: InvoiceType | None = None, flag: str | None = None,
                  q: str | None = None, date_from: date | None = None, date_to: date | None = None,
                  limit: int = 50, offset: int = 0,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    """status may be a status name or "open" (everything still waiting for a decision)."""
    query = firm_select(Invoice, user.firm_id)
    if status:
        query = query.where(Invoice.status.in_(EDITABLE if status == "open" else [status]))
    if client_id:
        query = query.where(Invoice.client_id == client_id)
    if invoice_type:
        query = query.where(Invoice.invoice_type == invoice_type)
    if date_from:
        query = query.where(Invoice.invoice_date >= date_from)
    if date_to:
        query = query.where(Invoice.invoice_date <= date_to)
    if q and q.strip():
        text = q.strip()
        query = query.where(or_(*(c.icontains(text, autoescape=True) for c in (
            Invoice.invoice_number, Invoice.supplier_name, Invoice.buyer_name,
            Invoice.supplier_gstin, Invoice.buyer_gstin))))
    issue = select(ValidationIssue.id).where(ValidationIssue.invoice_id == Invoice.id)
    if flag == "errors":
        query = query.where(issue.where(ValidationIssue.severity == "error").exists())
    elif flag == "duplicates":
        query = query.where(select(DuplicateMatch.id).where(
            DuplicateMatch.status == "open",
            or_(DuplicateMatch.invoice_id == Invoice.id,
                DuplicateMatch.matched_invoice_id == Invoice.id)).exists())
    elif flag == "clean":
        query = query.where(~issue.exists())
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    invoices = db.scalars(query.order_by(Invoice.created_at.desc(), Invoice.id)
                          .limit(min(max(limit, 1), 200)).offset(max(offset, 0))).all()
    names = dict(db.execute(select(Client.id, Client.name)
                            .where(Client.firm_id == user.firm_id)).all())
    extras = _row_extras(db, invoices)
    return InvoicePage(total=total, invoices=[
        InvoiceRow.model_validate(i).model_copy(
            update={"client_name": names[i.client_id], **extras[i.id]}) for i in invoices])


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: uuid.UUID, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    return _detail(db, get_owned(db, Invoice, user.firm_id, invoice_id))


@router.patch("/invoices/{invoice_id}", response_model=InvoiceOut)
def correct_invoice(invoice_id: uuid.UUID, body: InvoicePatch,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    invoice = _load(db, user, invoice_id, body.version)
    if invoice.status not in EDITABLE:
        raise HTTPException(409, f"This invoice is {invoice.status}. Reopen it before editing")
    changes = body.model_dump(exclude_unset=True, exclude={"version", *LIST_VIEWS})
    for field in ("invoice_type", "currency", "document_type", "reverse_charge", "is_sez"):
        if changes.get(field, 0) is None:
            del changes[field]
    original = (invoice.extracted_data or {}).get("fields", {})
    corrections = []
    for field, value in changes.items():
        old = getattr(invoice, field)
        if old == value:
            continue
        corrections.append({"field": field, "label": LABELS[field], "from": json_value(old),
                            "to": json_value(value), "extracted": original.get(field)})
        setattr(invoice, field, value)

    for name, (out, label) in LIST_VIEWS.items():
        sent = getattr(body, name)
        if sent is None:
            continue
        old = [out.model_validate(r).model_dump() for r in rows_of(db, invoice, name)]
        new = [r.model_dump() for r in sent]
        if old != new:
            before, after = ([{k: json_value(v) for k, v in r.items()} for r in rows]
                             for rows in (old, new))
            corrections.append({"field": name, "label": label, "from": before, "to": after})
            model = LISTS[name]
            db.execute(delete(model).where(model.firm_id == user.firm_id,
                                           model.invoice_id == invoice.id))
            db.add_all(model(firm_id=user.firm_id, invoice_id=invoice.id, line_number=n, **r)
                       for n, r in enumerate(new, 1))
    if corrections:
        invoice.status = "corrected"
        invoice.version += 1
        record(db, user.firm_id, user.id, "corrected", invoice,
               "Corrected " + ", ".join(c["label"] for c in corrections),
               {"corrections": corrections})
        refresh_checks(db, invoice)
        db.commit()
    return _detail(db, invoice)


@router.post("/invoices/{invoice_id}/decision", response_model=InvoiceOut)
def decide(invoice_id: uuid.UUID, body: DecisionIn, user: User = Depends(reviewer),
           db: Session = Depends(get_db)):
    invoice = _load(db, user, invoice_id, body.version)
    if body.decision == "reopened":
        if invoice.status not in ("approved", "rejected", "exported"):
            raise HTTPException(409, "This invoice is already open")
    elif invoice.status not in EDITABLE:
        raise HTTPException(409, f"This invoice is already {invoice.status}")
    if body.decision != "approved" and not body.comment:
        raise HTTPException(400, "Add a comment that explains the decision")

    details = {}
    if body.decision == "approved":
        group = invoice.page_group_id and get_owned(db, PageGroup, user.firm_id, invoice.page_group_id)
        if group and group.certainty == "check":
            raise HTTPException(409, "It is not certain which pages belong to this bill. Check its pages first")
        refresh_checks(db, invoice)
        for match in db.scalars(matches_of(invoice)):
            if match.status == "open":
                raise HTTPException(409, "Confirm or dismiss the possible duplicates first")
            other = db.get_one(Invoice, match.matched_invoice_id if match.invoice_id == invoice.id
                               else match.invoice_id)
            if match.status == "confirmed" and other.status != "rejected":
                raise HTTPException(409, "This is a confirmed duplicate. Reject one of the two")
        errors = db.scalars(firm_select(ValidationIssue, user.firm_id).where(
            ValidationIssue.invoice_id == invoice.id, ValidationIssue.severity == "error")).all()
        if errors and not body.comment:
            raise HTTPException(409, "This invoice still has errors. Correct them, or add a "
                                     "comment that explains why you are approving it")
        if errors:
            details["accepted_errors"] = [e.message for e in errors]

    invoice.status = "pending_review" if body.decision == "reopened" else body.decision
    invoice.version += 1
    db.add(Approval(firm_id=user.firm_id, invoice_id=invoice.id, user_id=user.id,
                    decision=body.decision, comment=body.comment))
    record(db, user.firm_id, user.id, body.decision, invoice,
           f"{body.decision.capitalize()} invoice {invoice.invoice_number or '(no number)'}"
           + (f": {body.comment}" if body.comment else ""), details)
    refresh_checks(db, invoice)
    db.commit()
    return _detail(db, invoice)


@router.post("/duplicates/{match_id}", status_code=204)
def decide_duplicate(match_id: uuid.UUID, body: DuplicateIn, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    match = get_owned(db, DuplicateMatch, user.firm_id, match_id, lock=True)
    match.status = body.status
    verb = {"confirmed": "Confirmed", "dismissed": "Dismissed", "open": "Reset"}[body.status]
    pair = [db.get_one(Invoice, i) for i in (match.invoice_id, match.matched_invoice_id)]
    for invoice, other in (pair, pair[::-1]):
        record(db, user.firm_id, user.id, f"duplicate_{body.status}", invoice,
               f"{verb} possible duplicate of invoice {other.invoice_number or '(no number)'}")
    db.commit()
