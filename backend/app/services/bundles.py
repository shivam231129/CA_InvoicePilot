"""PDFs of several pages: every page is read, given to one bill, and accounted for.

The worker calls read_pages and make_groups, then reads each group like a separate file. All progress
is saved page by page, so a restart carries on where it stopped.
"""

import logging
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.db.tenant import firm_select
from app.invoice_processing import ocr, page_groups
from app.models import Document, DocumentPage, Gstr2bEntry, Invoice, PageGroup, TaxReview, User
from app.services.audit import record
from app.services.deletion import delete_documents
from app.services.invoices import refresh_checks

logger = logging.getLogger("invoicepilot")
BUSY = ("uploaded", "processing")


def is_bundle(document: Document) -> bool:
    return document.mime_type == "application/pdf" and document.page_count > 1


def pages_of(db: Session, document: Document) -> list[DocumentPage]:
    return list(db.scalars(firm_select(DocumentPage, document.firm_id)
                           .where(DocumentPage.document_id == document.id).order_by(DocumentPage.page_number)))


def groups_of(db: Session, document: Document) -> list[PageGroup]:
    return list(db.scalars(firm_select(PageGroup, document.firm_id)
                           .where(PageGroup.document_id == document.id).order_by(PageGroup.position)))


# --- reading and grouping, called by the worker ---
def read_pages(document_id: uuid.UUID, data: bytes, count: int) -> None:
    """OCR of every page that has not been saved yet. No page is skipped, whatever is on it."""
    with Session(get_engine()) as db:
        done = set(db.scalars(select(DocumentPage.page_number).where(DocumentPage.document_id == document_id)))
    for number in range(1, count + 1):
        if number in done:
            continue
        try:
            page = ocr.read_page(data, number)
        except Exception as exc:  # the page is kept and marked, and Claude Vision can still read it
            logger.error("OCR of page %s failed for document %s: %s", number, document_id, type(exc).__name__)
            page = None
        clean = lambda text: text.replace("\x00", "")  # noqa: E731  (PostgreSQL cannot store this character)
        with Session(get_engine()) as db:
            document = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
            if document is None or document.status != "processing":
                return
            document.attempts = 0  # it is making progress
            db.add(DocumentPage(
                firm_id=document.firm_id, document_id=document.id, page_number=number,
                ocr_status=page_groups.ocr_status(page), ocr_text=clean(page.text) if page else "",
                ocr_lines=[[clean(x.text), round(x.confidence, 3)] for x in page.lines] if page else [],
                ocr_confidence=page.confidence if page else 0.0, is_exact=bool(page and page.is_exact),
                rotation=page.rotation if page else 0, reason="Waiting to be sorted"))
            db.commit()


def _page(row: DocumentPage) -> ocr.Page | None:
    if row.ocr_status == "failed":
        return None
    return ocr.Page(row.page_number, [ocr.Line(text, score, None) for text, score in row.ocr_lines], b"",
                    text=row.ocr_text, is_blank=row.ocr_status == "blank", is_exact=row.is_exact, rotation=row.rotation)


def pages_to_read(rows: list[DocumentPage], data: bytes) -> list[ocr.Page]:
    """The saved OCR of one bill. A picture is made only of the pages that Claude Vision may need."""
    pages = []
    for row in rows:
        page = _page(row) or ocr.Page(row.page_number, [], b"")
        if not page.is_blank and (not page.is_readable or page.is_cut_off):
            page.picture = ocr.upright_picture(data, row.page_number, row.rotation)
        pages.append(page)
    return pages


def make_groups(document_id: uuid.UUID) -> None:
    with Session(get_engine()) as db:
        document = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if document is None or document.status != "processing":
            return
        rows = pages_of(db, document)
        if not groups_of(db, document):
            found, places = page_groups.find_groups([(r.page_number, _page(r)) for r in rows])
            groups = [PageGroup(firm_id=document.firm_id, document_id=document.id, position=n,
                                certainty="check" if g.reasons else "sure", reason=". ".join(g.reasons)[:500] or None)
                      for n, g in enumerate(found, 1)]
            db.add_all(groups)
            db.flush()
            for row, place in zip(rows, places, strict=True):
                assert row.page_number == place.page
                row.assignment = "review" if place.group is None else "bill"
                row.group_id = None if place.group is None else groups[place.group].id
                row.certainty, row.reason = "sure" if place.sure else "check", place.reason
            unknown = [p.page for p in places if p.group is None]
            record(db, document.firm_id, None, "pages_grouped", document,
                   f"Found {len(groups)} bills in {len(rows)} pages of {document.original_filename}"
                   + (f"; {len(unknown)} pages need checking" if unknown else ""),
                   {"bills": [g.pages for g in found], "unidentified": unknown})
        else:
            db.execute(update(PageGroup).where(PageGroup.document_id == document.id, PageGroup.status == "processing")
                       .values(status="waiting"))
        finish(db, document)
        db.commit()


def finish(db: Session, document: Document) -> None:
    """Once no bill is waiting: check that no page is lost, and set the status. Needs the document locked."""
    db.flush()
    groups = groups_of(db, document)
    if any(g.status in ("waiting", "processing") for g in groups):
        document.status = "processing"
        return
    result = summary(document, pages_of(db, document), groups)
    has_invoice = db.scalar(select(Invoice.id).where(Invoice.document_id == document.id).limit(1))
    document.status = "extracted" if has_invoice else "failed"
    document.error_message = "; ".join(result["problems"])[:500] or (
        None if has_invoice else "No bill was found in this file")


# --- the count of the pages ---
def summary(document: Document, pages: list[DocumentPage], groups: list[PageGroup]) -> dict:
    """The page count that staff see. `problems` lists everything that is not settled."""
    missing = sorted(set(range(1, document.page_count + 1)) - {p.page_number for p in pages})
    review = [p.page_number for p in pages if p.assignment == "review"]
    ocr_failed = [p.page_number for p in pages if p.ocr_status == "failed"]
    failed, check = [g for g in groups if g.status == "failed"], [g for g in groups if g.certainty == "check"]
    problems = []
    if document.status != "uploaded" and missing and groups:
        problems.append(f"Not read at all: page {_list(missing)}")
    if review:
        problems.append(f"In no bill yet: page {_list(review)}")
    if failed:
        problems.append(f"{len(failed)} {'bill' if len(failed) == 1 else 'bills'} could not be read")
    if check:
        problems.append(f"Check the pages of {len(check)} {'bill' if len(check) == 1 else 'bills'}")
    return {
        "total_pages": document.page_count, "pages_read": len(pages) - len(ocr_failed), "ocr_failed": ocr_failed,
        "invoices_detected": len(groups), "pages_in_invoices": sum(p.assignment == "bill" for p in pages),
        "unidentified": review, "not_a_bill": [p.page_number for p in pages if p.assignment == "not_a_bill"],
        "not_processed": missing, "failures": len(failed), "to_check": len(check),
        "waiting": sum(g.status in ("waiting", "processing") for g in groups), "problems": problems}


def _list(numbers: list[int]) -> str:
    return ", ".join(map(str, numbers[:30])) + ("…" if len(numbers) > 30 else "")


# --- changes by staff ---
def worked_on(db: Session, invoices: list[Invoice]) -> set[uuid.UUID]:
    """Invoices that someone has already corrected, decided on or linked."""
    ids = [i.id for i in invoices]
    linked = set(db.scalars(select(TaxReview.invoice_id).where(TaxReview.invoice_id.in_(ids)))) | set(
        db.scalars(select(Gstr2bEntry.linked_invoice_id).where(Gstr2bEntry.linked_invoice_id.in_(ids))))
    return linked | {i.id for i in invoices if i.version != 1 or i.status != "pending_review"}


def remove_invoices(db: Session, document: Document, group_ids: list[uuid.UUID], discard: bool) -> None:
    """Before their pages are read again. Approved bills are never removed."""
    invoices = list(db.scalars(firm_select(Invoice, document.firm_id).where(
        Invoice.page_group_id.in_(group_ids)).order_by(Invoice.id).with_for_update()))
    if locked := [i.invoice_number or "(no number)" for i in invoices if i.status in ("approved", "exported")]:
        raise HTTPException(409, f"Already approved or exported: {', '.join(locked)}. Reopen it first")
    if not discard and worked_on(db, invoices):
        raise HTTPException(409, "Someone has already worked on one of these bills, so reading it again would lose that work")
    delete_documents(db, document.firm_id, [], invoices)


def regroup(db: Session, user: User, document: Document, bills: list[list[int]], not_a_bill: list[int],
            discard: bool) -> None:
    """Staff's own sorting of the pages. Only the bills whose pages change are read again."""
    if document.status in BUSY:
        raise HTTPException(409, "This file is still being read. Try again when it is done")
    rows = {p.page_number: p for p in pages_of(db, document)}
    named = [n for bill in bills for n in bill] + not_a_bill
    if not rows:
        raise HTTPException(409, "This file has not been split into pages")
    if len(named) != len(set(named)):
        raise HTTPException(400, "A page can only be in one place")
    if any(not bill for bill in bills) or not set(named) <= rows.keys():
        raise HTTPException(400, "Every bill needs at least one page of this file")

    old = {g.id: sorted(n for n, p in rows.items() if p.group_id == g.id) for g in groups_of(db, document)}
    before = {"bills": list(old.values()), "not_a_bill": [n for n, p in rows.items() if p.assignment == "not_a_bill"]}
    wanted = sorted(sorted(bill) for bill in bills)
    kept = {tuple(pages): key for key, pages in old.items() if pages in wanted}
    gone = [key for key in old if key not in kept.values()]
    remove_invoices(db, document, gone, discard)

    for row in rows.values():
        if row.page_number in not_a_bill:
            place = ("not_a_bill", None, "confirmed", None)
        elif row.page_number not in named:
            place = ("review", None, "check", row.reason if row.assignment == "review" else "Left for checking")
        elif row.group_id in gone or row.group_id is None:
            place = ("review", None, "check", None)  # for a moment, until its new group exists
        else:
            continue
        row.assignment, row.group_id, row.certainty, row.reason = place
    db.flush()
    for group in groups_of(db, document):
        if group.id in gone:
            db.delete(group)
    db.flush()
    for position, pages in enumerate(wanted, 1):
        if key := kept.get(tuple(pages)):
            db.get_one(PageGroup, key).position = position
            continue
        group = PageGroup(firm_id=document.firm_id, document_id=document.id, position=position, certainty="confirmed")
        db.add(group)
        db.flush()
        for number in pages:
            row = rows[number]
            row.assignment, row.group_id, row.certainty, row.reason = "bill", group.id, "confirmed", None
    document.grouping_version += 1
    record(db, user.firm_id, user.id, "pages_regrouped", document,
           f"Changed the page grouping of {document.original_filename}",
           {"before": before, "after": {"bills": wanted, "not_a_bill": sorted(not_a_bill)}})
    finish(db, document)


def confirm(db: Session, user: User, document: Document, group: PageGroup) -> None:
    group.certainty, group.reason = "confirmed", None
    numbers = []
    for row in pages_of(db, document):
        if row.group_id == group.id:
            row.certainty, row.reason = "confirmed", None
            numbers.append(row.page_number)
    record(db, user.firm_id, user.id, "pages_confirmed", document,
           f"Confirmed that page {_list(numbers)} of {document.original_filename} is one bill", {"pages": numbers})
    for invoice in db.scalars(firm_select(Invoice, user.firm_id).where(Invoice.page_group_id == group.id)):
        refresh_checks(db, invoice)  # the warning about its pages goes away
    if document.status not in BUSY:
        finish(db, document)


def page_numbers(db: Session, invoice: Invoice) -> list[int]:
    return list(db.scalars(firm_select(DocumentPage, invoice.firm_id).with_only_columns(DocumentPage.page_number).where(
        DocumentPage.group_id == invoice.page_group_id).order_by(DocumentPage.page_number))) if invoice.page_group_id else []


def invoices_in_page_order(db: Session, document: Document) -> list[uuid.UUID]:
    """The bills are read side by side, so the order in which they were saved is not the order of the file."""
    first_page = (select(func.min(DocumentPage.page_number)).where(DocumentPage.group_id == Invoice.page_group_id)
                  .correlate(Invoice).scalar_subquery())
    return list(db.scalars(firm_select(Invoice, document.firm_id).with_only_columns(Invoice.id).where(
        Invoice.document_id == document.id).order_by(first_page, Invoice.created_at, Invoice.id)))


def progress(db: Session, firm_id: uuid.UUID, documents: list[Document]) -> dict:
    """{document id: (pages read, things to check)} for a list of files, in three queries."""
    ids = [d.id for d in documents if is_bundle(d)]
    if not ids:
        return {}

    def count(model, *where):
        return dict(db.execute(select(model.document_id, func.count()).where(
            model.firm_id == firm_id, model.document_id.in_(ids), *where).group_by(model.document_id)).all())

    read, review = count(DocumentPage), count(DocumentPage, DocumentPage.assignment == "review")
    groups = count(PageGroup, (PageGroup.certainty == "check") | (PageGroup.status == "failed"))
    return {i: (read[i], review.get(i, 0) + groups.get(i, 0)) for i in ids if i in read}
