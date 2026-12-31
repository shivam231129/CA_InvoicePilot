"""One client's tax work: the figures behind the tax page and the working papers."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.tenant import firm_select
from app.models import (
    Client, Document, DuplicateMatch, Gstr2bEntry, Gstr2bImport, Invoice, InvoiceCharge, InvoiceItem, InvoiceTaxLine,
    PageGroup, TaxReview, ValidationIssue)
from app.services import gstr2b
from app.services.tally import ExportProblem, tax_by_rate, taxable_by_rate
from app.services.tax_rules import (
    HEADS, NATURES, ZERO, Suggestion, before_tax, credit_deadline, paise, suggest, supplier_key, supplier_pan,
    tax_of, tds_section, total_tax, work_out_tds)
from app.utils.gst import STATES, financial_year, state_code

DONE = ("approved", "exported")
BASIS = ("document_type", "invoice_date", "supplier_name", "supplier_gstin", "supplier_pan", "buyer_gstin", "place_of_supply",
         "currency", "reverse_charge", "taxable_amount", "igst_amount", "cgst_amount", "sgst_amount",
         "cess_amount", "total_amount")
LARGE_B2C = 100_000  # inter-state sale to an unregistered buyer, listed bill by bill in GSTR-1


def basis_of(inv: Invoice) -> dict:
    return {f: None if getattr(inv, f) is None else str(getattr(inv, f)) for f in BASIS}


def month_after(period: date) -> date:
    return (period + timedelta(days=32)).replace(day=1)


@dataclass
class Books:
    client: Client
    today: date
    purchases: list[Invoice]
    items: dict
    reviews: dict[uuid.UUID, TaxReview]  # only those that still fit the invoice
    outdated: set[uuid.UUID]
    suggestions: dict[uuid.UUID, Suggestion]
    imports: dict[uuid.UUID, Gstr2bImport]
    entries: list[Gstr2bEntry]
    matches: dict  # {entry id: (invoice, sure)}
    copies: set[uuid.UUID]  # possible duplicates of an earlier bill


def _by_invoice(db: Session, model, firm_id: uuid.UUID, invoices: list[Invoice]) -> dict:
    rows = defaultdict(list)
    for row in db.scalars(firm_select(model, firm_id).where(model.invoice_id.in_([i.id for i in invoices]))
                          .order_by(model.line_number)):
        rows[row.invoice_id].append(row)
    return rows


def _copies(db: Session, firm_id: uuid.UUID, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The later bill of every pair that may be the same and that nobody has called "not a duplicate".

    The first bill keeps its place. When one of the two is rejected, the other one counts.
    """
    pairs = db.execute(select(DuplicateMatch.invoice_id, DuplicateMatch.matched_invoice_id).where(
        DuplicateMatch.firm_id == firm_id, DuplicateMatch.status != "dismissed",
        or_(DuplicateMatch.invoice_id.in_(ids), DuplicateMatch.matched_invoice_id.in_(ids)))).all()
    # Approved bills come first, then the order of the uploads and of the bills inside one file.
    place = {key: tuple(order) for key, *order in db.execute(
        select(Invoice.id, Invoice.status.not_in(DONE), Document.created_at, func.coalesce(PageGroup.position, 0),
               Invoice.created_at, Invoice.id)
        .join(Document, Document.id == Invoice.document_id).outerjoin(PageGroup, PageGroup.id == Invoice.page_group_id)
        .where(Invoice.firm_id == firm_id, Invoice.status != "rejected", Invoice.id.in_({i for p in pairs for i in p})))}
    return {max(pair, key=place.get) for pair in pairs if all(i in place for i in pair)}


def load(db: Session, client: Client, day: date, today: date) -> Books:
    """Purchases of the financial year of `day` and the year before it, with everything known about them."""
    since, until = date(financial_year(day) - 1, 4, 1), date(financial_year(day) + 1, 4, 1)
    purchases = list(db.scalars(firm_select(Invoice, client.firm_id).where(
        Invoice.client_id == client.id, Invoice.invoice_type == "purchase", Invoice.status != "rejected",
        or_(Invoice.invoice_date.is_(None),
            (Invoice.invoice_date >= since) & (Invoice.invoice_date < until)))
        .order_by(Invoice.invoice_date, Invoice.created_at, Invoice.id)))
    items = _by_invoice(db, InvoiceItem, client.firm_id, purchases)
    saved = {r.invoice_id: r for r in db.scalars(firm_select(TaxReview, client.firm_id).where(
        TaxReview.invoice_id.in_([i.id for i in purchases])))}
    outdated = {i.id for i in purchases if i.id in saved and saved[i.id].basis != basis_of(i)}
    reviews = {k: v for k, v in saved.items() if k not in outdated}
    copies = _copies(db, client.firm_id, [i.id for i in purchases])
    issues = defaultdict(list)
    for issue in db.scalars(firm_select(ValidationIssue, client.firm_id).where(
            ValidationIssue.invoice_id.in_([i.id for i in purchases])).order_by(ValidationIssue.code, ValidationIssue.message)):
        issues[issue.invoice_id].append(issue)
    suggestions = {i.id: suggest(i, items[i.id], client, today, issues[i.id], i.id in copies) for i in purchases}
    suppliers = defaultdict(list)
    for inv in purchases:
        if inv.invoice_date:
            suppliers[financial_year(inv.invoice_date), supplier_key(inv)].append(
                (inv, suggestions[inv.id], reviews.get(inv.id)))
    for bills in suppliers.values():
        work_out_tds(bills, client)
    imports = {i.id: i for i in db.scalars(firm_select(Gstr2bImport, client.firm_id).where(
        Gstr2bImport.client_id == client.id, Gstr2bImport.period >= since))}
    entries = sorted(db.scalars(firm_select(Gstr2bEntry, client.firm_id).where(
        Gstr2bEntry.import_id.in_(imports))),
        key=lambda e: (imports[e.import_id].period, e.supplier_gstin, e.number, str(e.id)))
    return Books(client, today, purchases, items, reviews, outdated, suggestions, imports, entries,
                 gstr2b.match(sorted(purchases, key=lambda i: i.id in copies), entries), copies)


# --- one invoice ---
def suggestion_out(s: Suggestion) -> dict:
    return {"itc": s.itc, "itc_reasons": s.itc_reasons, "rcm": s.rcm, "rcm_rate": s.rcm_rate,
            "rcm_interstate": s.rcm_interstate, "rcm_reasons": s.rcm_reasons, "tds_nature": s.tds_nature,
            "tds_reasons": s.tds_reasons, "tds_rate": s.tds_rate, "tds_value": s.tds_value,
            "year_total": s.year_total, "tds_excluded": s.tds_excluded, "sure": s.sure}


def review_out(r: TaxReview, inv: Invoice) -> dict:
    # Credit notes confirmed as "claim" before "reverse" existed always reduced the credit.
    return {"itc": "reverse" if r.itc == "claim" and inv.document_type == "credit_note" else r.itc, "claim_percent": r.claim_percent, "rcm": r.rcm_rate is not None,
            "rcm_rate": r.rcm_rate, "rcm_value": r.rcm_value, "rcm_interstate": r.rcm_interstate,
            "tds_nature": r.tds_nature, "tds_rate": r.tds_rate, "tds_value": r.tds_value, "note": r.note}


def invoice_tax(books: Books, inv: Invoice) -> dict:
    review = books.reviews.get(inv.id)
    return {
        "suggestion": suggestion_out(books.suggestions[inv.id]),
        "review": review_out(review, inv) if review else None,
        "outdated": inv.id in books.outdated,
        "value": before_tax(inv), "tax": total_tax(inv), "gstr2b": _filed(books, inv),
    }


def _filed(books: Books, inv: Invoice) -> dict:
    for entry in books.entries:
        found, sure = books.matches.get(entry.id, (None, False))
        if found is inv:
            gaps = gstr2b.differences(inv, entry)
            return {"status": "probable" if not sure else "mismatch" if gaps else "matched",
                    "period": books.imports[entry.import_id].period, "differences": gaps}
    if not gstr2b.expected(inv):
        return {"status": "not_expected"}
    if inv.invoice_date and any(i.period == inv.invoice_date.replace(day=1) for i in books.imports.values()):
        return {"status": "not_in_2b"}
    return {"status": "not_checked"}


# --- one month ---
def _brief(inv: Invoice) -> dict:
    return {"id": inv.id, "number": inv.invoice_number, "date": inv.invoice_date, "party": inv.supplier_name,
            "gstin": inv.supplier_gstin, "value": _signed(inv.document_type, before_tax(inv)),
            "tax": _signed(inv.document_type, total_tax(inv)), "status": inv.status,
            "document_type": inv.document_type, "currency": inv.currency}


def _sign(kind: str) -> int:
    return -1 if kind == "credit_note" else 1


def _signed(kind: str, value: Decimal) -> Decimal:
    """A credit note is negative in every list, also when the bill prints it with a minus."""
    return -abs(value) if kind == "credit_note" else value


def _add(total: dict, amounts: dict, factor=1) -> None:
    for head in HEADS:
        total[head] += amounts[head] * factor


def month(db: Session, client: Client, period: date, today: date) -> dict:
    books = load(db, client, period, today)
    end = month_after(period)
    dated = [i for i in books.purchases if i.invoice_date and period <= i.invoice_date < end]
    ours = [e for e in books.entries if books.imports[e.import_id].period == period]
    statement = next((i for i in books.imports.values() if i.period == period), None)

    credit = {k: dict.fromkeys(HEADS, ZERO) for k in ("a3", "a5", "b1", "b2", "net", "d2")}
    matching = _reconcile(books, ours, period, end, credit)
    reverse = _reverse_charge(books, dated, credit)
    for head in HEADS:
        credit["net"][head] = credit["a3"][head] + credit["a5"][head] - credit["b1"][head] - credit["b2"][head]
    tds = _tds(books, dated)
    outward, gstr1, hsn, problems, open_sales = _sales(db, client, period, end)

    seen = {i.id for i in dated}
    listed = dated + [inv for e in ours if (inv := books.matches.get(e.id, (None,))[0]) and inv.id not in seen]
    reviews = [_brief(i) | {
        "suggestion": suggestion_out(books.suggestions[i.id]), "outdated": i.id in books.outdated,
        "review": review_out(books.reviews[i.id], i) if i.id in books.reviews else None} for i in listed]
    result = {
        "client": {"id": client.id, "name": client.name, "gstin": client.gstin,
                   "deducts_tds": client.deducts_tds, "turnover_over_10cr": client.turnover_over_10cr},
        "period": period,
        "statement": statement and {"id": statement.id, "filename": statement.filename,
                                    "uploaded_at": statement.created_at, "rows": len(ours),
                                    "not_read": statement.not_read},
        "due": _due_dates(end), "credit": credit, "outward": outward, "matching": matching,
        "reverse": reverse, "tds": tds, "reviews": reviews, "gstr1": gstr1, "hsn": hsn}
    result["attention"] = _attention(books, result, listed, open_sales, problems)
    return result


def _due_dates(end: date) -> list[dict]:
    return [{"what": "TDS payment", "date": end.replace(day=30 if end.month == 4 else 7)},
            {"what": "GSTR-1", "date": end.replace(day=11)},
            {"what": "GSTR-3B", "date": end.replace(day=20)}]


def _reconcile(books: Books, ours: list[Gstr2bEntry], period: date, end: date, credit: dict) -> list[dict]:
    rows = []
    for entry in ours:
        inv, sure = books.matches.get(entry.id, (None, False))
        gaps = gstr2b.differences(inv, entry) if inv else []
        status = ("not_in_books" if not inv else "probable" if not sure else "mismatch" if gaps else "matched")
        tax = {h: tax_of(entry, h) for h in HEADS}
        sign = _sign(entry.kind)
        note = _credit_of(books, entry, inv if sure else None, tax, sign, credit)
        if status == "probable" and note == "Held: not in the books":
            note = "Held: link it to the bill first"
        rows.append({
            "entry_id": entry.id, "status": status, "kind": entry.kind, "party": entry.supplier_name,
            "gstin": entry.supplier_gstin, "number": entry.number, "date": entry.document_date,
            "value": _signed(entry.kind, entry.taxable_amount), "tax": _signed(entry.kind, sum(tax.values(), ZERO)), "differences": gaps, "credit": note,
            "linked": entry.linked_invoice_id is not None, "invoice": _brief(inv) if inv else None})
    checked = {i.period for i in books.imports.values()}
    matched = {inv.id for inv, _ in books.matches.values()}
    year = date(financial_year(period), 4, 1)
    for inv in books.purchases:
        if (inv.invoice_date and year <= inv.invoice_date < end and inv.id not in matched
                and gstr2b.expected(inv) and period in checked and inv.invoice_date.replace(day=1) in checked):
            rows.append({
                "entry_id": None, "status": "not_in_2b", "kind": gstr2b.kind_of(inv), "party": inv.supplier_name,
                "gstin": inv.supplier_gstin, "number": inv.invoice_number, "date": inv.invoice_date,
                "value": _signed(inv.document_type, before_tax(inv)),
                "tax": _signed(inv.document_type, total_tax(inv)), "differences": [], "linked": False,
                "credit": f"Ask the supplier to report it. Last date to claim: {credit_deadline(inv.invoice_date):%d-%m-%Y}",
                "invoice": _brief(inv)})
    return rows


def _credit_of(books: Books, entry: Gstr2bEntry, inv: Invoice | None, tax: dict, sign: int, credit: dict) -> str:
    """Put one GSTR-2B row in table 4 of GSTR-3B, and say where it went."""
    if not entry.itc_available:
        _add(credit["d2"], tax, sign)
        return "No credit: " + (entry.reason or "GSTR-2B says it is not available")
    if entry.reverse_charge:
        return "Reverse charge: see that list"
    _add(credit["a5"], tax, sign)
    review = books.reviews.get(inv.id) if inv else None
    if sign < 0:
        if review and review.itc in ("blocked", "none"):
            _add(credit["b1"], tax, -1)
        return "Reduces the credit"
    if not (review and inv.status in DONE) or review.itc == "hold":
        _add(credit["b2"], tax)
        return ("Held: not in the books" if not inv else "Held: marked as hold" if review and review.itc == "hold"
                else "Held: bill not approved yet" if review else "Held: tax not confirmed yet")
    # Credit is limited to the smaller of the bill and GSTR-2B, head by head.
    allowed = {h: min(tax[h], tax_of(inv, h)) for h in HEADS}
    share = review.claim_percent / 100 if review.itc == "claim" else ZERO
    lost = {h: allowed[h] - paise(allowed[h] * share) for h in HEADS}
    _add(credit["b1"], lost)
    _add(credit["b2"], {h: tax[h] - allowed[h] for h in HEADS})
    return "Blocked" if not share else "Claimed" if share == 1 else f"{review.claim_percent.normalize():f}% claimed"


def _reverse_charge(books: Books, dated: list[Invoice], credit: dict) -> list[dict]:
    rows = []
    for inv in dated:
        review, s = books.reviews.get(inv.id), books.suggestions[inv.id]
        if not (review.rcm_rate is not None if review else s.rcm):
            continue
        rate = review.rcm_rate if review else s.rcm_rate
        value = review.rcm_value if review and review.rcm_value is not None else before_tax(inv)
        between = review.rcm_interstate if review else s.rcm_interstate
        sign = _sign(inv.document_type)
        full, half = paise(value * (rate or 0) / 100), paise(value * (rate or 0) / 200)
        tax = dict.fromkeys(HEADS, ZERO) | ({"igst": full} if between else {"cgst": half, "sgst": half})
        confirmed = bool(review) and inv.status in DONE
        if confirmed:
            _add(credit["a3"], tax, sign)
            # A credit note takes back both the tax and the credit.
            share = (review.claim_percent / 100 if review.itc == "claim"
                     else Decimal(1) if review.itc == "reverse" and sign < 0 else ZERO)
            rest = {h: tax[h] - paise(tax[h] * share) for h in HEADS}
            _add(credit["b2" if review.itc == "hold" else "b1"], rest, sign)
        rows.append(_brief(inv) | {
            "confirmed": confirmed, "rate": rate, "rcm_value": value * sign, **{h: tax[h] * sign for h in HEADS},
            "self_invoice": not inv.supplier_gstin,
            "reason": "; ".join(s.rcm_reasons) or "Marked by the reviewer"})
    return rows


def _tds(books: Books, dated: list[Invoice]) -> list[dict]:
    rows = []
    for inv in dated:
        review, s = books.reviews.get(inv.id), books.suggestions[inv.id]
        source = review or s
        if inv.id in books.copies or source.tds_nature == "none" or not source.tds_value:
            continue
        rows.append(_brief(inv) | {
            "confirmed": bool(review) and inv.status in DONE, "pan": supplier_pan(inv),
            "nature": NATURES[source.tds_nature].label, "section": tds_section(source.tds_nature, inv.invoice_date),
            "tds_value": source.tds_value, "rate": source.tds_rate,
            "tds": paise(source.tds_value * source.tds_rate / 100), "year_total": s.year_total})
    return rows


def _sales(db: Session, client: Client, period: date, end: date):
    """(table 3.1, GSTR-1 lines, HSN summary, problems, sales not approved yet)."""
    sales = list(db.scalars(firm_select(Invoice, client.firm_id).where(
        Invoice.client_id == client.id, Invoice.invoice_type == "sales", Invoice.status != "rejected",
        Invoice.invoice_date >= period, Invoice.invoice_date < end).order_by(Invoice.invoice_date, Invoice.id)))
    ready = [i for i in sales if i.status in DONE]
    lists = [_by_invoice(db, m, client.firm_id, ready) for m in (InvoiceItem, InvoiceTaxLine, InvoiceCharge)]
    table = {k: {"taxable": ZERO, **dict.fromkeys(HEADS, ZERO)} for k in ("taxed", "zero_rated", "nil")}
    lines, small, hsn, problems = [], {}, {}, []
    for inv in ready:
        items, taxes, charges = (rows[inv.id] for rows in lists)
        name = inv.invoice_number or "No number"
        if inv.currency != "INR" or inv.taxable_amount is None:
            problems.append((inv, f"{name}: " + ("foreign currency" if inv.currency != "INR" else "no taxable value")
                             + ", so it is left out of GSTR-1 and GSTR-3B"))
            continue
        try:
            rates = taxable_by_rate(inv, items, taxes, charges)
            split = {h: tax_by_rate(inv, h, rates, taxes) if tax_of(inv, h) else {} for h in ("igst", "cgst", "sgst")}
        except ExportProblem as exc:
            problems.append((inv, f"{name}: {exc}. It is shown in GSTR-1 without a rate"))
            rates, split = {None: inv.taxable_amount}, {h: {None: tax_of(inv, h)} for h in ("igst", "cgst", "sgst")}
        sign, home = _sign(inv.document_type), (client.gstin or "")[:2]
        place = state_code(inv.place_of_supply) or (inv.buyer_gstin or "")[:2] or home
        between, zero = bool(tax_of(inv, "igst")) or place != home, inv.is_sez or place == "96"
        cess = tax_of(inv, "cess")  # put on the first rate, because bills do not split it
        for rate, value in rates.items():
            tax = {h: split[h].get(rate, ZERO) for h in split} | {"cess": cess}
            cess = ZERO
            row = {"taxable": value * sign, **{h: tax[h] * sign for h in HEADS}}
            nil = rate == 0 and not zero
            if not inv.reverse_charge:
                part = table["zero_rated" if zero else "nil" if nil else "taxed"]
                for k, v in row.items():
                    part[k] += v
            note = inv.document_type in ("credit_note", "debit_note")
            section = ("Nil rated or exempt" if nil else "Exports" if place == "96" else "SEZ" if inv.is_sez
                       else ("Credit and debit notes" if note else "B2B") if inv.buyer_gstin
                       else "B2C large" if between and (inv.total_amount or ZERO) > LARGE_B2C else "B2C small")
            state = f"{place}-{STATES[place].title()}" if place in STATES else ""
            if section == "B2C small":
                total = small.setdefault((state, rate), {"section": section, "place": state, "rate": rate,
                                                         "taxable": ZERO, **dict.fromkeys(HEADS, ZERO)})
                for k, v in row.items():
                    total[k] += v
            else:
                lines.append({"section": section, "id": inv.id, "number": inv.invoice_number, "date": inv.invoice_date,
                              "party": inv.buyer_name, "gstin": inv.buyer_gstin, "document_type": inv.document_type,
                              "place": state, "total": (inv.total_amount or ZERO) * sign, "rate": rate,
                              "reverse_charge": inv.reverse_charge, **row})
        _hsn(inv, items, taxes, sign, between, hsn)
    order = ("B2B", "SEZ", "Exports", "Credit and debit notes", "B2C large", "Nil rated or exempt")
    lines.sort(key=lambda r: order.index(r["section"]))
    return table, lines + list(small.values()), sorted(hsn.values(), key=lambda r: (r["buyers"], r["hsn"])), problems, [
        i for i in sales if i.status not in DONE]


def _hsn(inv: Invoice, items, taxes, sign: int, between: bool, hsn: dict) -> None:
    rows = [(t.hsn_sac, t.tax_rate, t.taxable_amount, None, t) for t in taxes] if any(t.hsn_sac for t in taxes) else [
        (i.hsn_sac, i.tax_rate, i.taxable_amount, i, i) for i in items]
    known = sum((v or ZERO for _, _, v, _, _ in rows), ZERO)
    if gap := inv.taxable_amount - known:  # a discount, freight or lines without a value
        rows.append((None, None, gap, None, None))
    for code, rate, value, item, source in rows:
        value = value or ZERO
        unit = (item.unit or "").upper() if item else ""
        buyers = "B2B" if inv.buyer_gstin else "B2C"
        total = hsn.setdefault((buyers, code, rate, unit), {
            "buyers": buyers, "hsn": code or "Not given", "description": item.description if item else None, "unit": unit,
            "rate": rate, "quantity": ZERO, "taxable": ZERO, **dict.fromkeys(HEADS, ZERO)})
        tax = {h: getattr(source, f"{h}_amount", None) for h in HEADS}
        if all(v is None for v in tax.values()) and rate and total_tax(inv):
            tax |= {"igst": paise(value * rate / 100)} if between else {
                h: paise(value * rate / 200) for h in ("cgst", "sgst")}
        total["quantity"] += ((item.quantity if item else None) or ZERO) * sign
        total["taxable"] += value * sign
        for head in HEADS:
            total[head] += (tax[head] or ZERO) * sign


def _attention(books: Books, result: dict, listed: list[Invoice], open_sales: list, problems: list) -> list[dict]:
    client, rows = books.client, []

    def add(tab: str, text: str, count: int = 1) -> None:
        if count:
            rows.append({"tab": tab, "text": text, "count": count})

    if not client.gstin:
        add("settings", "This client has no GSTIN, so GST credit and matching do not work")
    if client.deducts_tds is None:
        add("settings", "Say on the client whether it must deduct TDS")
    if not result["statement"]:
        add("matching", "Upload this month's GSTR-2B. Without it no supplier credit can be counted")
    else:
        for part, count in result["statement"]["not_read"].items():
            add("matching", f"{part} rows in GSTR-2B are not read. Add them by hand", count)
    waiting = [i for i in listed if i.status not in DONE] + open_sales
    add("review", "Bills not approved yet, so they are left out of the figures", len(waiting))
    add("tax", "Purchases whose tax is not confirmed", sum(not r["review"] for r in result["reviews"]))
    add("tax", "Purchases corrected after the tax was confirmed. Confirm again",
        sum(r["outdated"] for r in result["reviews"]))
    statuses = [r["status"] for r in result["matching"]]
    add("matching", "Bills with a different amount or date in GSTR-2B", statuses.count("mismatch"))
    add("matching", "Bills with the same amount but another number. Link them if they are the same", statuses.count("probable"))
    add("matching", "Rows in GSTR-2B with no bill here. Ask the client for the bill", statuses.count("not_in_books"))
    add("matching", "Bills not reported by the supplier. Follow up", statuses.count("not_in_2b"))
    soon = [r for r in result["matching"] if r["status"] == "not_in_2b" and r["kind"] != "credit_note"
            and r["date"] and 0 <= (credit_deadline(r["date"]) - books.today).days <= 60]
    add("matching", f"Credit of ₹{sum((r['tax'] for r in soon), ZERO):,.2f} is lost if suppliers do not report within 60 days", len(soon))
    add("reverse", "Bills that need a self-invoice", sum(r["self_invoice"] for r in result["reverse"]))
    add("review", "Purchases without a date, so they are in no month",
        sum(i.invoice_date is None for i in books.purchases))
    for _, text in problems:
        add("sales", text)
    return rows
