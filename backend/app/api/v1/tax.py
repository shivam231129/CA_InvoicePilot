"""The CA's work on the bills: input credit, reverse charge, TDS, GSTR-2B and working papers."""

import re
import uuid
from datetime import date
from pathlib import PureWindowsPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_owned, reviewer
from app.core.config import get_settings
from app.db.session import get_db
from app.db.tenant import firm_select
from app.invoice_processing.schema import json_value, to_text
from app.models import Client, Gstr2bEntry, Gstr2bImport, Invoice, TaxReview, User
from app.schemas.api import TaxAcceptIn, TaxLinkIn, TaxMonthIn, TaxReviewIn
from app.services import gstr2b, tax_month, tax_papers
from app.services.audit import record
from app.services.invoices import lock_client
from app.services.tax_rules import Suggestion
from app.utils.gst import normalise_number

router = APIRouter(prefix="/tax", tags=["tax"])
FIELDS = ("itc", "claim_percent", "rcm_rate", "rcm_value", "rcm_interstate", "tds_nature", "tds_rate",
          "tds_value", "note")


def _month(text: str) -> date:
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", text):
        raise HTTPException(422, "Choose a month")
    return date.fromisoformat(f"{text}-01")


def _purchase(db: Session, user: User, invoice_id: uuid.UUID, lock: bool = False) -> Invoice:
    invoice = get_owned(db, Invoice, user.firm_id, invoice_id, lock=lock)
    if invoice.invoice_type != "purchase":
        raise HTTPException(400, "Tax decisions are only for purchases")
    if invoice.status == "rejected":
        raise HTTPException(409, "This invoice is rejected")
    return invoice


def _books(db: Session, user: User, invoice: Invoice) -> tax_month.Books:
    client = get_owned(db, Client, user.firm_id, invoice.client_id)
    return tax_month.load(db, client, invoice.invoice_date or date.today(), date.today())


def _save(db: Session, user: User, invoice: Invoice, values: dict, summary: str) -> None:
    review = db.scalar(firm_select(TaxReview, user.firm_id).where(TaxReview.invoice_id == invoice.id))
    before = {f: json_value(getattr(review, f)) for f in FIELDS} if review else {}
    if review is None:
        review = TaxReview(firm_id=user.firm_id, invoice_id=invoice.id)
        db.add(review)
    for field, value in values.items():
        setattr(review, field, value)
    review.decided_by, review.basis = user.id, tax_month.basis_of(invoice)
    after = {f: json_value(values[f]) for f in FIELDS}
    if values["note"]:
        summary += f": {values['note']}"
    record(db, user.firm_id, user.id, "tax_confirmed", invoice, summary, {"tax_from": before, "tax_to": after})


@router.get("/invoices/{invoice_id}")
def invoice_tax(invoice_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    invoice = _purchase(db, user, invoice_id)
    return tax_month.invoice_tax(_books(db, user, invoice), invoice)


@router.put("/invoices/{invoice_id}")
def confirm_tax(invoice_id: uuid.UUID, body: TaxReviewIn, user: User = Depends(reviewer),
                db: Session = Depends(get_db)) -> dict:
    invoice = _purchase(db, user, invoice_id, lock=True)
    if invoice.version != body.version:
        raise HTTPException(409, "Someone else changed this invoice. Reload it and try again")
    if body.itc == "claim" and invoice.document_type == "credit_note":
        raise HTTPException(400, "A credit note reduces the credit, so it cannot be claimed. Choose Reverse / Reduce ITC")
    if body.itc == "reverse" and invoice.document_type != "credit_note":
        raise HTTPException(400, "Reverse / Reduce ITC is only for credit notes")
    s = _books(db, user, invoice).suggestions[invoice.id]
    changed = [label for label, differs in (
        ("input credit", body.itc != s.itc or (body.itc == "claim" and body.claim_percent != 100)),
        ("reverse charge", body.rcm != s.rcm), ("kind of payment for TDS", body.tds_nature != s.tds_nature),
        ("amount for TDS", (body.tds_value or 0) != (s.tds_value or 0))) if differs]
    if changed and not body.note:
        raise HTTPException(400, f"Your decision on {', '.join(changed)} differs from the suggestion. Add a note that says why")
    values = body.model_dump(exclude={"version", "rcm"})
    if not body.rcm:
        values |= {"rcm_rate": None, "rcm_value": None, "rcm_interstate": False}
    if not body.tds_value:
        values |= {"tds_rate": None, "tds_value": None}
    if body.itc != "claim":
        values["claim_percent"] = 100
    _save(db, user, invoice, values, "Confirmed the tax" + (f", changed {', '.join(changed)}" if changed else ""))
    db.commit()
    return tax_month.invoice_tax(_books(db, user, invoice), invoice)


def _accepted(s: Suggestion) -> dict:
    return {"itc": s.itc, "claim_percent": 100, "rcm_rate": None, "rcm_value": None, "rcm_interstate": False,
            "tds_nature": s.tds_nature, "tds_rate": None, "tds_value": None, "note": None}


@router.post("/accept")
def accept_clear(body: TaxAcceptIn, user: User = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    """Confirm the bills the reviewer selected, if nothing about them needs judgement."""
    client = get_owned(db, Client, user.firm_id, body.client_id)
    invoices = db.scalars(firm_select(Invoice, user.firm_id).where(
        Invoice.id.in_(body.invoice_ids), Invoice.client_id == client.id, Invoice.invoice_type == "purchase",
        Invoice.status != "rejected").order_by(Invoice.id).with_for_update()).all()
    books = tax_month.load(db, client, _month(body.period), date.today())
    count = 0
    for invoice in invoices:
        s = books.suggestions.get(invoice.id)
        if s and s.sure and not s.tds_value and invoice.id not in books.reviews:
            _save(db, user, invoice, _accepted(s), "Confirmed the tax as suggested")
            count += 1
    db.commit()
    return {"confirmed": count}


@router.get("/month")
def month(client_id: uuid.UUID, period: str, user: User = Depends(current_user),
          db: Session = Depends(get_db)) -> dict:
    return tax_month.month(db, get_owned(db, Client, user.firm_id, client_id), _month(period), date.today())


@router.post("/month/export")
def working_papers(body: TaxMonthIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    client, period = get_owned(db, Client, user.firm_id, body.client_id), _month(body.period)
    content = tax_papers.build(tax_month.month(db, client, period, date.today()), user.full_name, date.today())
    record(db, user.firm_id, user.id, "working_papers", client,
           f"Downloaded the {period:%B %Y} working papers of {client.name}")
    db.commit()
    who = re.sub(r"[^A-Za-z0-9]+", "-", client.name).strip("-") or "client"
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={
        "Content-Disposition": f'attachment; filename="tax-working-{who}-{body.period}.xlsx"',
        "Cache-Control": "no-store"})


@router.post("/gstr2b", status_code=201)
def upload_gstr2b(client_id: uuid.UUID = Form(), period: str = Form(), file: UploadFile = File(),
                  user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    client, day = get_owned(db, Client, user.firm_id, client_id), _month(period)
    if not client.gstin:
        raise HTTPException(400, "Add this client's GSTIN first")
    limit = get_settings().max_file_mb
    data = file.file.read(limit * 1024 * 1024 + 1)
    if len(data) > limit * 1024 * 1024:
        raise HTTPException(400, f"The file is larger than {limit} MB")
    name = to_text(PureWindowsPath(file.filename or "").name, 255) or "gstr2b"
    try:
        entries, not_read = gstr2b.read(data, name, day, client.gstin)
    except gstr2b.BadStatement as exc:
        raise HTTPException(400, str(exc)) from exc
    lock_client(db, client.id)
    old = db.scalar(firm_select(Gstr2bImport, user.firm_id).where(
        Gstr2bImport.client_id == client.id, Gstr2bImport.period == day))

    def key(e: dict) -> tuple:
        return e["supplier_gstin"], e["kind"], normalise_number(e["number"])

    links = {}
    if old:  # keep the links a person made when the same month is uploaded again
        for e in db.scalars(firm_select(Gstr2bEntry, user.firm_id).where(
                Gstr2bEntry.import_id == old.id, Gstr2bEntry.linked_invoice_id.is_not(None))):
            links[e.supplier_gstin, e.kind, normalise_number(e.number)] = e.linked_invoice_id
        db.execute(delete(Gstr2bImport).where(Gstr2bImport.id == old.id, Gstr2bImport.firm_id == user.firm_id))
    statement = Gstr2bImport(firm_id=user.firm_id, client_id=client.id, uploaded_by=user.id, period=day,
                             filename=name, not_read=not_read)
    db.add(statement)
    db.flush()
    db.add_all(Gstr2bEntry(firm_id=user.firm_id, import_id=statement.id,
                           linked_invoice_id=links.pop(key(e), None), **e) for e in entries)
    record(db, user.firm_id, user.id, "gstr2b_uploaded", client,
           f"{'Replaced' if old else 'Uploaded'} the {day:%B %Y} GSTR-2B of {client.name} ({len(entries)} rows)")
    db.commit()
    return {"rows": len(entries)}


@router.post("/gstr2b/link", status_code=204)
def link(body: TaxLinkIn, user: User = Depends(reviewer), db: Session = Depends(get_db)) -> None:
    """Say that a GSTR-2B row is a certain bill, or undo that."""
    entry = get_owned(db, Gstr2bEntry, user.firm_id, body.entry_id, lock=True)
    statement = get_owned(db, Gstr2bImport, user.firm_id, entry.import_id)
    if body.invoice_id is None:
        invoice = entry.linked_invoice_id and get_owned(db, Invoice, user.firm_id, entry.linked_invoice_id)
        text = "Unlinked from"
    else:
        invoice, text = _purchase(db, user, body.invoice_id, lock=True), "Linked to"
        if invoice.client_id != statement.client_id:
            raise HTTPException(404, "Invoice not found")
        if invoice.supplier_gstin != entry.supplier_gstin or gstr2b.kind_of(invoice) != entry.kind:
            raise HTTPException(400, "The supplier GSTIN or the kind of document is different")
        if db.scalar(select(Gstr2bEntry.id).where(Gstr2bEntry.linked_invoice_id == invoice.id,
                                                  Gstr2bEntry.id != entry.id)):
            raise HTTPException(409, "This bill is already linked to another GSTR-2B row")
    entry.linked_invoice_id = body.invoice_id
    if invoice:
        record(db, user.firm_id, user.id, "gstr2b_linked", invoice, f"{text} {entry.number} in the {statement.period:%B %Y} GSTR-2B")
    db.commit()
