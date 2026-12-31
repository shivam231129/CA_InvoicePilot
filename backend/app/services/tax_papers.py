"""The Excel working papers of one client's month, from the same figures as the tax page."""

from datetime import date
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from app.services.exports import cell_value, finish
from app.services.tax_rules import HEADS, ZERO

TAX = ["IGST", "CGST", "SGST", "Cess"]
STATUS = {"matched": "Matched", "mismatch": "Different", "probable": "Number differs, link it",
          "not_in_books": "In GSTR-2B, no bill here", "not_in_2b": "Bill here, not in GSTR-2B"}
ITC = {"claim": "Claim", "blocked": "Blocked, section 17(5)", "hold": "Hold", "none": "No credit",
       "reverse": "Reverse / Reduce ITC"}


def _heads(row: dict) -> list:
    return [row[h] for h in HEADS]


def _yes(value) -> str:
    return "Yes" if value else "No"


def build(data: dict, prepared_by: str, today: date) -> bytes:
    book = Workbook()
    book.remove(book.active)
    who = f"{data['client']['name']}  |  GSTIN {data['client']['gstin'] or 'none'}  |  {data['period']:%B %Y}"

    def sheet(name: str, note: str, titles: list[str], rows: list[list]) -> None:
        page = book.create_sheet(name)
        page.append([cell_value(f"{name}  |  {who}")])
        page.append([note])
        page.append(titles)
        for row in rows:
            page.append([cell_value(v) for v in row])

    credit, outward = data["credit"], data["outward"]
    reverse = [r for r in data["reverse"] if r["confirmed"]]
    liability = {h: sum((r[h] for r in reverse), ZERO) for h in HEADS}
    reverse_value = sum((r["rcm_value"] for r in reverse), ZERO)
    sheet("Summary", f"Prepared by {prepared_by} on {today:%d-%m-%Y}. A working paper to check, not a filed return.",
          ["What needs attention", "Count"], [[a["text"], a["count"]] for a in data["attention"]]
          + [["", None]] + [[f"{d['what']} due (monthly filer)", f"{d['date']:%d-%m-%Y}"] for d in data["due"]])
    sheet("GSTR-3B", "Approved bills only. Credit is counted from GSTR-2B and from the confirmed tax decisions. "
          "Not included: credit held earlier and claimed now (4(D)(1)), rules 42 and 43, rule 37, interest, imports of goods, ISD.",
          ["Table", "Details", "Taxable value", *TAX],
          [["3.1(a)", "Outward taxable supplies", outward["taxed"]["taxable"], *_heads(outward["taxed"])],
           ["3.1(b)", "Zero-rated supplies (exports and SEZ)", outward["zero_rated"]["taxable"], *_heads(outward["zero_rated"])],
           ["3.1(c)", "Nil-rated and exempt supplies", outward["nil"]["taxable"], None, None, None, None],
           ["3.1(d)", "Inward supplies on reverse charge, tax paid in cash", reverse_value, *_heads(liability)],
           ["4(A)(3)", "Credit on reverse charge", None, *_heads(credit["a3"])],
           ["4(A)(5)", "All other credit, from GSTR-2B", None, *_heads(credit["a5"])],
           ["4(B)(1)", "Reversed for good: section 17(5) and private use", None, *_heads(credit["b1"])],
           ["4(B)(2)", "Held for now: no bill, not confirmed or marked as hold", None, *_heads(credit["b2"])],
           ["4(C)", "Net credit", None, *_heads(credit["net"])],
           ["4(D)(2)", "Not available as per GSTR-2B", None, *_heads(credit["d2"])]])
    sheet("GSTR-2B match", "Every row of this month's GSTR-2B, then the year's bills that suppliers have not reported. Credit notes are negative.",
          ["Result", "Supplier", "GSTIN", "Document", "Number in GSTR-2B or bill", "Date", "Taxable value", "Tax",
           "Number in our bill", "Differences", "Credit"],
          [[STATUS[r["status"]], r["party"], r["gstin"], r["kind"].replace("_", " "), r["number"], r["date"],
            r["value"], r["tax"], r["invoice"] and r["invoice"]["number"], "; ".join(r["differences"]), r["credit"]]
           for r in data["matching"]])
    rows = []
    for r in data["reviews"]:
        review, s = r["review"], r["suggestion"]
        rows.append([r["party"], r["gstin"], r["number"], r["date"], r["value"], r["tax"],
                     ITC[review["itc"]] if review else "Not confirmed", review["claim_percent"] if review and review["itc"] == "claim" else None,
                     ITC[s["itc"]], "; ".join(s["itc_reasons"]), review and review["note"], r["status"].replace("_", " ")])
    sheet("Credit register", "The decision and the suggestion behind it, bill by bill. Credit notes are negative.",
          ["Supplier", "GSTIN", "Number", "Date", "Taxable value", "GST", "Decision", "Claim %", "Suggestion", "Why",
           "Reviewer's note", "Bill status"], rows)
    sheet("Reverse charge", "Tax is payable in cash with GSTR-3B. Unregistered suppliers need a self-invoice within 30 days.",
          ["Supplier", "GSTIN", "Number", "Date", "Value", "Rate %", *TAX, "Self-invoice", "Confirmed", "Why"],
          [[r["party"], r["gstin"], r["number"], r["date"], r["rcm_value"], r["rate"], *_heads(r),
            _yes(r["self_invoice"]), _yes(r["confirmed"]), r["reason"]] for r in data["reverse"]])
    sheet("TDS", "By bill date. If the money was paid earlier, TDS was due earlier.",
          ["Supplier", "PAN", "Number", "Date", "Nature", "Section", "Deduct on", "Rate %", "TDS", "Year or month so far",
           "Confirmed"],
          [[r["party"], r["pan"], r["number"], r["date"], r["nature"], r["section"], r["tds_value"], r["rate"], r["tds"],
            r["year_total"], _yes(r["confirmed"])] for r in data["tds"]])
    sheet("GSTR-1", "Approved sales only. Credit notes are negative.",
          ["Section", "Buyer", "GSTIN", "Number", "Date", "Document", "Place of supply", "Reverse charge", "Rate %",
           "Taxable value", *TAX, "Invoice total"],
          [[r["section"], r.get("party"), r.get("gstin"), r.get("number"), r.get("date"),
            (r.get("document_type") or "").replace("_", " "), r["place"], _yes(r.get("reverse_charge")), r["rate"],
            r["taxable"], *_heads(r), r.get("total")] for r in data["gstr1"]])
    sheet("HSN summary", "For table 12 of GSTR-1, from the line items or the tax table.",
          ["Buyers", "HSN/SAC", "Description", "Unit", "Quantity", "Rate %", "Taxable value", *TAX],
          [[r["buyers"], r["hsn"], r["description"], r["unit"], r["quantity"], r["rate"], r["taxable"], *_heads(r)]
           for r in data["hsn"]])
    for page in book:
        page["A1"].font = Font(bold=True, size=13)
        page["A2"].font = Font(italic=True, color="555555")
        for row in page.iter_rows(min_row=4):
            for cell in row:
                if isinstance(cell.value, str) and len(cell.value) > 45:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
    return finish(book, header=3)
