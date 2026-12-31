"""The order in which every document is read. The worker has no other way to read one.

  1. OCR of every page (ocr.py)
  2. Is the OCR text good enough? (ocr_quality.py)
  3. Good: the text goes to the JSON extraction. Poor: the document goes to Claude Vision, in one call.
Validation and saving follow in the worker, as before.
"""

import logging
import uuid

from app.core.config import get_settings
from app.invoice_processing import local_engine, ocr, ocr_quality, ocr_reply
from app.invoice_processing.ocr_quality import NOT_PRINTED, Quality
from app.invoice_processing.schema import BadReply, ExtractionError, ExtractionResult, to_decimal

logger = logging.getLogger("invoicepilot")


def new_log(document_id: uuid.UUID | None = None) -> dict:
    """The processing record of one document. It never holds text or values from the bill."""
    return {
        "document_id": str(document_id) if document_id else None, "ocr_engine": get_settings().ocr_engine,
        "ocr_runtime": ocr.RUNTIME, "ocr_status": None, "ocr_quality_score": None, "average_confidence": None,
        "ocr_checks": {}, "pages": None, "poor_pages": [], "fallback_required": False, "fallback_reason": None,
        "fallback_used": False, "fallback_provider": None, "extraction_method": None,
        "processing_status": "processing", "error_message": None}


def run(engine: str, data: bytes, mime: str, log: dict, usage: dict | None = None,
        pages: list[ocr.Page] | None = None) -> ExtractionResult:
    """Reads a document and fills in `log`, also when it raises ExtractionError.

    `pages` is given for one bill of a longer file, whose pages have been through the OCR already.
    """
    usage = {} if usage is None else usage
    try:
        pages, quality = _ocr(data, mime, log, pages)
        if engine == "claude":
            result = _with_claude(data, mime, pages, quality, log, usage)
        else:
            result = _offline(data, mime, pages, quality, log)
        if not result.invoices:
            raise ExtractionError("No invoice was found in this document")
    except ExtractionError as exc:
        log |= {"processing_status": "manual_review", "error_message": str(exc)}
        raise
    except Exception as exc:
        log |= {"processing_status": "failed", "error_message": type(exc).__name__}
        raise
    if log["processing_status"] == "processing":
        log["processing_status"] = "extracted"
    return result


def _ocr(data: bytes, mime: str, log: dict, pages: list[ocr.Page] | None) -> tuple[list[ocr.Page], Quality]:
    try:
        pages = ocr.read_pages(data, mime) if pages is None else pages
        quality = ocr_quality.assess(pages)
    except Exception as exc:  # a fault in the OCR must not lose the document: Vision can still read it
        logger.error("OCR failed: %s", type(exc).__name__)
        pages, quality = [], Quality("failed", 0.0, 0.0, {})
    log |= {"ocr_status": quality.status, "ocr_quality_score": round(quality.score, 3),
            "average_confidence": round(quality.confidence, 3), "ocr_checks": quality.checks,
            "pages": len(pages) or None, "poor_pages": [p.number for p in quality.poor_pages],
            "fallback_required": not quality.is_good,
            "fallback_reason": None if quality.is_good else f"ocr_{quality.status}"}
    return pages, quality


def _text(pages: list[ocr.Page]) -> str:
    pages = [p for p in pages if not p.is_blank]
    if len(pages) == 1:
        return ocr_reply.tidy(pages[0].text)
    return ocr_reply.tidy("\n\n".join(f"--- Page {p.number} ---\n{p.text}" for p in pages))


def _offline(data: bytes, mime: str, pages: list[ocr.Page], quality: Quality, log: dict) -> ExtractionResult:
    """Without an AI key there is no Vision to fall back on; what cannot be read is typed in."""
    if quality.is_good:
        log["extraction_method"] = "ocr_text_offline"
        return ExtractionResult(invoices=[local_engine.parse_text(_text(pages))])
    log |= {"extraction_method": "offline", "processing_status": "manual_review"}
    return local_engine.extract(data, mime)


def _with_claude(data: bytes, mime: str, pages: list[ocr.Page], quality: Quality, log: dict,
                 usage: dict) -> ExtractionResult:
    # Imported on first use: the Anthropic SDK takes several seconds to load.
    from app.invoice_processing import claude_engine

    first = None
    if quality.is_good:
        log["extraction_method"] = "ocr_text"
        exact = all(p.is_exact or p.is_blank for p in pages)
        try:
            # When the service itself fails, Vision would fail too, so only a bad reply goes on.
            first = claude_engine.extract_text(_text(pages), usage)
            reason = _trouble(claude_engine, first, quality, _text(pages) if exact else None)
        except BadReply:
            reason = "extraction_incomplete"
        if reason is None:
            first._model += " from PDF text checked by OCR" if exact else " from OCR text"
            return first
        log |= {"fallback_required": True, "fallback_reason": reason}

    log |= {"fallback_used": True, "fallback_provider": "Claude Vision"}
    poor = quality.poor_pages
    try:
        if poor and len(poor) < sum(not p.is_blank for p in pages):  # only some pages are unclear
            clear = _text([p for p in pages if p not in poor])
            content = claude_engine.mixed_content(clear, [(p.number, p.picture) for p in poor])
            method = "ocr_text_and_claude_vision"
        else:
            if mime != "application/pdf" and pages and pages[0].rotation:
                data = pages[0].picture  # the same photo, turned upright
            content, method = claude_engine.document_content(data, mime), "claude_vision"
        result = claude_engine.extract_document(content, usage)
        if first and first.invoices and not result.invoices:
            raise BadReply("No invoice was found in the picture")
    except ExtractionError as exc:
        log["error_message"] = f"Claude Vision: {exc}"
        if first is None or not first.invoices:
            raise ExtractionError(f"This document needs manual review. {exc}") from exc
        log["processing_status"] = "manual_review"  # the first reading is kept, with its flags
        first._model += " from OCR text"
        return first
    log["extraction_method"] = method
    if claude_engine.reading_issues(result):  # saved with its flags, but a person has to complete it
        log["processing_status"] = "manual_review"
    result._model += " from picture" if method == "claude_vision" else " from OCR text and pictures"
    return result


def _trouble(claude_engine, result: ExtractionResult, quality: Quality, exact: str | None) -> str | None:
    """Why a reading of good OCR text still cannot be trusted, or None. `exact` is the text when it is certain.

    A detail that the bill does not print is no reason to pay for Vision. Neither is a sum that does
    not add up, or a wrong GSTIN, when the characters are certain: then the bill itself is wrong, and staff
    must see that. Neither is a taxable total that is only printed line by line.
    """
    if not result.invoices or any(i._seller_missed for i in result.invoices):
        return "extraction_incomplete"
    checks = {"invoice_number": "invoice_number", "invoice_date": "invoice_date", "supplier_name": "seller",
              "taxable_amount": "taxable_amount", "total_amount": "grand_total"}
    issues = claude_engine.reading_issues(result)
    # The model doubts a total that does not add up. When it is printed exactly so, the bill is wrong.
    wrong_bill = (exact and any(i.code == "total_mismatch" for i in issues)
                  and all(to_decimal(i.reading("total_amount").value) in ocr_reply.numbers_in(exact) for i in result.invoices))
    for issue in issues:
        if wrong_bill and issue.field == "total_amount" and issue.code == "low_confidence":
            continue
        if issue.field == "taxable_amount" and issue.code in ("missing", "low_confidence") and _only_on_lines(result):
            continue
        if issue.code == "missing":
            if quality.checks.get(checks.get(issue.field), NOT_PRINTED) != NOT_PRINTED:
                return "extraction_incomplete"
        elif issue.code in ("low_confidence", "unreadable") or issue.code == "gstin_invalid" and not exact:
            return "low_confidence_fields"
        elif not exact:
            return "amounts_do_not_agree"
    return None


def _only_on_lines(result: ExtractionResult) -> bool:
    """Whether every line has its taxable value, and a taxable total, if given, is their sum. Staff still see the flag."""
    for invoice in result.invoices:
        values = [to_decimal(i.taxable_amount) for i in invoice.items]
        total = to_decimal(invoice.reading("taxable_amount").value)
        if not values or None in values or total not in (None, sum(values)):
            return False
    return True
