"""Rules that check an invoice. They only flag; people decide, and nothing is ever adjusted."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.invoice_processing.schema import AMOUNT_FIELDS, HEADER_FIELDS, to_decimal, to_gstin
from app.models import Client, Invoice, InvoiceCharge, InvoiceItem, InvoiceTaxLine
from app.utils.gst import STATES, gstin_problem, is_not_given, state_code, suggested_number

ZERO = Decimal(0)
PAISA = Decimal("0.01")
RUPEE = Decimal("1.00")
# 0.1 merchant exports; 1, 6 and 7.5 special schemes; 12 and 28 mostly before 22 September 2025.
GST_RATES = {Decimal(r) for r in
             ("0", "0.1", "0.25", "1", "1.5", "3", "5", "6", "7.5", "12", "18", "28", "40")}
RATE_CHANGE = date(2025, 9, 22)
TAXES = ("cgst_amount", "sgst_amount", "igst_amount")
LABELS = {
    "invoice_number": "Invoice number", "invoice_date": "Invoice date",
    "irn": "IRN", "supplier_pan": "Supplier PAN", "supplier_name": "Supplier name", "supplier_gstin": "Supplier GSTIN",
    "buyer_name": "Buyer name", "buyer_gstin": "Buyer GSTIN",
    "place_of_supply": "Place of supply", "currency": "Currency",
    "taxable_amount": "Taxable value", "discount_amount": "Discount",
    "cgst_amount": "CGST", "sgst_amount": "SGST", "igst_amount": "IGST", "cess_amount": "Cess",
    "tcs_amount": "TCS", "round_off_amount": "Round off", "total_amount": "Invoice total",
    "ledger_name": "Ledger", "invoice_type": "Invoice type", "document_type": "Document type",
    "reverse_charge": "Reverse charge", "is_sez": "SEZ supply",
}


# Bills on which no GST may be charged.
NO_GST = ("bill_of_supply", "unregistered_bill")


@dataclass(frozen=True)
class Issue:
    field: str | None
    code: str
    message: str
    severity: str  # error: must be fixed or overridden with a reason; warning: check it


def unexplained_difference(inv: Invoice, charges: list[InvoiceCharge], value: Decimal | None = None) -> Decimal | None:
    """Grand total minus everything printed that should make it up. Zero when it adds up.

    value stands in for a taxable value that is not printed.
    """
    value = inv.taxable_amount if value is None else value
    if value is None or inv.total_amount is None:
        return None
    parts = ["tcs_amount", "round_off_amount"]
    if not inv.reverse_charge:  # the buyer pays this tax to the government, not to the supplier
        parts += [*TAXES, "cess_amount"]
    after_tax = sum((c.amount or ZERO for c in charges if not c.is_taxable), ZERO)
    return inv.total_amount - value - after_tax - sum((getattr(inv, p) or ZERO for p in parts), ZERO)


def validate(inv: Invoice, client: Client, items: list[InvoiceItem] = (),
             tax_lines: list[InvoiceTaxLine] = (), charges: list[InvoiceCharge] = (),
             today: date | None = None) -> list[Issue]:
    issues: list[Issue] = []

    def add(severity, field, code, message):
        issues.append(Issue(field, code, message, severity))

    _check_reading(inv, add)
    _check_parties(inv, client, add)
    if inv.invoice_date and inv.invoice_date > (today or date.today()):
        add("error", "invoice_date", "future_date", "Invoice date is in the future")
    if inv.invoice_number and len(inv.invoice_number) > 16:
        add("warning", "invoice_number", "number_too_long",
            "Invoice number is longer than the 16 characters GST rules allow")
    if inv.invoice_number and (better := suggested_number(inv.invoice_number)):
        kind = "I/l" if inv.invoice_number.replace("l", "I") == better else "character"
        add("warning", "invoice_number", "number_misread",
            f"Possible {kind} misread in invoice number '{inv.invoice_number}' (suggested: '{better}') — verify "
            "against PDF before GSTR-2B matching.")
    if inv.currency != "INR":
        add("warning", "currency", "foreign_currency", f"Amounts are in {inv.currency}, not INR")
    if inv.document_type in ("credit_note", "debit_note"):
        add("warning", "document_type", "not_an_invoice",
            f"This is a {inv.document_type.replace('_', ' ')}, not an invoice")
    for field in AMOUNT_FIELDS:
        value = getattr(inv, field)
        if (value is not None and value < 0 and field != "round_off_amount"
                and inv.document_type != "credit_note"):
            add("warning", field, "negative_amount",
                f"{LABELS[field]} is negative. Check whether this is a credit note")
    _check_document_type(inv, add)
    _check_tax_type(inv, add)
    _check_total(inv, charges, add)
    _check_total_from_lines(inv, items, charges, add)
    _check_lines(inv, items, charges, add)
    _check_rates(inv, items, tax_lines, charges, add)
    for row in (*items, *tax_lines):
        if row.hsn_sac and len(row.hsn_sac) not in (4, 6, 8):
            where = "Line" if isinstance(row, InvoiceItem) else "Tax row"
            add("warning", None, "hsn_invalid", f"{where} {row.line_number}: HSN/SAC {row.hsn_sac} "
                                                "should have 4, 6 or 8 digits")
    return issues


def _check_document_type(inv: Invoice, add) -> None:
    if inv.document_type not in NO_GST:
        return
    kind = inv.document_type.replace("_", " ")
    if any(getattr(inv, f) for f in (*TAXES, "cess_amount")):
        add("error", "document_type", "gst_not_allowed",
            f"GST is charged, but a {kind} cannot charge GST. Check the document type and the tax")
    if inv.document_type == "unregistered_bill" and inv.supplier_gstin:
        add("warning", "document_type", "supplier_registered",
            "Marked as an unregistered bill, but the supplier has a GSTIN")
    if inv.taxable_amount is None and inv.total_amount is not None:
        add("warning", "taxable_amount", "value_not_printed",
            "No value before round off is printed, so the total could not be checked")


def _check_reading(inv: Invoice, add) -> None:
    """Flags from the reader's own doubts. A value changed by a person is no longer doubted."""
    data = inv.extracted_data or {}
    printed, original = data.get("printed", {}), data.get("fields", {})
    # Records read before confidence levels existed only have a list of uncertain fields.
    levels = data.get("confidence") or dict.fromkeys(data.get("uncertain_fields", []), "low")
    required = {"invoice_number", "invoice_date", "supplier_name", "taxable_amount", "total_amount"}
    if inv.document_type in NO_GST:
        required.remove("taxable_amount")
    for field in HEADER_FIELDS:
        value, text, level = getattr(inv, field), printed.get(field), levels.get(field)
        name = LABELS[field]
        if is_not_given(text):
            text = None
        if value is None:
            must_read = field in required or field in AMOUNT_FIELDS or field.endswith("_gstin")
            severity = "error" if must_read else "warning"
            if text:
                add(severity, field, "unreadable", f'{name} could not be read. Printed as "{text}"')
            elif field in required:
                add("error", field, "missing", f"{name} is missing or unreadable")
            elif level == "unreadable":
                add("warning", field, "unreadable", f"{name} is printed but could not be read")
            continue
        now = value if isinstance(value, str) else str(value)
        if now != original.get(field):
            continue
        if text and field in AMOUNT_FIELDS:
            shown = to_decimal(text)
            # Signs are not compared: "Less: round off 0.35" is a correct -0.35.
            differs = shown is not None and abs(shown) != abs(value)
        else:
            differs = bool(text) and field.endswith("_gstin") and to_gstin(text) != value
        if differs:
            add("error", field, "differs_from_print", f'{name} was read as {now} but is printed as "{text}"')
        elif level == "low":
            add("warning", field, "low_confidence", f"{name} may be misread. Please check")
    if lines := data.get("unclear_items"):
        add("warning", None, "low_confidence",
            f"Line {', '.join(map(str, lines))} may be misread. Please check")
    for note in data.get("warnings", []):
        add("warning", None, "reader_note", f"Note from the reader: {note}")


def _check_parties(inv: Invoice, client: Client, add) -> None:
    unread = (inv.extracted_data or {}).get("printed", {})
    for field in ("supplier_gstin", "buyer_gstin"):
        gstin = getattr(inv, field)
        if gstin is None and inv.document_type == "unregistered_bill":
            continue
        if gstin is None and (not unread.get(field) or is_not_given(unread[field])):
            add("warning", field, "missing",
                f"{LABELS[field]} is missing. Check whether the party is unregistered")
        elif gstin and (problem := gstin_problem(gstin)):
            add("error", field, "gstin_invalid", f"{LABELS[field]} {problem}")
    if (inv.supplier_pan and inv.supplier_gstin and not gstin_problem(inv.supplier_gstin)
            and inv.supplier_gstin[2:12] != inv.supplier_pan):
        add("warning", "supplier_pan", "pan_mismatch", "Supplier PAN does not match the PAN inside the GSTIN")
    # The client should be the buyer on purchases and the supplier on sales.
    own = "supplier_gstin" if inv.invoice_type == "sales" else "buyer_gstin"
    if client.gstin and getattr(inv, own) and getattr(inv, own) != client.gstin:
        add("warning", own, "client_gstin_mismatch",
            f"{LABELS[own]} does not match the client's GSTIN {client.gstin}")


def _check_tax_type(inv: Invoice, add) -> None:
    cgst, sgst, igst = (getattr(inv, f) or ZERO for f in TAXES)
    if igst and (cgst or sgst):
        add("error", "igst_amount", "tax_mix", "IGST is charged together with CGST/SGST")
        return
    if abs(cgst - sgst) > PAISA:
        add("error", "cgst_amount", "cgst_sgst_differ", "CGST and SGST should be equal")
    if not (cgst or sgst or igst) or not inv.supplier_gstin or gstin_problem(inv.supplier_gstin):
        return
    # The place of supply decides the tax. The buyer's state is used only when it is not printed.
    source = "place of supply"
    place = state_code(inv.place_of_supply)
    if place is None and inv.buyer_gstin and not gstin_problem(inv.buyer_gstin):
        source, place = "buyer's GSTIN", inv.buyer_gstin[:2]
    if place is None:
        return
    home = inv.supplier_gstin[:2]
    states = (f"supplier state {home} ({STATES.get(home, 'unknown').title()}), {source} {place} "
              f"({STATES.get(place, 'unknown').title()})")
    if home != place and (cgst or sgst):
        add("error", "cgst_amount", "tax_type_mismatch",
            f"CGST/SGST is charged on an inter-state supply, which needs IGST: {states}")
    elif home == place and igst and not inv.is_sez:
        add("error", "igst_amount", "tax_type_mismatch",
            f"IGST is charged on an intra-state supply, which needs CGST/SGST: {states}. "
            "Supplies to SEZ units are an exception")


def _check_total(inv: Invoice, charges, add) -> None:
    for charge in charges:
        if charge.is_taxable is None:
            add("warning", None, "charge_unclear", f"{charge.label or 'A charge'}: check whether GST "
                "applies. It is treated as added after tax until you choose. Remove it if it is "
                "already in the value of the lines")
        if charge.amount is None:
            add("warning", None, "charge_unclear", f"{charge.label or 'A charge'} has no readable amount")
    round_off = inv.round_off_amount
    if round_off is not None and abs(round_off) > RUPEE:
        add("error", "round_off_amount", "round_off_large",
            f"Math mismatch: a round off of {round_off:.2f} is more than 1 rupee, so another amount "
            "is probably wrong or missing")
    difference = unexplained_difference(inv, charges)
    if difference is None or abs(difference) <= PAISA:
        return
    tax = sum((getattr(inv, f) or ZERO for f in (*TAXES, "cess_amount")), ZERO)
    if inv.reverse_charge and abs(difference - tax) <= PAISA:
        add("error", "reverse_charge", "reverse_charge_total",
            "Marked as reverse charge, but the total includes the tax")
    elif round_off is None and abs(difference) <= RUPEE:
        add("error", "round_off_amount", "round_off_missing",
            f"{difference:.2f} of the total is unexplained. It may be a round off that is not "
            "printed: enter it only if you agree")
    else:
        add("error", "total_amount", "total_mismatch",
            f"The amounts add up to {inv.total_amount - difference:.2f} but the total is "
            f"{inv.total_amount:.2f} (difference {difference:.2f})")


def _check_total_from_lines(inv: Invoice, items, charges, add) -> None:
    """When no taxable value is printed, the lines show whether the total can be right. Nothing is filled in."""
    values = [i.taxable_amount for i in items]
    if inv.taxable_amount is not None or inv.total_amount is None or not values or None in values:
        return
    lines = sum(values) + sum((c.amount or ZERO for c in charges if c.is_taxable), ZERO)
    printed_tax = [t for f in (*TAXES, "cess_amount") if (t := getattr(inv, f)) is not None]
    gst = ZERO
    if not printed_tax and not inv.reverse_charge:  # the GST total was not read either
        gst = sum((i.taxable_amount * (i.tax_rate or ZERO) / 100 for i in items), ZERO).quantize(PAISA)
    gaps = [unexplained_difference(inv, charges, lines) - gst]
    if inv.discount_amount:  # the bill does not show whether the lines are already net of it
        gaps.append(gaps[0] + abs(inv.discount_amount))
    # A line may show a price that includes GST. Then the tax must not be added to it.
    inclusive = [g + gst + (ZERO if inv.reverse_charge else sum(printed_tax, ZERO)) for g in gaps]
    if any(abs(g) <= RUPEE for g in (*gaps, *inclusive)):
        return
    sums = f"{inv.total_amount - gaps[0]:.2f}"
    apart = f"{gaps[0]:.2f}"
    if len(gaps) > 1:
        sums += f", or {inv.total_amount - gaps[1]:.2f} after the discount of {abs(inv.discount_amount):.2f}"
        apart += f" or {gaps[1]:.2f}"
    add("error", "total_amount", "total_mismatch",
        f"No taxable total is printed. The lines ({lines:.2f}) with GST and charges come to {sums}, but the total is "
        f"{inv.total_amount:.2f} (difference {apart})")


def _small_or_large(difference: Decimal) -> str:
    """Sums of rounded lines can be a few paise out, so only larger gaps count as errors."""
    return "error" if abs(difference) > RUPEE else "warning"


def _check_lines(inv: Invoice, items, charges, add) -> None:
    values = [i.taxable_amount for i in items]
    if not values or None in values or inv.taxable_amount is None:
        return
    taxable_charges = sum((c.amount or ZERO for c in charges if c.is_taxable), ZERO)
    expected = sum(values) + taxable_charges - (inv.discount_amount or ZERO)
    difference = inv.taxable_amount - expected
    if abs(difference) > PAISA:
        add(_small_or_large(difference), "taxable_amount", "items_mismatch",
            f"Line items{' plus taxable charges' if taxable_charges else ''}"
            f"{' less discount' if inv.discount_amount else ''} come to {expected:.2f}, "
            f"not {inv.taxable_amount:.2f}")


def _check_rates(inv: Invoice, items, tax_lines, charges, add) -> None:
    rates = {r.tax_rate for r in (*items, *tax_lines, *charges) if r.tax_rate is not None}
    for rate in sorted(rates):
        if rate not in GST_RATES:
            add("warning", None, "rate_unknown", f"{rate:f}% is not a usual GST rate")
        elif rate in (12, 28) and inv.invoice_date and inv.invoice_date >= RATE_CHANGE:
            add("warning", None, "rate_old", f"{rate:.0f}% mostly ended on 22 September 2025. "
                                             "Check that it applies")

    # Without a tax table, taxes printed on the lines are added up instead. They cannot be compared
    # when a charge or an invoice discount also changes the tax.
    lines_only = not tax_lines and not inv.discount_amount and not any(c.is_taxable for c in charges)
    tax_rows = tax_lines or (items if lines_only else ())
    source = "tax table adds" if tax_lines else "line items add"
    for field in (*(("taxable_amount",) if tax_lines else ()), *TAXES, "cess_amount"):
        values = [getattr(line, field) for line in tax_rows]
        header = getattr(inv, field)
        if not any(v is not None for v in values) or (field == "taxable_amount" and None in values):
            continue
        total = sum((v or ZERO for v in values), ZERO)
        difference = total - (header or ZERO)
        if abs(difference) > PAISA:
            add(_small_or_large(difference), field, "tax_table_mismatch",
                f"The {source} up to {total:.2f} for {LABELS[field]}, not {header or ZERO:.2f}")

    # Tax is often rounded on every line before it is added up.
    allowed = max(Decimal("0.05"), PAISA * len(items))
    for line in (*tax_lines, *items):
        taxes = [getattr(line, f) for f in TAXES]
        if line.tax_rate is None or line.taxable_amount is None or not any(t is not None for t in taxes):
            continue
        charged = sum((t or ZERO for t in taxes), ZERO)
        _compare_tax(line.taxable_amount * line.tax_rate / 100, charged, allowed,
                     f"{'Line' if isinstance(line, InvoiceItem) else 'Tax row'} {line.line_number} at {line.tax_rate:f}%", add)
    if tax_lines or inv.taxable_amount is None or inv.reverse_charge:
        return
    if items and all(i.tax_rate is not None for i in items):
        charged = sum((getattr(inv, f) or ZERO for f in TAXES), ZERO)
        if len(rates) == 1:
            expected = inv.taxable_amount * items[0].tax_rate / 100
        elif not charges and not inv.discount_amount and all(i.taxable_amount is not None for i in items):
            expected = sum(i.taxable_amount * i.tax_rate / 100 for i in items)
        else:
            return
        _compare_tax(expected, charged, allowed, "The invoice", add)


def _compare_tax(expected: Decimal, charged: Decimal, allowed: Decimal, what: str, add) -> None:
    difference = charged - expected
    if abs(difference) > allowed:
        add(_small_or_large(difference), None, "tax_rate_mismatch",
            f"{what} should have GST of {expected:.2f} but shows {charged:.2f}")
