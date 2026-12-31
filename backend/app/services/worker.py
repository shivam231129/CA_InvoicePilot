"""Background extraction. The documents table is the queue, so nothing is lost on restart.

A file of one page is read in one step. A PDF of several pages is first split into its bills (bundles.py),
and each bill is then read in a step of its own.
"""

import logging
import threading

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.invoice_processing import pipeline
from app.invoice_processing.schema import ExtractionError, ExtractionResult, build_record
from app.models import Document, DocumentPage, Invoice, PageGroup
from app.services import bundles, storage
from app.services.audit import record
from app.services.invoices import LISTS, lock_client, refresh_checks

logger = logging.getLogger("invoicepilot")
MAX_ATTEMPTS = 3
_wake, _stop = threading.Event(), threading.Event()
_threads: list[threading.Thread] = []
_one_bundle = threading.Lock()  # a long file never holds up every thread, so single bills still get read


def process_next() -> bool:
    """Do one waiting piece of work: a single bill, a bill of a longer file, or splitting a file."""
    if _process_document(SINGLE) or _process_group():
        return True
    if not _one_bundle.acquire(blocking=False):
        return False
    try:
        return _process_document(~SINGLE)
    finally:
        _one_bundle.release()


SINGLE = (Document.page_count == 1) | (Document.mime_type != "application/pdf")


def _process_document(kind) -> bool:
    with Session(get_engine()) as db:
        document = db.scalar(select(Document).where(Document.status == "uploaded", kind)
                             .order_by(Document.created_at).limit(1)
                             .with_for_update(skip_locked=True))
        if document is None:
            return False
        document.status = "processing"
        document.attempts += 1
        document.error_message = None
        document_id, key, mime = document.id, document.storage_key, document.mime_type
        pages, is_bundle = document.page_count, bundles.is_bundle(document)
        db.commit()

    if is_bundle:
        try:
            bundles.read_pages(document_id, storage.path_for(key).read_bytes(), pages)
            bundles.make_groups(document_id)
        except Exception:
            logger.exception("Splitting failed for document %s", document_id)
            _fail(document_id, "Something went wrong while splitting this file into bills",
                  pipeline.new_log(document_id) | {"processing_status": "failed"})
        wake()  # the other thread can start on the bills
        return True

    engine, log = get_settings().engine, pipeline.new_log(document_id)
    try:
        # No database connection is held during this slow step.
        result = pipeline.run(engine, storage.path_for(key).read_bytes(), mime, log)
        _save(document_id, engine, result, log)
    except ExtractionError as exc:
        _fail(document_id, str(exc), log)
    except Exception:
        logger.exception("Processing failed for document %s", document_id)
        log |= {"processing_status": "failed", "error_message": log["error_message"] or "Could not be saved"}
        _fail(document_id, "Something went wrong while processing this document", log)
    logger.info("Processed %s", {k: v for k, v in log.items() if k != "ocr_checks"})
    return True


def _process_group() -> bool:
    """Reads one bill of a longer file: only its own pages, with their saved OCR."""
    with Session(get_engine()) as db:
        group = db.scalar(select(PageGroup).join(Document, Document.id == PageGroup.document_id)
                          .where(PageGroup.status == "waiting", Document.status == "processing")
                          .order_by(PageGroup.created_at, PageGroup.position).limit(1)
                          .with_for_update(skip_locked=True, of=PageGroup))
        if group is None:
            return False
        group.status, group.error_message = "processing", None
        group.attempts += 1
        document = db.get_one(Document, group.document_id)
        rows = db.scalars(select(DocumentPage).where(DocumentPage.group_id == group.id)
                          .order_by(DocumentPage.page_number)).all()
        document_id, group_id, key = document.id, group.id, document.storage_key
        db.commit()
        numbers = [r.page_number for r in rows]
        db.expunge_all()

    engine = get_settings().engine
    log = pipeline.new_log(document_id) | {"page_group_id": str(group_id), "page_numbers": numbers}
    try:
        data = storage.path_for(key).read_bytes()
        result = pipeline.run(engine, storage.pick_pages(data, numbers), "application/pdf", log,
                              pages=bundles.pages_to_read(rows, data))
        _save(document_id, engine, result, log, group_id)
    except ExtractionError as exc:
        _fail(document_id, str(exc), log, group_id)
    except Exception:
        logger.exception("Processing failed for pages %s of document %s", numbers, document_id)
        log |= {"processing_status": "failed", "error_message": log["error_message"] or "Could not be saved"}
        _fail(document_id, "Something went wrong while processing this bill", log, group_id)
    logger.info("Processed %s", {k: v for k, v in log.items() if k != "ocr_checks"})
    return True


def _save(document_id, engine: str, result: ExtractionResult, log: dict, group_id=None) -> None:
    with Session(get_engine()) as db:
        document = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if document is None or document.status != "processing":
            return
        group = db.get(PageGroup, group_id) if group_id else None
        if group_id and (group is None or group.status != "processing"):
            return
        if group and len(result.invoices) > 1 and group.certainty != "confirmed":
            group.certainty = "check"
            group.reason = f"{len(result.invoices)} bills were read from these pages. Check that they are separate"
        lock_client(db, document.client_id)
        for raw in result.invoices:
            values, lists, original = build_record(raw, engine)
            invoice = Invoice(
                firm_id=document.firm_id, client_id=document.client_id, document_id=document.id, page_group_id=group_id,
                invoice_type=document.invoice_type, extracted_data=original, **values)
            db.add(invoice)
            db.flush()
            for name, model in LISTS.items():
                db.add_all(model(firm_id=document.firm_id, invoice_id=invoice.id, line_number=n,
                                 **row) for n, row in enumerate(lists[name], 1))
            record(db, document.firm_id, None, "extracted", invoice,
                   f"Read from {document.original_filename}" + _pages(log), {"engine": engine, "model": result._model, "processing": log})
            refresh_checks(db, invoice)
        if group is None:
            document.status = "extracted"
        else:
            group.status = "extracted"
            bundles.finish(db, document)
        db.commit()


def _pages(log: dict) -> str:
    return f", page {', '.join(map(str, log['page_numbers']))}" if log.get("page_numbers") else ""


def _fail(document_id, message: str, log: dict, group_id=None) -> None:
    with Session(get_engine()) as db:
        document = db.scalar(select(Document).where(Document.id == document_id).with_for_update())
        if document is None or document.status != "processing":
            return
        group = db.get(PageGroup, group_id) if group_id else None
        record(db, document.firm_id, None, "processing_failed", document,
               f"{document.original_filename}{_pages(log)}: {message}", {"processing": log})
        if group is not None:
            group.status, group.error_message = "failed", message[:500]
            bundles.finish(db, document)
        elif group_id is None:
            document.status, document.error_message = "failed", message
        db.commit()


def recover_interrupted() -> None:
    """Requeue documents that were being read when the server stopped (assumes one server)."""
    with Session(get_engine()) as db:
        group = PageGroup.status == "processing"
        db.execute(update(PageGroup).where(group, PageGroup.attempts >= MAX_ATTEMPTS)
                   .values(status="failed", error_message="Processing was interrupted repeatedly"))
        db.execute(update(PageGroup).where(group).values(status="waiting"))
        interrupted = Document.status == "processing"
        # A file that is already split is not at fault: each of its bills has its own count.
        db.execute(update(Document).where(interrupted, select(PageGroup.id).where(
            PageGroup.document_id == Document.id).exists()).values(attempts=0))
        db.execute(update(Document).where(interrupted, Document.attempts >= MAX_ATTEMPTS)
                   .values(status="failed", error_message="Processing was interrupted repeatedly"))
        db.execute(update(Document).where(interrupted).values(status="uploaded"))
        db.commit()


def _loop() -> None:
    while not _stop.is_set():
        try:
            busy = process_next()
        except Exception as exc:  # for example, the database is briefly down
            logger.error("Worker error: %s", type(exc).__name__)
            busy = False
        if not busy:
            _wake.wait(5)
            _wake.clear()


def wake() -> None:
    _wake.set()


def start() -> None:
    if get_settings().worker_threads < 1:
        return
    try:
        recover_interrupted()
    except Exception as exc:
        logger.error("Could not check for interrupted documents: %s", type(exc).__name__)
    _stop.clear()
    for n in range(get_settings().worker_threads):
        thread = threading.Thread(target=_loop, name=f"extract-{n}", daemon=True)
        thread.start()
        _threads.append(thread)


def stop() -> None:
    _stop.set()
    _wake.set()
    for thread in _threads:
        thread.join(timeout=2)
    _threads.clear()
