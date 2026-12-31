"""Offline reader for PDFs that contain real text. Nothing leaves this computer.

It uses simple patterns, so it is far less capable than the Claude engine: it cannot read scans or
photos (those come back blank for manual entry), and it does not read line items.
"""

import re
from datetime import datetime

from app.invoice_processing.schema import (
    HEADER_FIELDS, ExtractedInvoice, ExtractionResult, FieldReading)
from app.services.storage import pdf_text
from app.utils.gst import GSTIN_SEARCH_RE

NUMBER = r"\(?-?\d[\d,]*(?:\.\d{1,2})?\)?"
LABELS = {
    "taxable_amount": r"(?:total\s+)?taxable\s+(?:value|amount)|sub\s*-?\s*total",
    "cgst_amount": r"cgst",
    "sgst_amount": r"(?:sgst|utgst)",
    "igst_amount": r"igst",
    "cess_amount": r"cess",
    "tcs_amount": r"tcs",
    "round_off_amount": r"round(?:ed|ing)?\s*-?\s*off",
    "total_amount": r"(?:grand\s+total|invoice\s+total|total\s+(?:invoice\s+)?(?:amount|value)"
                    r"|amount\s+payable|net\s+(?:amount|payable)|total)",
}
DATE_FORMATS = ("%d/%m/%Y", "%d/%m/%y", "%d/%b/%Y", "%d/%b/%y", "%d/%B/%Y", "%Y/%m/%d")


def _amount(lines: list[str], label: str) -> str | None:
    """Last amount on the last line that starts with the label (totals come at the end)."""
    found = None
    for line in lines:
        match = re.match(rf"\s*(?:{label})\b(.*)$", line, re.I)
        if not match:
            continue
        rest = re.sub(r"@?\s*\d+(?:\.\d+)?\s*%", " ", match.group(1))  # drop tax rates
        numbers = re.findall(rf"(?<![\w.]){NUMBER}(?![\w%])", rest)
        if numbers:
            found = numbers[-1]
    return found


def _date(text: str) -> str | None:
    match = re.search(
        r"(?:invoice\s*date|bill\s*date|dated?)\s*[:\-.]*\s*"
        r"(\d{1,4}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/., ]+\d{2,4})", text, re.I)
    if match:
        value = re.sub(r"[-/., ]+", "/", match.group(1))
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(value, fmt).date().isoformat()
            except ValueError:
                pass
    return None


def parse_text(text: str) -> ExtractedInvoice:
    lines = text.splitlines()
    values = {field: _amount(lines, label) for field, label in LABELS.items()}
    number = re.search(
        r"(?:invoice|bill|inv)\s*(?:(?:no|number|num)\b|#)\s*[.:\-#]*\s*([A-Z0-9][A-Z0-9/\-_]*)",
        text, re.I)
    buyer_at = re.search(r"bill(?:ed)?\s+to|buyer|recipient|consignee|customer", text, re.I)
    split = buyer_at.start() if buyer_at else None
    gstins = [(m.start(), m.group()) for m in GSTIN_SEARCH_RE.finditer(text.upper())]
    if split is None:
        supplier = gstins[0][1] if gstins else None
        buyer = next((g for _, g in gstins if g != supplier), None)
    else:
        supplier = next((g for at, g in gstins if at < split), None)
        buyer = next((g for at, g in gstins if at > split), None)
    place = re.search(r"place\s+of\s+supply\s*[:\-]*\s*([^\n]{2,60}?)(?:\s{3,}|\n|$)", text, re.I)
    values |= {
        "invoice_number": number and number.group(1),
        "invoice_date": _date(text),
        "supplier_gstin": supplier,
        "buyer_gstin": buyer,
        "place_of_supply": place and place.group(1).strip(),
        "supplier_name": _name(lines),
        "buyer_name": None,
        "currency": "INR",
    }
    if split is not None:
        after = re.sub(r"^[^\n:]*:?", "", text[split:], count=1)
        same_line = re.match(r"[^\n:]*:\s*([^\n]+)", text[split:])
        values["buyer_name"] = (same_line and same_line.group(1).strip()) or _name(after.splitlines())
    # Pattern matching cannot judge layout, so everything it finds should be checked.
    fields = [FieldReading(field=f, printed=None, value=values.get(f) or None,
                           confidence="high" if f == "currency" else
                           "low" if values.get(f) else "not_printed") for f in HEADER_FIELDS]
    return ExtractedInvoice(
        document_type=next((kind for kind in ("bill_of_supply", "credit_note", "debit_note")
                            if re.search(rf"^\s*{kind.replace('_', ' ')}\b", text, re.I | re.M)), "invoice"),
        is_sez=False, fields=fields, items=[], tax_lines=[], charges=[], warnings=[],
        reverse_charge=bool(re.search(r"reverse\s+charge\s*[:\-?]*\s*(?:yes|y)\b", text, re.I)))


def _name(lines: list[str]) -> str | None:
    skip = re.compile(r"invoice|original|duplicate|triplicate|gstin|copy|recipient|page \d", re.I)
    for line in lines[:12]:
        name = re.split(r"\s{3,}", line.strip())[0]
        if len(re.findall(r"[A-Za-z]", name)) >= 3 and not skip.search(name):
            return name
    return None


def extract(data: bytes, mime: str) -> ExtractionResult:
    text = pdf_text(data) if mime == "application/pdf" else ""
    return ExtractionResult(invoices=[parse_text(text)])
