import hashlib
import uuid
from pathlib import PureWindowsPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_owned, reviewer
from app.core.config import get_settings
from app.db.session import get_db
from app.db.tenant import firm_select
from app.invoice_processing.schema import to_text
from app.models import Client, Document, DocumentPage, Invoice, PageGroup, User
from app.schemas.api import (
    DocumentOut, DocumentPagesOut, InvoiceType, PageGroupOut, PageInvoice, PageOut, RegroupIn)
from app.services import bundles, storage, worker
from app.services.audit import record
from app.services.deletion import delete_documents, lock_documents, remove_files
from app.services.invoices import refresh_checks

router = APIRouter(prefix="/documents", tags=["documents"])
PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


class UploadResult(BaseModel):
    filename: str
    document: DocumentOut | None = None
    error: str | None = None
    note: str | None = None


class DocumentPageList(BaseModel):
    total: int
    documents: list[DocumentOut]


@router.post("", response_model=list[UploadResult], status_code=201)
def upload(client_id: uuid.UUID = Form(), invoice_type: InvoiceType = Form("purchase"),
           files: list[UploadFile] = File(), user: User = Depends(current_user),
           db: Session = Depends(get_db)):
    """Each file succeeds or fails on its own, so one bad file does not stop a batch."""
    settings = get_settings()
    client = get_owned(db, Client, user.firm_id, client_id)
    if not client.is_active:
        raise HTTPException(400, "This client is inactive")
    if len(files) > settings.max_files_per_upload:
        raise HTTPException(400, f"Upload at most {settings.max_files_per_upload} files at a time")

    results = []
    for file in files:
        name = to_text(PureWindowsPath(file.filename or "").name, 255) or "document"
        # The start of the file says what it is; its name and declared type are never trusted.
        most = settings.max_pdf_mb if b"%PDF-" in file.file.read(1024) else settings.max_file_mb
        file.file.seek(0)
        data = file.file.read(most * 1024 * 1024 + 1)
        if len(data) > most * 1024 * 1024:
            results.append(UploadResult(filename=name, error=f"The file is larger than {most} MB"))
            continue
        try:
            mime, pages = storage.inspect_file(data)
        except storage.BadFile as exc:
            results.append(UploadResult(filename=name, error=str(exc)))
            continue
        digest = hashlib.sha256(data).hexdigest()
        repeated = db.scalar(select(func.count()).select_from(Document).where(
            Document.firm_id == user.firm_id, Document.client_id == client.id,
            Document.sha256 == digest))
        key = storage.save(user.firm_id, mime, data)
        try:
            document = Document(
                firm_id=user.firm_id, client_id=client.id, uploaded_by=user.id,
                original_filename=name, storage_key=key, mime_type=mime, size_bytes=len(data),
                sha256=digest, page_count=pages, invoice_type=invoice_type)
            db.add(document)
            record(db, user.firm_id, user.id, "uploaded", document, f"Uploaded {name}")
            db.commit()
        except Exception:
            storage.path_for(key).unlink(missing_ok=True)  # do not leave a file with no record
            raise
        row = DocumentOut.model_validate(document)
        row.client_name = client.name
        results.append(UploadResult(
            filename=name, document=row,
            note="This file was uploaded before, so it will be flagged as a possible duplicate"
            if repeated else None))
    worker.wake()
    return results


@router.get("", response_model=DocumentPageList)
def list_documents(client_id: uuid.UUID | None = None, status: str | None = None,
                   limit: int = 50, offset: int = 0,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    query = firm_select(Document, user.firm_id)
    if client_id:
        query = query.where(Document.client_id == client_id)
    if status:
        query = query.where(Document.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    documents = db.scalars(query.order_by(Document.created_at.desc(), Document.id)
                           .limit(min(max(limit, 1), 200)).offset(max(offset, 0))).all()
    names = dict(db.execute(select(Client.id, Client.name)
                            .where(Client.firm_id == user.firm_id)).all())
    invoices: dict = {}
    for document_id, invoice_id in db.execute(
            select(Invoice.document_id, Invoice.id)
            .where(Invoice.firm_id == user.firm_id,
                   Invoice.document_id.in_([d.id for d in documents]))
            .order_by(Invoice.created_at)):
        invoices.setdefault(document_id, []).append(invoice_id)
    progress = bundles.progress(db, user.firm_id, documents)
    rows = []
    for document in documents:
        row = DocumentOut.model_validate(document)
        row.client_name, row.invoice_ids = names[document.client_id], invoices.get(document.id, [])
        if document.id in progress:
            row.pages_read, row.to_check = progress[document.id]
        elif bundles.is_bundle(document) and document.status in bundles.BUSY:
            row.pages_read = 0
        rows.append(row)
    return DocumentPageList(total=total, documents=rows)


@router.post("/{document_id}/retry", response_model=DocumentOut)
def retry(document_id: uuid.UUID, user: User = Depends(current_user),
          db: Session = Depends(get_db)):
    document = get_owned(db, Document, user.firm_id, document_id, lock=True)
    if document.status != "failed":
        raise HTTPException(409, "Only failed documents can be processed again")
    for group in bundles.groups_of(db, document):  # its bills are read again, not its pages
        if group.status == "failed":
            group.status, group.attempts, group.error_message = "waiting", 0, None
    document.status, document.attempts, document.error_message = "uploaded", 0, None
    record(db, user.firm_id, user.id, "retried", document, f"Retried {document.original_filename}")
    db.commit()
    worker.wake()
    return document


@router.post("/{document_id}/reread", response_model=DocumentOut)
def read_again(document_id: uuid.UUID, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    """Replace invoices that nobody has worked on yet, for example after AI reading is turned on."""
    document = get_owned(db, Document, user.firm_id, document_id, lock=True)
    if document.status != "extracted":
        raise HTTPException(409, "This document is not ready to be read again")
    invoices = db.scalars(firm_select(Invoice, user.firm_id)
                          .where(Invoice.document_id == document.id).with_for_update()).all()
    if bundles.worked_on(db, invoices):
        raise HTTPException(409, "Someone has already worked on this invoice, so reading it again "
                                 "would lose that work")
    for invoice in invoices:
        db.delete(invoice)  # its flags, lines and duplicate matches go with it
    db.flush()
    for model in (DocumentPage, PageGroup):  # a longer file is split again from the start
        db.execute(delete(model).where(model.firm_id == user.firm_id, model.document_id == document.id))
    document.status, document.attempts, document.error_message = "uploaded", 0, None
    record(db, user.firm_id, user.id, "reread", document,
           f"Asked to read {document.original_filename} again")
    db.commit()
    worker.wake()
    return document


@router.post("/{document_id}/manual", response_model=DocumentOut)
def enter_manually(document_id: uuid.UUID, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    """Create a blank invoice for a document that could not be read."""
    document = get_owned(db, Document, user.firm_id, document_id, lock=True)
    if document.status != "failed":
        raise HTTPException(409, "Only failed documents can be entered by hand")
    if bundles.groups_of(db, document):
        raise HTTPException(409, "This file has several bills. Open its pages and type in one bill at a time")
    invoice = _blank_invoice(db, user, document)
    document.status, document.error_message = "extracted", None
    db.commit()
    row = DocumentOut.model_validate(document)
    row.invoice_ids = [invoice.id]
    return row


def _blank_invoice(db: Session, user: User, document: Document, group: PageGroup | None = None) -> Invoice:
    invoice = Invoice(firm_id=user.firm_id, client_id=document.client_id, document_id=document.id,
                      page_group_id=group and group.id, invoice_type=document.invoice_type,
                      extracted_data={"engine": "manual", "fields": {}, "items": [],
                                      "uncertain_fields": []})
    db.add(invoice)
    record(db, user.firm_id, user.id, "manual_entry", invoice,
           f"Started manual entry for {document.original_filename}")
    refresh_checks(db, invoice)
    return invoice


# --- the pages of a file with several bills ---
def _pages(db: Session, document: Document) -> DocumentPagesOut:
    pages, groups = bundles.pages_of(db, document), bundles.groups_of(db, document)
    invoices = db.scalars(firm_select(Invoice, document.firm_id).where(Invoice.document_id == document.id)
                          .order_by(Invoice.created_at)).all()
    worked_on = bundles.worked_on(db, invoices)
    bills = []
    for group in groups:
        bill = PageGroupOut.model_validate(group, from_attributes=True)
        bill.pages = [p.page_number for p in pages if p.group_id == group.id]
        bill.invoices = [PageInvoice(id=i.id, invoice_number=i.invoice_number, supplier_name=i.supplier_name,
                                     total_amount=i.total_amount, status=i.status, worked_on=i.id in worked_on)
                         for i in invoices if i.page_group_id == group.id]
        bills.append(bill)
    out = DocumentOut.model_validate(document)
    out.client_name = db.get_one(Client, document.client_id).name
    out.invoice_ids, out.pages_read = [i.id for i in invoices], len(pages)
    return DocumentPagesOut(document=out, version=document.grouping_version, bills=bills,
                            summary=bundles.summary(document, pages, groups),
                            pages=[PageOut.model_validate(p) for p in pages])


@router.get("/{document_id}/pages", response_model=DocumentPagesOut)
def list_pages(document_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Where every page went, and what still needs a person."""
    return _pages(db, get_owned(db, Document, user.firm_id, document_id))


@router.put("/{document_id}/pages", response_model=DocumentPagesOut)
def regroup_pages(document_id: uuid.UUID, body: RegroupIn, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    document = get_owned(db, Document, user.firm_id, document_id, lock=True)
    if document.grouping_version != body.version:
        raise HTTPException(409, "Someone else changed these pages. Reload and try again")
    bundles.regroup(db, user, document, body.bills, body.not_a_bill, body.discard_changes)
    db.commit()
    worker.wake()
    return _pages(db, document)


def _group(db: Session, user: User, document_id: uuid.UUID, group_id: uuid.UUID) -> tuple[Document, PageGroup]:
    document = get_owned(db, Document, user.firm_id, document_id, lock=True)
    group = get_owned(db, PageGroup, user.firm_id, group_id, lock=True)
    if group.document_id != document.id:
        raise HTTPException(404, "PageGroup not found")
    return document, group


@router.post("/{document_id}/bills/{group_id}/confirm", response_model=DocumentPagesOut)
def confirm_pages(document_id: uuid.UUID, group_id: uuid.UUID, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    document, group = _group(db, user, document_id, group_id)
    bundles.confirm(db, user, document, group)
    db.commit()
    return _pages(db, document)


@router.post("/{document_id}/bills/{group_id}/reread", response_model=DocumentPagesOut)
def read_bill_again(document_id: uuid.UUID, group_id: uuid.UUID, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    """Only this bill; the rest of the file is left alone."""
    document, group = _group(db, user, document_id, group_id)
    if group.status in ("waiting", "processing"):
        raise HTTPException(409, "This bill is being read already")
    bundles.remove_invoices(db, document, [group.id], discard=False)
    group.status, group.attempts, group.error_message = "waiting", 0, None
    record(db, user.firm_id, user.id, "reread", document,
           f"Asked to read bill {group.position} of {document.original_filename} again")
    bundles.finish(db, document)
    db.commit()
    worker.wake()
    return _pages(db, document)


@router.post("/{document_id}/bills/{group_id}/manual", response_model=DocumentPagesOut)
def enter_bill_manually(document_id: uuid.UUID, group_id: uuid.UUID, user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    document, group = _group(db, user, document_id, group_id)
    if group.status != "failed":
        raise HTTPException(409, "Only a bill that could not be read can be entered by hand")
    _blank_invoice(db, user, document, group)
    group.status, group.error_message = "extracted", None
    if document.status not in bundles.BUSY:
        bundles.finish(db, document)
    db.commit()
    return _pages(db, document)


@router.delete("/{document_id}", status_code=204)
def delete_document(document_id: uuid.UUID, user: User = Depends(reviewer),
                    db: Session = Depends(get_db)):
    """Delete a file and every invoice read from it, for good."""
    documents, invoices = lock_documents(db, user.firm_id, Document.id == document_id)
    if not documents:
        raise HTTPException(404, "Document not found")
    if any(i.status in ("approved", "exported") for i in invoices):
        raise HTTPException(409, "This bill is approved or exported. Reopen it before deleting it")
    document = documents[0]
    key = document.storage_key
    numbers = ", ".join(i.invoice_number or "(no number)" for i in invoices)
    record(db, user.firm_id, user.id, "deleted", document,
           f"Deleted {document.original_filename}" + (f", invoice {numbers}" if numbers else ""))
    delete_documents(db, user.firm_id, documents, invoices)
    db.commit()
    remove_files([key])


def _read(document: Document) -> bytes:
    try:
        return storage.path_for(document.storage_key).read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(404, "The original file is missing from storage") from exc


@router.get("/{document_id}/file")
def download(document_id: uuid.UUID, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    document = get_owned(db, Document, user.firm_id, document_id)
    name = quote(document.original_filename)
    return Response(_read(document), media_type=document.mime_type, headers={
        **PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


@router.get("/{document_id}/pages/{page}")
def page_image(document_id: uuid.UUID, page: int, small: bool = False, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    """One page as a picture, so the preview works the same for PDFs and photos."""
    document = get_owned(db, Document, user.firm_id, document_id)
    if not 1 <= page <= document.page_count:
        raise HTTPException(404, "Page not found")
    data, mime = storage.render_page(_read(document), document.mime_type, page - 1, 500 if small else 2400)
    return Response(data, media_type=mime,
                    headers={**PRIVATE, "Cache-Control": "private, max-age=600"})
