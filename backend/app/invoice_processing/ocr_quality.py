"""Decides whether OCR text is good enough, or the document must be read by Claude Vision.

A detail counts against the OCR only when its label was read but its value was not. Without a label, the
bill most likely does not print it, which is not a fault of the OCR. Nor is "GSTIN: Not provided", or a wrong GSTIN
that the PDF's own text confirms. In a photo a wrong GSTIN may be a misread one, so there it does count.
"""

import re
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.invoice_processing.ocr import Page
from app.invoice_processing.ocr_reply import tidy
from app.utils.gst import GSTIN_GIVEN_RE, GSTIN_SEARCH_RE, gstin_problem

FOUND, NOT_PRINTED, UNREADABLE = "found", "not_printed", "unreadable"
PENALTY = 0.15  # taken off the score for each detail that is printed but was not read

AMOUNT = r"\d[\d,]*(?:\.\d{1,2})?(?![\d%])"
NUMBER_LABEL = (r"\b(?:INVOICE|INV|BILL|ILL|MEMO|RECEIPT|VOUCHER|NOTE)\b[^\n]{0,8}?\b(?:NO|NUMBER|NUM)\b"
                r"|\bNO\s*[.:]|\bINVOICE\s*#")
DATE = (r"\b\d{1,2}\s*[-/.]\s*(?:\d{1,2}|[A-Z]{3,9})\s*[-/.,]\s*\d{2,4}\b|\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b"
        r"|\b\d{1,2}(?:ST|ND|RD|TH)?\s+[A-Z]{3,9},?\s+\d{2,4}\b|\b[A-Z]{3,9}\s+\d{1,2},?\s+\d{4}\b")


@dataclass
class Quality:
    status: str  # good, low_confidence, cut_off, incomplete or failed
    score: float
    confidence: float
    checks: dict[str, str]
    poor_pages: list[Page] = field(default_factory=list)

    @property
    def is_good(self) -> bool:
        return self.status == "good"


def assess(pages: list[Page]) -> Quality:
    threshold = get_settings().ocr_quality_threshold
    printed = [p for p in pages if not p.is_blank]
    letters = sum(p.letters for p in printed)
    confidence = sum(p.confidence * p.letters for p in printed) / letters if letters else 0.0
    poor = [p for p in printed if not p.is_readable]
    if letters < get_settings().ocr_min_characters:
        return Quality("failed", 0.0, confidence, {}, printed or pages)
    checks = find_details("\n".join(p.text for p in printed), all(p.is_exact for p in printed))
    cut_off = [p for p in printed if p.is_readable and p.is_cut_off]
    clear = sum(p.clear * p.letters for p in printed) / letters
    unread = sum(state == UNREADABLE for state in checks.values())
    score = max(0.0, clear * (1 - PENALTY * unread))
    if poor or clear < threshold:
        status = "low_confidence"
        score = min(score, *(p.clear for p in poor)) if poor else score  # one bad page is enough to matter
    elif cut_off:
        status = "cut_off"
    elif score < threshold:
        status = "incomplete"
    else:
        status = "good"
    return Quality(status, score, confidence, checks, sorted(poor + cut_off, key=lambda p: p.number))


def find_details(text: str, exact: bool = False) -> dict[str, str]:
    """found, not_printed or unreadable for each detail. The values themselves are never returned."""
    text = tidy(text.upper())
    rows = [row for row in text.splitlines() if row.strip()]

    def near(label: str, value: str) -> str:
        """The value may be beside its label or, in a table, up to two rows below it."""
        at = [n for n, row in enumerate(rows) if re.search(label, row) and not re.search(r"\bCONTINUED\b|\bCONTD\b", row)]
        if not at:
            return NOT_PRINTED
        for n in at:
            beside = rows[n][re.search(label, rows[n]).end():]
            if any(re.search(value, part) for part in (beside, *rows[n + 1:n + 3])):
                return FOUND
        return UNREADABLE

    gstins = GSTIN_SEARCH_RE.findall(text)
    has_gstin = any(exact or gstin_problem(g) is None for g in gstins)
    items = [r for r in rows if re.search(r"[A-Z]{3}", r) and re.search(rf"(?:^|\s){AMOUNT}\s*(?:/-)?\s*$", r)
             and not re.search(r"TOTAL|GST|ROUND|TAX|DATE|PHONE|MOB|\bNO\b", r)]
    seller = has_gstin or any(len(re.findall(r"[A-Z]", r)) >= 4 for r in rows[:5])
    return {
        "invoice_number": near(NUMBER_LABEL, r"\d"),
        "invoice_date": FOUND if re.search(DATE, text) else near(r"\b(?:DATE|DATED|DT)\b", DATE),
        "seller": FOUND if seller else UNREADABLE,
        "gstin": FOUND if has_gstin else UNREADABLE if GSTIN_GIVEN_RE.search(text) else NOT_PRINTED,
        "line_items": FOUND if items else near(r"\b(?:DESCRIPTION|PARTICULARS|ITEMS?|PRODUCT|QTY|HSN)\b", AMOUNT),
        "taxable_amount": near(r"\bTAXABLE|\bSUB\s*-?\s*TOTAL", AMOUNT),
        "grand_total": near(r"TOTAL|PAYABLE|NET\s+AMOUNT", AMOUNT),
    }
