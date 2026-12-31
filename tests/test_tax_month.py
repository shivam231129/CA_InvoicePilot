import io
import json
from datetime import date
from decimal import Decimal as D

import pytest
from openpyxl import Workbook, load_workbook

from app.services import gstr2b
from make_samples import CLIENT, CUSTOMER, SUPPLIER, invoice_pdf

DAY = date.today().replace(day=1)
PERIOD = f"{DAY:%Y-%m}"
PRINTED = f"{DAY:%d/%m/%Y}"


def row(number, taxable=10000, tax=900, **values):
    return {"inum": number, "dt": f"{DAY:%d-%m-%Y}", "val": taxable + 2 * tax, "txval": taxable, "igst": 0, "cgst": tax,
            "sgst": tax, "cess": 0, "pos": "27", "rev": "N", "itcavl": "Y", "rsn": "", "typ": "R"} | values


def statement(*rows, notes=(), gstin=CLIENT, period=None, wrap=True, **more):
    data = {"gstin": gstin, "rtnprd": period or f"{DAY:%m%Y}", "docdata": {
        "b2b": [{"ctin": SUPPLIER, "trdnm": "SHREE TRADERS", "inv": list(rows)}],
        "cdnr": [{"ctin": SUPPLIER, "trdnm": "SHREE TRADERS", "nt": list(notes)}], **more}}
    return json.dumps({"data": data} if wrap else data).encode()


def excel(rows, sheet="B2B", readme=CLIENT):
    book = Workbook()
    book.active.title = "Read me"
    book.active.append(["GSTIN", readme])
    page = book.create_sheet(sheet)
    for line in (["Goods and Services Tax  - GSTR-2B"], [], ["Taxable inward supplies"], [],
                 ["GSTIN of supplier", "Trade/Legal name", "Invoice details", "", "", "", "Place of supply",
                  "Supply Attract Reverse Charge", "Rate(%)", "Taxable Value (₹)", "Tax Amount", "", "", "",
                  "GSTR-1/IFF/GSTR-5 Period", "GSTR-1/IFF/GSTR-5 Filing Date", "ITC Availability", "Reason"],
                 ["", "", "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", "", "", "", "",
                  "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)", "", "", "", ""], *rows):
        page.append(line)
    amended = book.create_sheet("B2BA")
    amended.append(["GSTIN of supplier"])
    amended.append([SUPPLIER])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def send(firm, client, data, name="2b.json", period=PERIOD, by=None):
    return (by or firm.admin).post("/api/v1/tax/gstr2b", data={"client_id": client["id"], "period": period},
                                   files={"file": (name, data)})


def month(firm, client, period=PERIOD):
    reply = firm.admin.get("/api/v1/tax/month", params={"client_id": client["id"], "period": period})
    assert reply.status_code == 200, reply.text
    return reply.json()


def confirm(firm, invoice, by=None, **values):
    body = {"version": firm.get(invoice["id"])["version"], "itc": "claim", "tds_nature": "goods"} | values
    return (by or firm.admin).put(f"/api/v1/tax/invoices/{invoice['id']}", json=body)


def heads(values):
    return tuple(D(values[h]) for h in ("igst", "cgst", "sgst"))


@pytest.fixture
def setup(firm):
    client = firm.client(gstin=CLIENT, deducts_tds=True, turnover_over_10cr=False)

    def purchase(number, approve=True, **fields):
        invoice = firm.invoice(client["id"], invoice_pdf(number=number, date=PRINTED))
        # The offline reader does not read line items.
        fields = {"items": [{"description": "Office chairs", "hsn_sac": "9401", "taxable_amount": "10000"}]} | fields
        reply = firm.admin.patch(f"/api/v1/invoices/{invoice['id']}", json={"version": invoice["version"], **fields})
        assert reply.status_code == 200, reply.text
        if approve:
            assert firm.decide(invoice, "approved", "ok").status_code == 200
        return invoice
    return firm, client, purchase


def test_gstr3b_credit_adds_up(setup):
    firm, client, purchase = setup
    claimed, part, blocked, hold, open_, smaller = (purchase(n, approve=n != "E/5") for n in ("A/1", "B/2", "C/3", "D/4", "E/5", "F/6"))
    data = statement(row("A-1"), row("B/2"), row("C/3"), row("D/4"), row("E/5"),
                     row("F/6", tax=1000), row("MISSING/7", tax=50), row("LATE/8", tax=70, itcavl="N", rsn="C"),
                     notes=[row(None, taxable=100, tax=9, ntnum="CN/1", typ="C")], b2ba=[{"ctin": SUPPLIER, "inv": [{}, {}]}])
    assert send(firm, client, data).json() == {"rows": 9}
    for invoice, values in ((claimed, {}), (part, {"claim_percent": 60, "note": "40% private use"}),
                            (blocked, {"itc": "blocked", "note": "Gift to staff"}), (hold, {"itc": "hold", "note": "Goods not received"}),
                            (open_, {}), (smaller, {})):
        assert confirm(firm, invoice, **values).status_code == 200
    result = month(firm, client)
    credit = result["credit"]
    # 900 x 5 + 1000 + 50 less the credit note of 9
    assert heads(credit["a5"]) == (0, D(5541), D(5541))
    assert heads(credit["b1"]) == (0, D(360 + 900), D(1260))
    # held: D/4 on hold, E/5 not approved, 100 above the bill in F/6, and the missing bill
    assert heads(credit["b2"]) == (0, D(900 + 900 + 100 + 50), D(1950))
    assert heads(credit["net"]) == (0, D(900 + 540 + 900 - 9), D(2331))
    assert heads(credit["d2"]) == (0, D(70), D(70))
    got = {r["number"]: (r["status"], r["credit"]) for r in result["matching"]}
    assert got["A-1"] == ("matched", "Claimed") and got["B/2"] == ("matched", "60% claimed")
    assert got["C/3"] == ("matched", "Blocked") and got["E/5"][1] == "Held: bill not approved yet"
    assert got["F/6"][0] == "mismatch" and got["MISSING/7"] == ("not_in_books", "Held: not in the books")
    assert got["LATE/8"][1] == "No credit: Filed after the last date to claim"
    assert {"tab": "matching", "text": "B2BA rows in GSTR-2B are not read. Add them by hand", "count": 2} in result["attention"]


def test_a_supplier_that_did_not_report(setup):
    firm, client, purchase = setup
    purchase("A/1"), purchase("Z/9")
    assert [r["status"] for r in month(firm, client)["matching"]] == []  # nothing uploaded yet
    send(firm, client, statement(row("A/1")))
    result = month(firm, client)
    assert {r["number"]: r["status"] for r in result["matching"]} == {"A/1": "matched", "Z/9": "not_in_2b"}
    assert heads(result["credit"]["net"]) == (0, 0, 0)  # nothing is claimed before a person confirms


def test_link_by_hand_survives_a_second_upload(setup, make_firm):
    firm, client, purchase = setup
    invoice, other = purchase("SHREE-0045"), purchase("X/1", taxable_amount="5000", cgst_amount="450", sgst_amount="450")
    send(firm, client, statement(row("45")))
    line = month(firm, client)["matching"][0]
    assert line["status"] == "probable" and line["credit"] == "Held: link it to the bill first"
    link = {"entry_id": line["entry_id"], "invoice_id": invoice["id"]}
    assert make_firm().admin.post("/api/v1/tax/gstr2b/link", json=link).status_code == 404
    assert firm.member("staff").post("/api/v1/tax/gstr2b/link", json=link).status_code == 403
    assert firm.admin.post("/api/v1/tax/gstr2b/link", json=link).status_code == 204
    send(firm, client, statement(row("45"), row("X/1", taxable=5000, tax=450)))
    lines = month(firm, client)["matching"]
    assert [(r["number"], r["status"], r["linked"]) for r in lines] == [("45", "matched", True), ("X/1", "matched", False)]
    taken = {"entry_id": lines[1]["entry_id"], "invoice_id": invoice["id"]}
    assert firm.admin.post("/api/v1/tax/gstr2b/link", json=taken).status_code == 409
    undo = {"entry_id": lines[0]["entry_id"], "invoice_id": None}
    assert firm.admin.post("/api/v1/tax/gstr2b/link", json=undo).status_code == 204
    assert month(firm, client)["matching"][0]["status"] == "probable"


def test_reverse_charge_goes_to_both_sides(setup):
    firm, client, purchase = setup
    invoice = purchase("GTA/1", approve=False, cgst_amount="", sgst_amount="", total_amount="10000", tax_lines=[],
                       items=[{"description": "Transport by lorry", "hsn_sac": "996511", "taxable_amount": "10000"}])
    found = firm.admin.get(f"/api/v1/tax/invoices/{invoice['id']}").json()["suggestion"]
    assert found["rcm"] and D(found["rcm_rate"]) == 5 and found["tds_nature"] == "contractor"
    assert confirm(firm, invoice, rcm=True, tds_nature="contractor").status_code == 422  # no rate
    assert confirm(firm, invoice, rcm=True, rcm_rate=5, tds_nature="contractor").status_code == 200
    assert heads(month(firm, client)["credit"]["a3"]) == (0, 0, 0)  # not approved yet
    assert firm.decide(invoice, "approved", "ok").status_code == 200
    result = month(firm, client)
    assert heads(result["reverse"][0]) == (0, D(250), D(250)) and result["reverse"][0]["confirmed"]
    assert heads(result["credit"]["a3"]) == heads(result["credit"]["net"]) == (0, D(250), D(250))


def test_decisions_need_a_reason_a_role_and_current_figures(setup, make_firm):
    firm, client, purchase = setup
    invoice = purchase("A/1", approve=False)
    assert "Add a note" in confirm(firm, invoice, itc="blocked").json()["error"]["message"]
    assert confirm(firm, invoice, by=firm.member("staff")).status_code == 403
    assert confirm(firm, invoice, by=make_firm().admin).status_code == 404
    assert confirm(firm, invoice, version=99).status_code == 409
    assert confirm(firm, invoice).json()["review"]["itc"] == "claim"
    assert firm.admin.post(f"/api/v1/documents/{invoice['document']['id']}/reread").status_code == 409
    history = firm.get(invoice["id"])["history"]
    assert any(h["action"] == "tax_confirmed" for h in history)
    # A corrected amount makes the decision out of date, so it no longer counts.
    body = {"version": firm.get(invoice["id"])["version"], "taxable_amount": "9000"}
    assert firm.admin.patch(f"/api/v1/invoices/{invoice['id']}", json=body).status_code == 200
    now = firm.admin.get(f"/api/v1/tax/invoices/{invoice['id']}").json()
    assert now["outdated"] and now["review"] is None


def test_accept_only_the_clear_ones(setup, make_firm):
    firm, client, purchase = setup
    clear = purchase("A/1")
    unclear = purchase("B/2", items=[{"description": "Outdoor catering", "hsn_sac": "996334", "taxable_amount": "10000"}])
    body = {"client_id": client["id"], "period": PERIOD, "invoice_ids": [clear["id"], unclear["id"]]}
    assert make_firm().admin.post("/api/v1/tax/accept", json=body).status_code == 404
    assert firm.admin.post("/api/v1/tax/accept", json=body).json() == {"confirmed": 1}
    assert firm.admin.post("/api/v1/tax/accept", json=body).json() == {"confirmed": 0}
    reviews = {r["number"]: r["review"] for r in month(firm, client)["reviews"]}
    assert reviews["A/1"]["itc"] == "claim" and reviews["B/2"] is None


def test_excel_statement_joins_rate_rows(setup):
    firm, client, purchase = setup
    purchase("A/1", taxable_amount="15000", cgst_amount="1025", sgst_amount="1025", total_amount="17050")
    name = f"{DAY:%m%Y}_{CLIENT}_GSTR2B_14012027.xlsx"
    serial = (DAY - date(1899, 12, 30)).days  # Excel stores dates as day numbers
    line = [SUPPLIER, "SHREE TRADERS", "A/1", "Regular", serial, 17050, "Maharashtra", "No"]
    data = excel([[*line, 18, 10000, 0, 900, 900, 0, "", "", "Yes", ""], [*line, 5, 5000, 0, 125, 125, 0, "", "", "Yes", ""]])
    assert send(firm, client, data, name).json() == {"rows": 1}
    result = month(firm, client)
    assert result["matching"][0]["status"] == "matched" and result["statement"]["not_read"] == {"B2BA": 1}
    assert D(result["matching"][0]["value"]) == 15000


@pytest.mark.parametrize("data, word", [
    (b"not json", "JSON or Excel"), (b"{}", "not a GSTR-2B"), (b"PK\x03\x04broken", "damaged"),
    (b"[" * 100_000, "JSON or Excel"),
    (statement(row("A"), gstin=CUSTOMER), "belongs to"), (statement(row("A"), period="012020"), "01-2020"),
    (statement(row("A", txval="abc")), "not a number"), (statement(row("")), "no invoice number"),
    (json.dumps({"docdata": {"b2b": [5]}}).encode(), "layout"),
])
def test_wrong_statements_are_explained(setup, data, word):
    firm, client, _ = setup
    reply = send(firm, client, data)
    assert reply.status_code == 400 and word in reply.json()["error"]["message"]


def test_other_firms_cannot_see_or_upload(setup, make_firm):
    firm, client, _ = setup
    other = make_firm()
    assert send(other, client, statement(row("A"))).status_code == 404
    assert other.admin.get("/api/v1/tax/month", params={"client_id": client["id"], "period": PERIOD}).status_code == 404
    assert other.admin.post("/api/v1/tax/month/export", json={"client_id": client["id"], "period": PERIOD}).status_code == 404


def test_sales_reach_the_right_tables_and_the_papers_match(setup):
    firm, client, purchase = setup
    def sale(number, **fields):
        invoice = firm.invoice(client["id"], invoice_pdf(number=number, date=PRINTED, supplier_gstin=CLIENT, buyer_gstin=SUPPLIER), invoice_type="sales")
        if fields:
            reply = firm.admin.patch(f"/api/v1/invoices/{invoice['id']}", json={"version": invoice["version"], **fields})
            assert reply.status_code == 200, reply.text
        assert firm.decide(invoice, "approved", "ok").status_code == 200
    sale("S/1")
    sale("S/2", buyer_gstin="")
    sale("S/3", document_type="credit_note")
    sale("S/4", buyer_gstin="", taxable_amount="100000", cgst_amount="", sgst_amount="", igst_amount="18000",
         total_amount="118000", place_of_supply="29-Karnataka", tax_lines=[], items=[{"tax_rate": 18, "taxable_amount": "100000", "hsn_sac": "9401"}])
    sale("S/5", document_type="bill_of_supply", cgst_amount="", sgst_amount="", total_amount="10000", tax_lines=[], items=[])
    result = month(firm, client)
    taxed = result["outward"]["taxed"]
    assert D(taxed["taxable"]) == 110000 and heads(taxed) == (D(18000), D(900), D(900))
    assert D(result["outward"]["nil"]["taxable"]) == 10000
    assert [(r["section"], D(r["taxable"])) for r in result["gstr1"]] == [
        ("B2B", 10000), ("Credit and debit notes", -10000), ("B2C large", 100000), ("Nil rated or exempt", 10000), ("B2C small", 10000)]
    assert sum(D(r["taxable"]) for r in result["hsn"]) == 120000
    purchase("A/1", invoice_number="=A/1")
    send(firm, client, statement(row("A/1")))
    reply = firm.admin.post("/api/v1/tax/month/export", json={"client_id": client["id"], "period": PERIOD})
    book = load_workbook(io.BytesIO(reply.content))
    assert book.sheetnames == ["Summary", "GSTR-3B", "GSTR-2B match", "Credit register", "Reverse charge", "TDS", "GSTR-1", "HSN summary"]
    table = {r[0]: r for r in book["GSTR-3B"].iter_rows(min_row=4, values_only=True)}
    assert table["3.1(a)"][2:6] == (110000, 18000, 900, 900) and table["4(A)(5)"][3:6] == (0, 900, 900)
    assert table["4(B)(2)"][4] == 900 and table["4(C)"][4] == 0
    assert book["Credit register"]["C4"].value == "'=A/1"


def test_matching_ignores_another_year_and_uses_each_bill_once():
    from types import SimpleNamespace as NS
    def doc(ident, number, day, value=100, **more):
        return NS(id=ident, supplier_gstin=SUPPLIER, taxable_amount=D(value), igst_amount=D(0), cgst_amount=D(9), sgst_amount=D(9),
                  cess_amount=D(0), linked_invoice_id=None, **more, **({"invoice_number": number, "invoice_date": day, "document_type": "invoice"}
                  if ident < 10 else {"number": number, "document_date": day, "kind": "invoice"}))
    old, new = doc(1, "INV-1", date(2025, 4, 2)), doc(2, "INV-1", date(2026, 4, 2))
    entries = [doc(11, "inv/1", date(2026, 4, 2)), doc(12, "INV1", date(2026, 4, 2))]
    found = gstr2b.match([old, new], entries)
    assert found == {11: (new, True)}
