"""Finds invoices that may be the same. Staff confirm or dismiss each match."""

from dataclasses import dataclass
from difflib import SequenceMatcher

from app.models import Invoice
from app.utils.gst import financial_year, normalise_number


@dataclass(frozen=True)
class Match:
    score: float
    reason: str


def _same_supplier(a: Invoice, b: Invoice) -> bool:
    if a.supplier_gstin and b.supplier_gstin:
        return a.supplier_gstin == b.supplier_gstin
    names = [normalise_number(i.supplier_name) for i in (a, b)]
    return all(names) and SequenceMatcher(None, *names).ratio() >= 0.85


def _equal(a, b) -> bool:
    return a is not None and a == b


def compare(a: Invoice, b: Invoice, same_file: bool = False) -> Match | None:
    # One reading may call a bill an invoice and the next a receipt; only notes are truly different.
    notes = ("credit_note", "debit_note")
    if a.document_type != b.document_type and (a.document_type in notes or b.document_type in notes):
        return None  # a credit note normally repeats the details of its invoice
    number_a, number_b = normalise_number(a.invoice_number), normalise_number(b.invoice_number)
    same_number = bool(number_a) and number_a == number_b
    if same_file and (same_number or not (number_a and number_b)):
        return Match(1.0, "The same file was uploaded twice")
    if not _same_supplier(a, b):
        return None

    same_date = _equal(a.invoice_date, b.invoice_date)
    same_total = _equal(a.total_amount, b.total_amount)
    same_taxable = _equal(a.taxable_amount, b.taxable_amount)
    also = [name for name, same in
            (("date", same_date), ("taxable value", same_taxable), ("total", same_total)) if same]

    if same_number:
        # Numbering often restarts each April, so a repeat in another year is normal.
        other_year = (a.invoice_date and b.invoice_date
                      and financial_year(a.invoice_date) != financial_year(b.invoice_date))
        if other_year:
            return (Match(0.6, "Same supplier, invoice number and total, in different financial years")
                    if same_total else None)
        return Match(min(0.99, 0.85 + 0.05 * len(also)),
                     "Same " + ", ".join(["supplier", "invoice number", *also]))
    if same_date and (same_total or same_taxable):
        same = "Same " + ", ".join(["supplier", *also])
        if not (number_a and number_b):
            return Match(0.7, f"{same}; an invoice number is missing")
        if SequenceMatcher(None, number_a, number_b).ratio() >= 0.8:
            # Consecutive numbers also look alike, so this scores lower.
            return Match(0.65, f"{same}; invoice numbers are similar")
    return None
