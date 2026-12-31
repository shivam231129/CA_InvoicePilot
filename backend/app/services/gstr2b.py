"""Read a GSTR-2B file from the GST portal and match it with the purchases on record."""

import io
import json
import re
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

from app.models import Gstr2bEntry, Invoice
from app.services.tax_rules import HEADS, total_tax
from app.utils.gst import GSTIN_SEARCH_RE, financial_year, gstin_problem, normalise_number

MAX_ROWS = 50_000
MAX_UNZIPPED = 300 * 1024 * 1024
TOLERANCE = Decimal(1)
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december")
SECTIONS = {"b2b": "inv", "cdnr": "nt"}


class BadStatement(ValueError):
    """The message is safe to show to the user."""


def _money(value) -> Decimal:
    if value in (None, "", "-"):
        return Decimal(0)
    try:
        number = Decimal(str(value).replace(",", "").replace("₹", "").strip())
        if not number.is_finite() or abs(number) >= Decimal("1e15"):
            raise InvalidOperation
        return number.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise BadStatement(f"The amount {str(value)[:30]!r} is not a number") from exc


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 30_000 < value < 80_000:  # an Excel day number
        return date(1899, 12, 30) + timedelta(days=int(value))
    for pattern in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(str(value or "").strip(), pattern).date()
        except ValueError:
            pass
    return None


def _yes(value) -> bool:
    return str(value or "").strip().upper() in ("Y", "YES")


def _text(value, limit: int) -> str | None:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").replace("\0", "").split())[:limit] or None


def _entry(gstin, name, kind, number, day, total, amounts, available, reason, reverse) -> dict:
    gstin = str(gstin or "").strip().upper()
    if gstin_problem(gstin):
        raise BadStatement(f"{gstin[:20] or 'A blank cell'} is not a valid supplier GSTIN")
    number = _text(number, 64)
    if not number:
        raise BadStatement(f"A row of {gstin} has no invoice number")
    return {"supplier_gstin": gstin, "supplier_name": _text(name, 200), "kind": kind, "number": number,
            "document_date": _date(day), "total_amount": _money(total),
            **{f"{k}_amount": v for k, v in amounts.items()},
            "itc_available": available, "reason": _text(reason, 300), "reverse_charge": _yes(reverse)}


def read(data: bytes, filename: str, period: date, client_gstin: str) -> tuple[list[dict], dict[str, int]]:
    """(rows, {part of the statement that was not read: number of rows})."""
    if data[:4] == b"PK\x03\x04":
        entries, not_read, gstins, months = _read_excel(data)
        if name := re.match(r"(\d{2})(\d{4})_", filename):
            months.add((int(name[2]), int(name[1])))
    else:
        entries, not_read, gstins, months = _read_json(data)
    if gstins and client_gstin not in gstins:
        raise BadStatement(f"This GSTR-2B belongs to {sorted(gstins)[0]}, not to this client ({client_gstin})")
    if months and (period.year, period.month) not in months:
        year, month = sorted(months)[0]
        raise BadStatement(f"This GSTR-2B is for {month:02d}-{year}, not {period:%m-%Y}")
    if len(entries) > MAX_ROWS:
        raise BadStatement(f"The file has more than {MAX_ROWS:,} rows")
    return entries, not_read


def _read_json(data: bytes):
    try:
        root = json.loads(data.decode("utf-8-sig"), parse_float=Decimal)
    except (ValueError, RecursionError) as exc:
        raise BadStatement("Choose the GSTR-2B file from the GST portal, as JSON or Excel") from exc
    # The portal and the filing services wrap the same statement in up to three "data" objects.
    for _ in range(4):
        if isinstance(root, dict) and "docdata" not in root and isinstance(root.get("data"), dict):
            root = root["data"]
    documents = root.get("docdata") if isinstance(root, dict) else None
    if not isinstance(documents, dict):
        raise BadStatement("This JSON file is not a GSTR-2B: the part with the invoices is missing")
    entries, not_read = [], {}
    try:
        for section, content in documents.items():
            if section not in SECTIONS:
                rows = sum(max(1, len(g.get("inv") or g.get("nt") or g.get("boe") or g.get("doclist") or [1]))
                           for g in content if isinstance(g, dict)) if isinstance(content, list) else 1
                if content:
                    not_read[section.upper()] = rows
                continue
            for group in content:
                for row in group.get(SECTIONS[section]) or []:
                    parts = row.get("items") or [row]
                    amounts = {"taxable": sum((_money(p.get("txval")) for p in parts), Decimal(0))}
                    for head, old in zip(HEADS, ("iamt", "camt", "samt", "csamt"), strict=True):
                        amounts[head] = sum((_money(p.get(head, p.get(old))) for p in parts), Decimal(0))
                    kind = "invoice"
                    if section == "cdnr":
                        kind = "debit_note" if str(row.get("typ", row.get("ntty"))).upper() == "D" else "credit_note"
                    entries.append(_entry(
                        group.get("ctin"), group.get("trdnm"), kind, row.get("inum") or row.get("ntnum") or row.get("nt_num"),
                        row.get("dt", row.get("idt", row.get("ntdt"))), row.get("val"), amounts, _yes(row.get("itcavl", "Y")),
                        REASONS.get(row.get("rsn"), row.get("rsn")), row.get("rev", row.get("rchrg"))))
    except (AttributeError, TypeError) as exc:
        raise BadStatement("The GSTR-2B JSON file has an unexpected layout. Try the Excel file") from exc
    period = str(root.get("rtnprd") or "")
    months = {(int(period[2:]), int(period[:2]))} if re.fullmatch(r"\d{6}", period) else set()
    return entries, not_read, {root["gstin"]} if root.get("gstin") else set(), months


REASONS = {"P": "Place of supply and supplier are in one state, the recipient in another",
           "C": "Filed after the last date to claim"}
COLUMNS = {
    "gstin": ("gstin of supplier",), "name": ("trade/legal name",), "number": ("invoice number", "note number"),
    "day": ("invoice date", "note date"), "type": ("note type",), "total": ("invoice value", "note value"),
    "reverse": ("supply attract reverse",), "taxable": ("taxable value",), "igst": ("integrated tax",),
    "cgst": ("central tax",), "sgst": ("state/ut tax",), "cess": ("cess",),
    "available": ("itc availability",), "reason": ("reason",),
}


def _read_excel(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(f.file_size for f in archive.infolist()) > MAX_UNZIPPED:
                raise BadStatement("The Excel file is too large")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except BadStatement:
        raise
    except Exception as exc:
        raise BadStatement("The Excel file is damaged and cannot be opened") from exc
    entries, not_read, gstins, months, found = [], {}, set(), set(), False
    try:
        for sheet in book.worksheets:
            sheet.reset_dimensions()
            name = re.sub(r"[^a-z0-9]", "", sheet.title.casefold())
            if name == "readme":
                for row in sheet.iter_rows(max_row=30, values_only=True):
                    line = " ".join(str(c) for c in row if c is not None)
                    gstins |= {g for g in GSTIN_SEARCH_RE.findall(line) if not gstin_problem(g)}
            elif name in ("b2b", "b2bcdnr", "cdnr"):
                found = True
                entries += _sheet_rows(sheet, "cdnr" in name)
            elif re.fullmatch(r"b2ba|(?:b2b)?cdnra|isda?|impg\w*|ecoa?", name):
                if rows := _count_rows(sheet):
                    not_read[sheet.title.strip()] = rows
    except BadStatement:
        raise
    except Exception as exc:
        raise BadStatement("The Excel file has an unexpected layout. Try the JSON file") from exc
    finally:
        book.close()
    if not found:
        raise BadStatement("The Excel file has no B2B sheet. Download GSTR-2B again from the GST portal")
    return entries, not_read, gstins, months


def _count_rows(sheet) -> int:
    return sum(any(GSTIN_SEARCH_RE.fullmatch(str(c or "").strip()) for c in row)
               for row in sheet.iter_rows(max_row=MAX_ROWS, values_only=True))


def _clean(value) -> str:
    return " ".join(str(value or "").casefold().split())


def _sheet_rows(sheet, notes: bool) -> list[dict]:
    rows = sheet.iter_rows(max_row=MAX_ROWS + 20, values_only=True)
    top = next((r for r in rows if any(_clean(c).startswith("gstin of supplier") for c in r)), None)
    if top is None:
        raise BadStatement(f"The {sheet.title} sheet has no GSTIN column")
    below = next(rows, ())
    below += ("",) * (len(top) - len(below))
    top += ("",) * (len(below) - len(top))
    heads = [_clean(b) or _clean(t) for t, b in zip(top, below, strict=True)]
    at = {key: next((n for n, h in enumerate(heads) if h.startswith(starts)), None)
          for key, starts in COLUMNS.items()}
    if missing := [COLUMNS[k][0] for k in ("gstin", "number", "taxable", "igst", "cgst", "sgst") if at[k] is None]:
        raise BadStatement(f"The {sheet.title} sheet has no column for {', '.join(missing)}")
    merged: dict = {}  # one line per GST rate in the file, one entry per invoice here
    for row in rows:
        cell = {k: row[n] if n is not None and n < len(row) else None for k, n in at.items()}
        if not cell["gstin"] or not GSTIN_SEARCH_RE.fullmatch(str(cell["gstin"]).strip().upper()):
            continue
        amounts = {k: _money(cell[k]) for k in ("taxable", *HEADS)}
        kind = "invoice"
        if notes:
            kind = "debit_note" if _clean(cell["type"]).startswith("d") else "credit_note"
        entry = _entry(cell["gstin"], cell["name"], kind, cell["number"], cell["day"], cell["total"], amounts,
                       at["available"] is None or _yes(cell["available"]), cell["reason"], cell["reverse"])
        key = entry["supplier_gstin"], kind, entry["number"], entry["document_date"]
        if key in merged:
            for k in amounts:
                merged[key][f"{k}_amount"] += amounts[k]
        else:
            merged[key] = entry
    return list(merged.values())


# --- matching ---
def kind_of(inv: Invoice) -> str:
    return inv.document_type if inv.document_type in ("credit_note", "debit_note") else "invoice"


def expected(inv: Invoice) -> bool:
    """Whether the supplier should have reported this purchase, so that it reaches GSTR-2B."""
    return bool(inv.supplier_gstin and (total_tax(inv) or inv.reverse_charge))


def differences(inv: Invoice, entry: Gstr2bEntry) -> list[str]:
    result = []
    for name, label in (("taxable", "Taxable value"), ("igst", "IGST"), ("cgst", "CGST"), ("sgst", "SGST"),
                        ("cess", "Cess")):
        books, filed = getattr(inv, f"{name}_amount") or Decimal(0), getattr(entry, f"{name}_amount")
        if abs(books - filed) > TOLERANCE:
            result.append(f"{label}: ₹{books:,.2f} in the bill, ₹{filed:,.2f} in GSTR-2B")
    if inv.invoice_date and entry.document_date and inv.invoice_date != entry.document_date:
        result.append(f"Date: {inv.invoice_date:%d-%m-%Y} in the bill, {entry.document_date:%d-%m-%Y} in GSTR-2B")
    return result


def _gap(inv: Invoice, entry: Gstr2bEntry) -> Decimal:
    return sum((abs((getattr(inv, f"{h}_amount") or Decimal(0)) - getattr(entry, f"{h}_amount"))
                for h in ("taxable", *HEADS)), Decimal(0))


def _same_year(inv: Invoice, entry: Gstr2bEntry) -> bool:
    return not (inv.invoice_date and entry.document_date) or (
        financial_year(inv.invoice_date) == financial_year(entry.document_date))


def match(invoices: list[Invoice], entries: list[Gstr2bEntry]) -> dict:
    """{entry id: (invoice, sure)}. Each invoice is used once.

    sure is False when only the amounts agree and the number differs: a person must link those.
    """
    result, used, by_id = {}, set(), {i.id: i for i in invoices}
    for entry in entries:
        if entry.linked_invoice_id in by_id:
            result[entry.id] = by_id[entry.linked_invoice_id], True
            used.add(entry.linked_invoice_id)
    groups: dict = {}
    by_supplier: dict = {}
    for inv in invoices:
        if inv.id not in used and inv.supplier_gstin:
            groups.setdefault((inv.supplier_gstin, kind_of(inv), normalise_number(inv.invoice_number)), []).append(inv)
            by_supplier.setdefault((inv.supplier_gstin, kind_of(inv)), []).append(inv)
    for entry in entries:
        if entry.id in result:
            continue
        key = entry.supplier_gstin, entry.kind, normalise_number(entry.number)
        choices = [i for i in groups.get(key, []) if i.id not in used and _same_year(i, entry)]
        if choices and key[2]:
            best = min(choices, key=lambda i: _gap(i, entry))
            result[entry.id] = best, True
            used.add(best.id)
    for entry in entries:
        if entry.id in result:
            continue
        near = [i for i in by_supplier.get((entry.supplier_gstin, entry.kind), [])
                if i.id not in used and _same_year(i, entry) and _gap(i, entry) <= TOLERANCE]
        if len(near) == 1:
            result[entry.id] = near[0], False
            used.add(near[0].id)
    return result
