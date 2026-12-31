"""Excel and CSV files built from approved invoices. Tally files are in tally.py."""

import csv
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.models import Client, Invoice

COLUMNS = [
    ("Client", None), ("Type", "invoice_type"), ("Document", "document_type"), ("Invoice No", "invoice_number"),
    ("Invoice Date", "invoice_date"), ("IRN", "irn"), ("Supplier", "supplier_name"),
    ("Supplier GSTIN", "supplier_gstin"), ("Supplier PAN", "supplier_pan"), ("Buyer", "buyer_name"), ("Buyer GSTIN", "buyer_gstin"),
    ("Place of Supply", "place_of_supply"), ("Currency", "currency"),
    ("Reverse Charge", "reverse_charge"), ("Discount", "discount_amount"),
    ("Taxable Value", "taxable_amount"), ("CGST", "cgst_amount"), ("SGST", "sgst_amount"),
    ("IGST", "igst_amount"), ("Cess", "cess_amount"), ("Charges After Tax", "charges_after_tax"),
    ("TCS", "tcs_amount"), ("Round Off", "round_off_amount"),
    ("Invoice Total", "total_amount"), ("Ledger", "ledger_name"),
]
ITEM_COLUMNS = [
    ("Line", "line_number"), ("Description", "description"), ("HSN/SAC", "hsn_sac"),
    ("Quantity", "quantity"), ("Unit", "unit"), ("Unit Price", "unit_price"), ("Discount", "discount_amount"), ("GST %", "tax_rate"),
    ("Taxable Value", "taxable_amount"), ("CGST", "cgst_amount"), ("SGST", "sgst_amount"),
    ("IGST", "igst_amount"), ("Cess", "cess_amount"), ("Total", "total_amount"),
]
TAX_COLUMNS = [
    ("HSN/SAC", "hsn_sac"), ("GST %", "tax_rate"), ("Taxable Value", "taxable_amount"),
    ("CGST", "cgst_amount"), ("SGST", "sgst_amount"), ("IGST", "igst_amount"),
    ("Cess", "cess_amount"),
]
CHARGE_COLUMNS = [("Charge", "label"), ("Amount", "amount"), ("GST Applies", "is_taxable"),
                  ("GST %", "tax_rate")]


def _safe(value):
    """Stop spreadsheet apps from running text from an invoice as a formula."""
    if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def cell_value(value):
    return _safe({True: "Yes", False: "No"}[value] if isinstance(value, bool) else value)


def _amounts(invoice: Invoice, attr: str | None, value):
    """Amounts of a credit note are negative, so a column that is added up never counts them as credit."""
    note = invoice.document_type == "credit_note" and (invoice.total_amount or invoice.taxable_amount or 0) > 0
    is_amount = attr and (attr.endswith("amount") or attr == "charges_after_tax")
    return -value if note and is_amount and value is not None else value


def _row(invoice: Invoice, client: Client, charges: list) -> list:
    after_tax = [c.amount for c in charges if not c.is_taxable and c.amount is not None]
    extra = {None: client.name, "charges_after_tax": sum(after_tax) if after_tax else None}
    return [cell_value(_amounts(invoice, attr, extra[attr] if attr in extra else getattr(invoice, attr)))
            for _, attr in COLUMNS]


def to_csv(rows: list[tuple[Invoice, Client]], lists: dict) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow([title for title, _ in COLUMNS])
    writer.writerows(_row(i, c, lists["charges"].get(i.id, [])) for i, c in rows)
    return out.getvalue().encode("utf-8-sig")  # the BOM lets Excel detect UTF-8


def to_xlsx(rows: list[tuple[Invoice, Client]], lists: dict) -> bytes:
    """lists holds items, tax_lines and charges, each as {invoice id: rows}."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Invoices"
    sheet.append([title for title, _ in COLUMNS])
    for invoice, client in rows:
        sheet.append(_row(invoice, client, lists["charges"].get(invoice.id, [])))
    for title, name, columns in (("Line items", "items", ITEM_COLUMNS),
                                 ("Tax rates", "tax_lines", TAX_COLUMNS),
                                 ("Other charges", "charges", CHARGE_COLUMNS)):
        page = book.create_sheet(title)
        page.append(["Client", "Supplier", "Invoice No", *(heading for heading, _ in columns)])
        for invoice, client in rows:
            for row in lists[name].get(invoice.id, []):
                page.append([cell_value(v) for v in (
                    client.name, invoice.supplier_name, invoice.invoice_number,
                    *(_amounts(invoice, attr, getattr(row, attr)) for _, attr in columns))])
    return finish(book)


def finish(book: Workbook, header: int = 1) -> bytes:
    """Style every sheet the same way. `header` is the row with the column titles."""
    for page in book:
        page.freeze_panes = f"A{header + 1}"
        page.auto_filter.ref = f"A{header}:{get_column_letter(page.max_column)}{page.max_row}"
        for cell in page[header]:
            cell.font = Font(bold=True)
        for number, column in enumerate(page.columns, 1):
            width = max(len(str(c.value or "")) for c in column[header - 1:])
            page.column_dimensions[get_column_letter(number)].width = min(max(width + 2, 10), 45)
        for cells in page.iter_rows(min_row=header + 1):
            for cell in cells:
                if isinstance(cell.value, Decimal):
                    cell.number_format = "#,##0.00"
                elif cell.is_date:
                    cell.number_format = "DD-MM-YYYY"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
