"""Finds where each bill starts in a file of several pages, from the OCR text alone (no AI call).

A decision never rests on the bill number alone. When the signs are weak or disagree, the page is still
given its most likely place, but marked "check"; a page with no sign at all is left for a person.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.core.config import get_settings
from app.invoice_processing.ocr import Page
from app.invoice_processing.ocr_quality import DATE
from app.invoice_processing.ocr_reply import tidy
from app.utils.gst import GSTIN_SEARCH_RE, normalise_number

NUMBER_LABEL = re.compile(
    r"\b(?:INVOICE|INV|BILL|MEMO|RECEIPT|VOUCHER|CREDIT\s+NOTE|DEBIT\s+NOTE|CN|DN)\s*\.?\s*"
    r"(?:(?:NO|NUMBER|NUM)\b|#)[\s.:#-]*")
AFTER_NUMBER = re.compile(r"\s{3,}|\b(?:INVOICE|BILL)?\s*(?:DATE|DATED|DT|PAGE|PLACE|STATE|TIME|GSTIN|PAN)\b|\||,")
HEADING = re.compile(r"\b(?:TAX\s*INVOICE|RETAIL\s+INVOICE|INVOICE|BILL\s+OF\s+SUPPLY|CASH\s+(?:MEMO|BILL)|(?:GST|RETAIL)\s+BILL"
                     r"|CREDIT\s+NOTE|DEBIT\s+NOTE)\b(?!\s*(?:NO|NUMBER|DATE|DT|VALUE|TOTAL|#)\b)")
BUYER = re.compile(r"\b(?:BILL(?:ED)?\s+TO|SHIP(?:PED)?\s+TO|BUYER|CONSIGNEE|CUSTOMER\s*NAME|SOLD\s+TO|M/S)\b")
PART = re.compile(r"\bPAGE\s*(?:NO)?\s*[.:]?\s*(\d{1,3})\s*(?:OF|/)\s*(\d{1,3})\b")
TOTAL = re.compile(r"\b(?:GRAND\s+TOTAL|INVOICE\s+TOTAL|BILL\s+(?:TOTAL|AMOUNT)|TOTAL\s+(?:AMOUNT|INVOICE|PAYABLE)|NET\s+(?:PAYABLE|AMOUNT|TOTAL)"
                   r"|AMOUNT\s+PAYABLE)\b|^\s*TOTAL\b")
GOES_ON = re.compile(r"\b(?:CONTINUED|CONTD|CONT)\b(?!\s+FROM)|\bCARRIED\s+(?:FORWARD|OVER)\b|\bC/[FO]\b|\bP\.?T\.?O\b")
COMES_FROM = re.compile(r"\bBROUGHT\s+(?:FORWARD|OVER)\b|\bB/F\b|\bCONT(?:INUED|D)?\.?\s+FROM\b")
AMOUNT = re.compile(r"\d[\d,]*\.\d{2}\b|\d{1,3}(?:,\d{2,3})+|\d{2,}\s*/-|\b\d{2,}\s*$")
MIN_CLEAR = 0.6  # below this the words themselves cannot be trusted


@dataclass
class Signs:
    number: str = ""
    gstins: list[str] = field(default_factory=list)  # in printed order: the seller's is normally first
    name: str = ""
    date: str = ""
    heading: bool = False
    buyer: bool = False
    total: bool = False
    part: tuple[int, int] | None = None  # page 2 of 3
    goes_on: bool = False
    comes_from: bool = False
    squeezed: str = ""


@dataclass
class Group:
    pages: list[int]
    signs: Signs
    reasons: list[str] = field(default_factory=list)  # why a person must check it


@dataclass
class Place:
    """Where one page belongs. group is None when a person must decide."""
    page: int
    group: int | None
    sure: bool
    reason: str | None


def ocr_status(page: Page | None) -> str:
    if page is None:
        return "failed"
    if page.is_blank:
        return "blank"
    if not page.lines or page.clear < MIN_CLEAR:
        return "unclear"
    return "little_text" if page.letters < get_settings().ocr_min_characters else "read"


def signs_of(text: str) -> Signs:
    text = tidy(text.upper())
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    part = next(((int(k), int(n)) for k, n in PART.findall(text) if 1 <= int(k) <= int(n)), None)
    dates = [re.sub(r"\W+", "/", d.group()) for r in rows if re.search(r"\bDATED?\b|\bDT\b", r) for d in re.finditer(DATE, r)]
    names = [r for r in rows[:6] if len(re.findall(r"[A-Z]", r)) >= 4 and not HEADING.search(r) and not PART.search(r)
             and not GOES_ON.search(r) and not COMES_FROM.search(r)
             and not re.search(r"\b(?:ORIGINAL|DUPLICATE|TRIPLICATE|GSTIN|COPY)\b", r)]
    return Signs(
        number=_number(rows), gstins=list(dict.fromkeys(GSTIN_SEARCH_RE.findall(text))), name=names[0] if names else "",
        date=dates[0] if dates else "", heading=any(HEADING.search(r) and len(r) < 90 for r in rows[:8]),
        buyer=bool(BUYER.search(text)), part=part,
        total=any((m := TOTAL.search(r)) and AMOUNT.search(r[m.end():]) and not GOES_ON.search(r) for r in rows),
        goes_on=bool(GOES_ON.search(text)), comes_from=bool(COMES_FROM.search(text)),
        squeezed=normalise_number(text))


def _number(rows: list[str]) -> str:
    """The value beside its label or, in a boxed layout, in the row below."""
    for n, row in enumerate(rows):
        if not (label := NUMBER_LABEL.search(row)):
            continue
        beside = AFTER_NUMBER.split(row[label.end():])[0]
        below = [w for r in rows[n + 1:n + 2] for w in r.split()[:1] if not re.fullmatch(DATE, w)]
        for value in (beside, *below):
            number = normalise_number(value)
            if re.search(r"\d", number) and 1 <= len(number) <= 24 and not GSTIN_SEARCH_RE.search(value):
                return number
    return ""


def _same_name(a: str, b: str) -> bool | None:
    if not a or not b:
        return None
    alike = SequenceMatcher(None, a, b).ratio()
    return True if alike > 0.85 else False if alike < 0.5 else None


def _decide(bill: Signs, page: Signs) -> tuple[str, bool, str | None]:
    """("join" | "start" | "ask", sure, reason) for a page that comes after the pages of `bill`."""
    both_gstin = bool(bill.gstins and page.gstins)
    # Without a GSTIN the first line is taken as the name, which only means something at the top of a bill.
    other_seller = page.gstins[0] not in bill.gstins if both_gstin else (
        (page.heading or page.buyer) and _same_name(bill.name, page.name) is False)
    same_seller = page.gstins[0] == bill.gstins[0] if both_gstin else bool(_same_name(bill.name, page.name))
    other_buyer = len(bill.gstins) > 1 and len(page.gstins) > 1 and bill.gstins[1] != page.gstins[1]
    other_date = bool(bill.date and page.date and bill.date != page.date)
    second_total = bill.total and page.total
    follows = bool(bill.part and page.part and page.part == (bill.part[0] + 1, bill.part[1]))
    same_number = bool(bill.number and (page.number == bill.number or not page.number and len(bill.number) >= 5
                                        and bill.number in page.squeezed))
    other_number = bool(bill.number and page.number and page.number != bill.number)

    if same_number and not other_seller:
        if follows or not (second_total and page.heading):
            return "join", True, None
        return "join", False, "It has the same bill number as the page before. It may be a second copy"
    if other_number:
        # One digit misread on page 2 of 2. But "page 2 of 50" may also count the pages of a whole print job.
        alike = SequenceMatcher(None, bill.number, page.number).ratio() > 0.75
        if follows and alike and not (other_seller or second_total or other_date):
            return "join", False, "It says it is the next page, but its bill number looks different"
        backed = other_seller or other_buyer or other_date or page.heading or page.buyer or second_total
        return "start", bool(backed), None if backed else "Only the bill number is different from the page before"
    if follows:
        return "join", not other_seller, "It says it is the next page, but the seller looks different" if other_seller else None
    if page.part and page.part[0] == 1:
        return "start", True, None
    if page.part:
        return "start", False, f"It says page {page.part[0]} of {page.part[1]}, but the page before it was not found"
    if (bill.goes_on or page.comes_from) and not bill.total and not other_seller:
        return "join", not page.heading or same_seller, "It looks like the next page of a bill, but has its own heading"
    signs = 2 * other_seller + page.heading + other_buyer + other_date + second_total + bool(page.number) + page.buyer
    if signs >= 3:
        return "start", True, None
    if signs == 2 or second_total or page.heading and bill.total:
        return "start", False, "It is probably a new bill, but few signs were found"
    if same_seller:
        return "join", True, None
    if not bill.total:
        return "join", False, "It is probably the rest of the bill before it, which has no total yet"
    return "ask", False, "No sign shows which bill this page belongs to"


def find_groups(pages: list[tuple[int, Page | None]]) -> tuple[list[Group], list[Place]]:
    """Every page gets exactly one place. None stands for a page on which the OCR failed."""
    groups: list[Group] = []
    places: list[Place] = []

    def start(number: int, signs: Signs, sure: bool, reason: str | None) -> None:
        groups.append(Group([number], signs, [] if sure else [f"Page {number}: {reason}"]))
        places.append(Place(number, len(groups) - 1, sure, reason))

    current: Group | None = None  # an unclear page never takes the pages after it
    for number, page in pages:
        status = ocr_status(page)
        if status == "blank":
            places.append(Place(number, None, False, "The page looks blank"))
            continue
        signs = signs_of(page.text) if page else Signs()
        if status in ("unclear", "failed"):
            start(number, signs, False, "The page is too unclear to tell which bill it belongs to")
            current = None
            continue
        if status == "little_text" and not signs.number and not signs.total:
            places.append(Place(number, None, False, "There is too little text to tell which bill it belongs to"))
            continue
        if current is None:
            strong = sum((bool(signs.number), signs.heading, bool(signs.gstins), signs.buyer, signs.total)) >= 2
            first = signs.part is None or signs.part[0] == 1
            if not strong and first and groups:
                places.append(Place(number, None, False, "No sign shows which bill this page belongs to"))
                continue
            start(number, signs, strong and first, None if strong and first else
                  "Few signs of a bill were found" if first else
                  f"It says page {signs.part[0]} of {signs.part[1]}, but the page before it was not found")
            current = groups[-1]
            continue
        action, sure, reason = _decide(current.signs, signs)
        reason = None if sure else reason
        if action == "ask":
            places.append(Place(number, None, False, reason))
        elif action == "join":
            current.pages.append(number)
            if reason:
                current.reasons.append(f"Page {number}: {reason}")
            places.append(Place(number, len(groups) - 1, sure, reason))
            _add(current.signs, signs)
        else:
            earlier = next((g for g in groups if signs.number and g.signs.number == signs.number and (
                not g.signs.gstins or not signs.gstins or g.signs.gstins[0] == signs.gstins[0])), None)
            if earlier:
                sure, reason = False, f"It has the same bill number as page {earlier.pages[0]}"
            if current.signs.part and signs.part == (current.signs.part[0] + 1, current.signs.part[1]):
                current.signs.part = None  # those numbers ran on over different bills, so no page is missing
            start(number, signs, sure, reason)
            current = groups[-1]
    for group in groups:
        if (part := group.signs.part) and part[0] < part[1]:
            group.reasons.append(f"It ends with page {part[0]} of {part[1]}. The next page was not found after it")
    return groups, places


def _add(bill: Signs, page: Signs) -> None:
    """What is known of a bill after another of its pages."""
    bill.number = bill.number or page.number
    bill.gstins += [g for g in page.gstins if g not in bill.gstins]
    bill.name, bill.date = bill.name or page.name, bill.date or page.date
    bill.total = bill.total or page.total
    bill.part, bill.goes_on = page.part or bill.part, page.goes_on
