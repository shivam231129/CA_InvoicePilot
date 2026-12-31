"""The rules after reading, on the bills of the 20-page test file (Jaipur buyer, December 2026)."""

import csv
import io
from datetime import date
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook

from app.invoice_processing.validation import Issue, validate
from app.models import Client, Invoice, InvoiceItem
from app.services import exports
from app.services.tax_rules import suggest, work_out_tds
from app.utils.gst import normalise_number, suggested_number
from make_samples import CLIENT, invoice_pdf
from test_tax_month import DAY, PERIOD, confirm, heads, month, row, send, setup, statement  # noqa: F401

BUYER, MARWAR = "08AABCS5678K1ZS", "08AABCM4521K1ZI"
TODAY = date(2026, 12, 29)
WHO = Client(gstin=BUYER, deducts_tds=True, turnover_over_10cr=False)
LOST_PAGE = Issue(None, "pages_uncertain", "Check which pages belong to this bill. "
                  "It ends with page 1 of 2. The next page was not found after it", "warning")


def lines(*rows):
    return [InvoiceItem(line_number=n, description=words, hsn_sac=code, taxable_amount=value and D(value),
                        tax_rate=None if rate is None else D(rate)) for n, (words, code, value, rate) in enumerate(rows, 1)]


def bill(number, value, cgst=None, igst=None, total=None, **more):
    amount = lambda v: None if v is None else D(v)  # noqa: E731
    return Invoice(**{
        "invoice_type": "purchase", "document_type": "invoice", "currency": "INR", "invoice_number": number,
        "invoice_date": date(2026, 12, 19), "supplier_name": "Seller", "supplier_gstin": MARWAR, "buyer_name": "Client",
        "buyer_gstin": BUYER, "place_of_supply": "Rajasthan (08)", "reverse_charge": False, "is_sez": False,
        "taxable_amount": amount(value), "cgst_amount": amount(cgst), "sgst_amount": amount(cgst),
        "igst_amount": amount(igst), "total_amount": amount(total)} | more)


def ask(inv, items, *extra, **more):
    return suggest(inv, items, WHO, TODAY, [*validate(inv, WHO, items, today=TODAY), *extra], **more)


HARDWARE = lines(("Cotton Industrial Gloves", "6116", "5400", "5"), ("SS Hex Bolts 12mm (Box)", "7318", "8100", "18"),
                 ("Packing & Freight Charges", "9965", "650", "18"))
CARGO = lines(("Freight: Ahmedabad to Jaipur (LR #4421)", "996511", "12500", None),
              ("Loading & Unloading Hamali", "996719", "1500", None))
LEGAL = lines(("Legal Advisory & Contract Drafting", "998211", "45000", "18"))


def hardware(**more):
    return bill("MHM/26-27/1108", "14150", "922.50", total="15995", supplier_name="MARWAR HARDWARE & MILL STORES", **more)


def cargo(total):
    return bill("GFCM/26-27/902", "14000", total=total, supplier_name="GUJARAT FAST CARGO MOVERS (GTA)",
                supplier_gstin="24AAACG7742M1ZE", reverse_charge=True)


def legal(**more):
    return bill("SVLC/26-27/088", "45000", "4050", total="53100", supplier_name="Sharma & Verma Legal Consultants",
                supplier_gstin="08AADFS8832N1ZK", **more)


# --- 1. credit notes ---
def credit_note(**more):
    return bill("CN/MHM/26-27/014", "2025", "182.25", total="2390", round_off_amount=D("0.50"), document_type="credit_note", **more)


def test_a_credit_note_reverses_credit():
    note = credit_note(extracted_data={"warnings": ["This is a credit note against original invoice MHM/26-27/1108 dated 14-Dec-2026"]})
    s = ask(note, lines(("SS Hex Bolts 12mm (Returned)", "7318", "2025", "18")))
    assert s.itc == "reverse" and not s.sure and s.tds_nature == "none"
    assert s.itc_reasons == ["Supplier credit note: reduce or reverse the ITC claimed on the original invoice MHM/26-27/1108"]
    s = ask(credit_note(), lines(("Bolts", "7318", "2025", "18")))
    assert s.itc == "reverse" and "rule 37" not in " ".join(s.itc_reasons).lower()


def test_credit_note_amounts_are_negative_in_excel_and_csv():
    note, items = credit_note(), lines(("SS Hex Bolts", "7318", "2025", "18"))
    lists = {"items": {note.id: items}, "tax_lines": {}, "charges": {}}
    rows = [(note, Client(name="Client"))]
    sheet = load_workbook(io.BytesIO(exports.to_xlsx(rows, lists)))
    found = dict(zip(*sheet["Invoices"].iter_rows(values_only=True)))
    assert (found["Taxable Value"], found["CGST"], found["SGST"], found["Round Off"], found["Invoice Total"]) == (
        -2025, -182.25, -182.25, -0.5, -2390)
    assert dict(zip(*sheet["Line items"].iter_rows(values_only=True)))["Taxable Value"] == -2025
    found = next(csv.DictReader(io.StringIO(exports.to_csv(rows, lists).decode("utf-8-sig"))))
    assert found["CGST"] == "-182.25"
    note.total_amount = note.taxable_amount = D(-2025)  # printed with a minus: not turned around
    assert dict(zip(*load_workbook(io.BytesIO(exports.to_xlsx(rows, lists)))["Invoices"].iter_rows(values_only=True)))["Taxable Value"] == -2025


def test_a_credit_note_never_adds_credit(setup):  # noqa: F811
    firm, client, purchase = setup
    invoice, note = purchase("A/1"), purchase("CN/1", document_type="credit_note", taxable_amount="1000",
                                              cgst_amount="90", sgst_amount="90", total_amount="1180", tax_lines=[])
    assert "cannot be claimed" in confirm(firm, note, tds_nature="none").json()["error"]["message"]
    assert "only for credit notes" in confirm(firm, invoice, itc="reverse", note="x").json()["error"]["message"]
    assert confirm(firm, invoice).status_code == 200
    reply = confirm(firm, note, itc="reverse", tds_nature="none")
    assert reply.status_code == 200 and reply.json()["review"]["itc"] == "reverse"
    send(firm, client, statement(row("A/1"), notes=[row(None, taxable=1000, tax=90, ntnum="CN/1", typ="C")]))
    result = month(firm, client)
    assert heads(result["credit"]["net"]) == (0, D(810), D(810))
    assert {r["number"]: D(r["tax"]) for r in result["reviews"]} == {"A/1": 1800, "CN/1": -180}
    assert {r["number"]: D(r["tax"]) for r in result["matching"]} == {"A/1": 1800, "CN/1": -180}
    reply = firm.admin.post("/api/v1/tax/month/export", json={"client_id": client["id"], "period": PERIOD})
    register = {r[2]: r for r in load_workbook(io.BytesIO(reply.content))["Credit register"].iter_rows(min_row=4, values_only=True)}
    assert register["CN/1"][5:7] == (-180, "Reverse / Reduce ITC") and register["A/1"][5:7] == (1800, "Claim")


def test_a_reverse_charge_credit_note_takes_back_tax_and_credit(setup):  # noqa: F811
    firm, client, purchase = setup
    note = purchase("CN/2", document_type="credit_note", reverse_charge=True, cgst_amount="", sgst_amount="", tax_lines=[],
                    total_amount="10000", items=[{"description": "Transport by lorry", "hsn_sac": "996511", "taxable_amount": "10000"}])
    assert confirm(firm, note, itc="reverse", tds_nature="none", rcm=True, rcm_rate=5).status_code == 200
    credit = month(firm, client)["credit"]
    assert heads(credit["a3"]) == heads(credit["net"]) == (0, D(-250), D(-250))


# --- 2. what the bill is for TDS ---
def test_small_freight_line_does_not_make_goods_a_transport_bill():
    s = ask(hardware(), HARDWARE)
    assert (s.itc, s.tds_nature, s.rcm) == ("claim", "goods", False)
    assert not any("transport" in r.lower() for r in s.tds_reasons)


def test_a_goods_transporter_stays_transport():
    s = ask(cargo("14000"), CARGO)
    assert (s.tds_nature, s.rcm, s.rcm_rate, s.itc) == ("contractor", True, 5, "claim")
    assert "Looks like transport" in s.tds_reasons and "in cash" in s.itc_reasons[0]


@pytest.mark.parametrize("rows, nature", [
    ([("Freight charges", "9965", "5100", "5"), ("Bolts", "7318", "4900", "18")], "contractor"),  # 51%
    ([("Freight charges", "9965", "5000", "5"), ("Bolts", "7318", "5000", "18")], "goods"),       # 50%
    ([("Air conditioner", "8415", "30000", "18"), ("Installation charges", "998739", "2500", "18")], "goods"),
    ([("Cartons", "4819", "9000", "18"), ("Labour and handling", None, "500", "18")], "goods"),
    ([("AC repairs and maintenance", "998717", "20000", "18"), ("Gas pipe", "7411", "3000", "18")], "contractor"),
    ([("Consultancy", "998311", "20000", "18"), ("Freight charges", "9965", "500", "18")], "professional"),
    ([("Consultancy", "998311", "500", "18"), ("Printing", "998912", "500", "18")], "none"),     # neither leads
])
def test_the_largest_part_of_the_value_decides(rows, nature):
    s = ask(bill("X/1", str(sum(D(r[2]) for r in rows)), "0"), lines(*rows))
    assert s.tds_nature == nature


def test_freight_on_a_composition_bill_is_no_reverse_charge():
    goods = lines(("Cartons", "4819", "9000", "0"), ("Freight charges", "9965", "500", "0"))
    s = ask(bill("P/1", "9500", total="9500", document_type="bill_of_supply"), goods)
    assert (s.rcm, s.itc) == (False, "none")


# --- 3. input credit, in a fixed order ---
MONITORS = lines(("Dell 24-inch IPS Monitor", "8528", "22000", "18"), ("Logitech Wireless KB & Mouse", "8471", "6400", "18"),
                 ("Cat6 Patch Cable 5m", "8544", "2500", "18"))
CARTONS = lines(("Corrugated 5-Ply Cartons (Large)", "4819", "8400", "0"), ("BOPP Packing Tape 2-inch", "3919", "1900", "0"))
SERVICE = lines(("Engine Oil & Filter Kit (Spare Parts)", "8708", "4500", "28"), ("Periodic Service Labour Charges", "998729", "3000", "18"))
DINNER = lines(("Paneer Tikka Masala", None, "760", None), ("Dal Tadka", None, "970", None))


def flag(text):
    return {"extracted_data": {"details": {"compliance_indicators": {"blocked_itc_category": text}}}}


def kota(**more):
    return bill("KMAS/26-27/6610", "7500", "900", total="9300", supplier_name="Kota Motors Authorised Service",
                supplier_gstin="08AABCK8820D1ZP", **more)


def dinner(**more):
    return bill("BBSK/8841", "1730", "43.25", total="1816", round_off_amount=D("-0.50"), document_type="retail_receipt", buyer_gstin=None,
                supplier_name="BAPU BAZAAR SPICE KITCHEN", supplier_gstin="08AAFCB9981L1ZX", **more)


def test_a_missing_page_holds_the_credit():
    page_one = bill("JTS/26-27/0419", None, supplier_gstin="08AABCJ1234F1Z9")
    for extra in ((LOST_PAGE,), ()):  # also when only page 1 was uploaded
        s = ask(page_one, MONITORS, *extra)
        assert (s.itc, s.itc_reasons) == ("hold", ["Incomplete invoice — missing page(s); hold ITC until full bill is received"])
    s = ask(bill("X", "30900", total="36462"), MONITORS)  # the lines show 18%, the tax box is blank
    assert s.itc == "hold" and "No GST was charged" not in " ".join(s.itc_reasons)
    assert ask(hardware(), HARDWARE, LOST_PAGE).itc == "hold"


@pytest.mark.parametrize("inv, items, start", [
    (bill("TSP/26-27/1903", "12000", igst="2160", total="14160", supplier_gstin="08AADCT5521Q1ZV"),
     lines(("Printed Letterheads & Envelopes", "4911", "12000", "18")), "IGST charged on intra-state supply — hold ITC until supplier reissues"),
    (bill("X", "12000", "1080", total="14160", supplier_gstin="27AAACS9910R1ZO"),
     lines(("Angles", "7216", "12000", "18")), "CGST/SGST charged on inter-state supply — hold ITC"),
    (bill("X", "12000", "1080", total="14160", supplier_gstin="08AABCJ1234F1Z9"),
     lines(("Monitor", "8528", "12000", "18")), "Supplier GSTIN fails the GSTIN check digit"),
    (cargo("14150"), CARGO, "The amounts add up to 14000.00 but the total is 14150.00 (difference 150.00)"),
])
def test_an_open_error_holds_the_credit(inv, items, start):
    s = ask(inv, items)
    assert s.itc == "hold" and s.itc_reasons[0].startswith(start) and not s.sure


def test_a_missing_round_off_of_paise_does_not_hold():
    assert ask(bill("X", "100", "9", total="118.40"), lines(("Bolts", "7318", "100", "18"))).itc == "claim"


def test_blocked_credit_from_the_codes_or_from_the_reader():
    s = ask(kota(), SERVICE)
    assert s.itc == "blocked" and "17(5)" in s.itc_reasons[0] and "CA may override" in s.itc_reasons[0]
    labour = lines(("Periodic Service Labour Charges", "998729", "7500", "24"))
    assert ask(kota(**flag("Possible Section 17(5)(ab) block")), labour).itc == "blocked"
    assert ask(kota(**flag("Not applicable")), labour).itc == "claim"
    s = ask(dinner(**flag("Sec 17(5) blocked ITC, as printed on bill")), DINNER)
    assert s.itc == "blocked" and "17(5)" in s.itc_reasons[0]
    assert ask(dinner(), DINNER).itc == "hold"  # nothing says food: the missing buyer GSTIN holds it
    truck = lines(("Truck brake drum", "8708", "7500", "24"))
    assert ask(kota(), truck).itc == "claim"  # section 17(5) is about cars, not goods vehicles


@pytest.mark.parametrize("inv, items, word", [
    (bill("PCPB/26-27/512", "10300", total="10300", document_type="bill_of_supply", supplier_gstin="08AACFP3312E1ZQ"), CARTONS, "composition dealer"),
    (bill("CM-412", None, total="3150", document_type="unregistered_bill", supplier_gstin=None),
     lines(("Office Tea & Milk Supply (Dec 1-15)", None, "2700", "0"), ("Biscuits & Snacks Pack", None, "450", "0")), "Unregistered seller"),
])
def test_no_credit_without_gst(inv, items, word):
    s = ask(inv, items)
    assert s.itc == "none" and word in s.itc_reasons[0]


def test_the_earlier_rule_wins():
    igst = {"cgst_amount": None, "sgst_amount": None, "igst_amount": D(1800)}
    assert ask(credit_note(), HARDWARE, duplicate=True).itc == "hold"            # 1 before 2
    assert ask(credit_note(**igst), HARDWARE, LOST_PAGE).itc == "reverse"        # 2 before 4 and 5
    both = ask(kota(**igst), SERVICE, LOST_PAGE)
    assert both.itc_reasons[0].startswith("Incomplete")                          # 4 before 5
    assert ask(kota(**igst), SERVICE).itc_reasons[0].startswith("IGST charged")  # 5 before 6
    assert ask(kota(buyer_gstin=None), SERVICE).itc == "blocked"                 # 6 before 7
    assert "rule 36" in ask(bill("X", "100", "9", total="118", buyer_gstin=None),
                            lines(("Bolts", "7318", "100", "18"))).itc_reasons[0]


# --- 4. possible duplicates and the TDS total ---
def test_a_possible_duplicate_is_left_out_of_the_tds_total():
    def both(duplicate):
        rows = [(inv, ask(inv, LEGAL, duplicate=d), None) for inv, d in ((legal(), False), (legal(), duplicate))]
        work_out_tds(rows, WHO)
        return [s for _, s, _ in rows]
    first, copy = both(True)
    assert (first.year_total, first.tds_value, first.itc) == (45000, None, "claim")
    assert (copy.year_total, copy.tds_value, copy.tds_excluded, copy.itc) == (0, None, True, "hold")
    assert copy.tds_reasons == ["Excluded from TDS total while flagged as a possible duplicate"]
    assert copy.itc_reasons == ["Possible duplicate — confirm or reject before claiming ITC"]
    first, second = both(False)
    assert (second.year_total, second.tds_value, second.tds_rate, second.tds_value * second.tds_rate / 100) == (90000, 90000, 10, 9000)


@pytest.mark.parametrize("value, words, code, nature, due", [
    ("45000", "Legal advisory", "998211", "professional", D(90000)), ("14150", "SS Hex Bolts", "7318", "goods", None)])
def test_deciding_on_the_duplicate_changes_the_total(firm, value, words, code, nature, due):
    client = firm.client(gstin=CLIENT, deducts_tds=True, turnover_over_10cr=False)
    tax = str(D(value) * 9 / 100)
    fields = {"taxable_amount": value, "cgst_amount": tax, "sgst_amount": tax, "total_amount": str(D(value) + 2 * D(tax)),
              "tax_lines": [], "items": [{"description": words, "hsn_sac": code, "taxable_amount": value, "tax_rate": 18}]}

    def add(note):
        invoice = firm.invoice(client["id"], invoice_pdf(number="SVLC/26-27/088", date=f"{DAY:%d/%m/%Y}", **note))
        reply = firm.admin.patch(f"/api/v1/invoices/{invoice['id']}", json={"version": invoice["version"], **fields})
        assert reply.status_code == 200, reply.text
        return invoice

    def tax_of(invoice):
        s = firm.admin.get(f"/api/v1/tax/invoices/{invoice['id']}").json()["suggestion"]
        return s["itc"], s["tds_nature"], D(s["year_total"]), s["tds_value"] and D(s["tds_value"]), s["tds_excluded"]

    first, copy = add({}), add({"buyer_gstin": CLIENT})
    # A change to the first bill finds the pair again, the other way round. It is still the first bill.
    current = firm.get(first["id"])
    assert firm.admin.patch(f"/api/v1/invoices/{first['id']}", json={"version": current["version"], "place_of_supply": "27"}).status_code == 200
    [match] = firm.get(copy["id"])["duplicate_matches"]

    def decide(status):
        assert firm.admin.post(f"/api/v1/duplicates/{match['id']}", json={"status": status}).status_code == 204

    for status in (None, "confirmed"):
        if status:
            decide(status)
        assert tax_of(first) == ("claim", nature, D(value), None, False)
        assert tax_of(copy) == ("hold", nature, 0, None, True)
        assert month(firm, client)["tds"] == []
    decide("dismissed")  # "Not a duplicate"
    assert tax_of(first) == ("claim", nature, D(value), None, False)
    assert tax_of(copy) == ("claim", nature, 2 * D(value), due, False)
    assert [(r["number"], D(r["tds"])) for r in month(firm, client)["tds"]] == ([("SVLC/26-27/088", 9000)] if due else [])
    decide("open")
    assert firm.decide(first, "rejected", "Wrong copy").status_code == 200
    assert tax_of(copy) == ("claim", nature, D(value), None, False)  # the only one left


# --- 5. misread letters in the invoice number ---
@pytest.mark.parametrize("number, better", [
    ("CCl/26-27/88210", "CCI/26-27/88210"), ("lNV/001", "INV/001"), ("BlLL-12", "BILL-12"), ("INV/26-27/8821O", "INV/26-27/88210"),
    ("1NV/26-27/5", "INV/26-27/5"), ("INV0ICE-7", "INVOICE-7"), ("B1LL/9", "BILL/9"),
    *((n, None) for n in ("inv/26-27/001", "bill-12", "Bill/12", "REC/26-27/0774", "CCI/26-27/88210", "sl/12", "Alpha/7", "SHREE-0045",
                          "PO/12", "H1FY/22", "B2B/001", "A1/77", "101", "0", "O/12", "PCP/RENT/DEC-26/04", "JTS/26-27/0419", "S01E")),
])
def test_letters_that_look_like_digits(number, better):
    assert suggested_number(number) == better
    inv = bill(number, "100")
    found = [i for i in validate(inv, WHO) if i.code == "number_misread"]
    assert inv.invoice_number == number and len(found) == bool(better)
    if better:
        assert found[0].severity == "warning"


def test_the_words_of_the_warning_and_matching_numbers():
    [found] = [i for i in validate(bill("CCl/26-27/88210", "100"), WHO) if i.code == "number_misread"]
    assert found.message == ("Possible I/l misread in invoice number 'CCl/26-27/88210' (suggested: 'CCI/26-27/88210') "
                             "— verify against PDF before GSTR-2B matching.")
    assert normalise_number("  cci / 26-27 /\t88210 ") == normalise_number("CCI/26-27/88210") == "CCI262788210"
