"""The shape every extraction engine returns."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr

from app.utils.gst import PAN_RE

HEADER_FIELDS = (
    "invoice_number", "invoice_date", "irn", "supplier_name", "supplier_gstin", "supplier_pan", "buyer_name",
    "buyer_gstin", "place_of_supply", "currency", "taxable_amount", "discount_amount",
    "cgst_amount", "sgst_amount", "igst_amount", "cess_amount", "tcs_amount", "round_off_amount",
    "total_amount",
)
AMOUNT_FIELDS = tuple(f for f in HEADER_FIELDS if f.endswith("_amount"))
DocumentType = Literal["invoice", "bill_of_supply", "retail_receipt", "unregistered_bill",
                       "credit_note", "debit_note"]
FieldName = Literal[HEADER_FIELDS]
Confidence = Literal["high", "medium", "low", "unreadable", "not_printed"]


class FieldReading(BaseModel):
    field: FieldName
    printed: str | None = Field(description="The characters exactly as printed, without the label")
    value: str | None = Field(description="Normalised value; null if unreadable or not printed")
    confidence: Confidence


class ExtractedItem(BaseModel):
    description: str | None
    hsn_sac: str | None = Field(description="HSN or SAC code, digits only")
    quantity: str | None
    unit: str | None = Field(description="Unit as printed, such as Nos, Kg or Box")
    unit_price: str | None
    discount_amount: str | None = Field(description="This line's discount in rupees, not percent")
    tax_rate: str | None = Field(description="Total GST percent, e.g. 18 for CGST 9 + SGST 9")
    taxable_amount: str | None = Field(description="Line value before GST; null if not printed")
    cgst_amount: str | None
    sgst_amount: str | None
    igst_amount: str | None
    cess_amount: str | None
    total_amount: str | None
    confidence: Confidence


class ExtractedTaxLine(BaseModel):
    hsn_sac: str | None
    tax_rate: str | None = Field(description="Total GST percent for the row")
    taxable_amount: str | None
    cgst_amount: str | None
    sgst_amount: str | None
    igst_amount: str | None
    cess_amount: str | None


class ExtractedCharge(BaseModel):
    label: str
    amount: str | None = Field(description="Before GST. Negative for a discount given after tax")
    gst_applies: Literal["yes", "no", "included", "unclear"]
    tax_rate: str | None


class ExtractedInvoice(BaseModel):
    """Amounts are plain decimal strings, so no precision is lost."""

    document_type: DocumentType
    reverse_charge: bool = Field(description="True only if the document says tax is payable on "
                                             "reverse charge")
    is_sez: bool = Field(description="True only if the document mentions a SEZ supply")
    fields: list[FieldReading] = Field(description="Exactly one entry for every field name")
    items: list[ExtractedItem]
    tax_lines: list[ExtractedTaxLine]
    charges: list[ExtractedCharge]
    warnings: list[str] = Field(description="Short notes on what a person must check")
    # Set only when the invoice was read from text; see ocr_reply.py.
    _details: dict | None = PrivateAttr(None)  # the whole reply, which has more than the app's fields
    _seller_missed: bool = PrivateAttr(False)  # a GSTIN is in the text, but the seller has none

    def reading(self, field: str) -> FieldReading:
        # A field that the reader left out is treated as unread, never as absent.
        return next((f for f in self.fields if f.field == field),
                    FieldReading(field=field, printed=None, value=None, confidence="unreadable"))


class ExtractionResult(BaseModel):
    invoices: list[ExtractedInvoice]
    _model: str | None = PrivateAttr(None)  # the AI model that read it; not part of its answer


class ExtractionError(Exception):
    """The message is safe to show to the user."""


class BadReply(ExtractionError):
    """The AI service answered, but not with a usable result."""


def to_decimal(value: str | None, places: int = 2, digits: int = 18) -> Decimal | None:
    """Read '₹1,25,000.00', '500/-', '(5.00)', '(-) 0.35' or '0.35-'. None if not a number.

    Letters inside a number (12S0.00) and unusual commas (5,90) are refused, not repaired.
    """
    if value is None:
        return None
    text = re.sub(r"(?i)rs\.?|inr|[₹\s%]", "", str(value)).replace("−", "-").replace("–", "-")
    text = re.sub(r"/-$|(?i:cr|dr)\.?$", "", text)
    negative = re.fullmatch(r"\(-\)(.+)|-(.+)|(.+)-|\((.+)\)", text)
    if negative:
        text = next(g for g in negative.groups() if g)
    text = text.removeprefix("(+)").removeprefix("+")
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})?(?:\.\d+)?", text) or not text:
        return None
    try:
        number = Decimal(text.replace(",", ""))
        if abs(number) >= Decimal(10) ** (digits - places):
            return None
        return (-number if negative else number).quantize(Decimal(1).scaleb(-places))
    except InvalidOperation:
        return None


def to_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value.strip()) if value else None
    except ValueError:
        return None


def to_text(value: str | None, limit: int) -> str | None:
    # Control characters break Excel, XML and PostgreSQL.
    text = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\ufffe\uffff]", " ", value or "").split())
    return text[:limit] or None


def to_gstin(value: str | None) -> str | None:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())[:15] or None


def to_hsn(value: str | None) -> str | None:
    return re.sub(r"\D", "", value or "")[:8] or None


def to_irn(value: str | None) -> str | None:
    text = re.sub(r"\s", "", value or "").lower()
    return text if re.fullmatch(r"[0-9a-f]{64}", text) else None


def to_pan(value: str | None) -> str | None:
    text = re.sub(r"\s", "", value or "").upper()
    return text if PAN_RE.match(text) else None


def clean_field(field: str, value: str | None):
    """The column value, or None when the text cannot be used."""
    limits = {"invoice_number": 64, "supplier_name": 200, "buyer_name": 200, "place_of_supply": 100}
    if field in limits:
        return to_text(value, limits[field])
    if field.endswith("_gstin"):
        return to_gstin(value)
    if field == "irn":
        return to_irn(value)
    if field == "supplier_pan":
        return to_pan(value)
    if field == "invoice_date":
        return to_date(value)
    if field == "currency":
        code = (value or "").strip().upper()
        return code if re.fullmatch(r"[A-Z]{3}", code) else None
    return to_decimal(value)


def clean_invoice(raw: ExtractedInvoice) -> dict:
    """Column values for an Invoice. Anything unusable becomes None and is flagged later."""
    values = {f: clean_field(f, raw.reading(f).value) for f in HEADER_FIELDS}
    values["currency"] = values["currency"] or "INR"
    return values | {"document_type": raw.document_type, "reverse_charge": raw.reverse_charge,
                     "is_sez": raw.is_sez}


def clean_item(raw: ExtractedItem) -> dict:
    return {
        "description": to_text(raw.description, 500),
        "hsn_sac": to_hsn(raw.hsn_sac),
        "quantity": to_decimal(re.sub(r"[A-Za-z. ]+$", "", raw.quantity or "") or None, 3),
        "unit": to_text(raw.unit, 20),
        "unit_price": to_decimal(raw.unit_price, 4),
        "discount_amount": to_decimal(raw.discount_amount),
        "tax_rate": to_decimal(raw.tax_rate, 2, 5),
        **{f: to_decimal(getattr(raw, f)) for f in
           ("taxable_amount", "cgst_amount", "sgst_amount", "igst_amount", "cess_amount")},
        "total_amount": to_decimal(raw.total_amount),
    }


def clean_tax_line(raw: ExtractedTaxLine) -> dict:
    amounts = ("taxable_amount", "cgst_amount", "sgst_amount", "igst_amount", "cess_amount")
    return {"hsn_sac": to_hsn(raw.hsn_sac), "tax_rate": to_decimal(raw.tax_rate, 2, 5),
            **{f: to_decimal(getattr(raw, f)) for f in amounts}}


def clean_charge(raw: ExtractedCharge) -> dict:
    return {"label": to_text(raw.label, 100), "amount": to_decimal(raw.amount),
            "is_taxable": {"yes": True, "no": False}.get(raw.gst_applies),
            "tax_rate": to_decimal(raw.tax_rate, 2, 5)}


def _split_charges(raw: ExtractedInvoice, values: dict, items: list[dict]) -> tuple[list[dict], list[str]]:
    """(the charges that count, a note for each one that is already inside the line values).

    The sum of the lines has the last word: it shows whether the charge was still added to them.
    """
    kept, notes = [], []
    lines = [i["taxable_amount"] for i in items]
    total = values["taxable_amount"]
    known = lines and None not in lines and total is not None and not values["discount_amount"]
    for charge, answer in ((clean_charge(c), c.gst_applies) for c in raw.charges):
        amount = charge["amount"]
        if known and amount and answer == "included" and sum(lines) + amount == total:
            charge["is_taxable"] = True
        elif amount is not None and (answer == "included" or known and amount and answer == "yes" and sum(lines) == total):
            notes.append(f"{charge['label'] or 'A charge'} of {amount:,.2f} is already included in the value of the lines, "
                         "so it is not added again")
            continue
        kept.append(charge)
    return kept, notes


def json_value(value):
    return value if value is None or isinstance(value, (str, int)) else str(value)


def build_record(raw: ExtractedInvoice, engine: str) -> tuple[dict, dict, dict]:
    """(invoice column values, {list name: rows}, the original reading to keep with it)."""
    values = clean_invoice(raw)
    lists = {"items": [clean_item(i) for i in raw.items],
             "tax_lines": [clean_tax_line(i) for i in raw.tax_lines]}
    lists["charges"], included = _split_charges(raw, values, lists["items"])
    readings = {f: raw.reading(f) for f in HEADER_FIELDS}
    original = {
        "engine": engine,
        "fields": {f: json_value(v) for f, v in values.items()},
        "printed": {f: to_text(r.printed, 200) for f, r in readings.items()},
        "confidence": {f: r.confidence for f, r in readings.items()},
        "unclear_items": [n for n, i in enumerate(raw.items, 1)
                          if i.confidence in ("low", "unreadable")],
        "warnings": [t for w in included + raw.warnings[:20] if (t := to_text(w, 300))],
        **{name: [{k: json_value(v) for k, v in row.items()} for row in rows]
           for name, rows in lists.items()},
    }
    if raw._details:
        original["details"] = raw._details
    return values, lists, original
