import re
import xml.etree.ElementTree as ET
from decimal import Decimal as D

import pytest

import make_tally_sample
from app.models import Client, InvoiceItem, InvoiceTaxLine, TallyParty
from app.services import tally
from make_samples import CLIENT, CUSTOMER, SUPPLIER, invoice_pdf, reverse_charge_pdf
from make_tally_sample import FIRST, build, money


def vouchers(content):
    """[(VOUCHER element, {ledger: amount})], after checking what Tally needs of every voucher."""
    root = ET.fromstring(content)
    assert root.tag == "ENVELOPE" and root.findtext("HEADER/TALLYREQUEST") == "Import Data"
    assert root.findtext("BODY/IMPORTDATA/REQUESTDESC/REPORTNAME") == "Vouchers"
    result = []
    for node in root.findall("BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE/VOUCHER"):
        lines = node.findall("ALLLEDGERENTRIES.LIST")
        amounts = {}
        for line in lines:
            text = line.findtext("AMOUNT")
            assert re.fullmatch(r"-?\d+\.\d{2}", text) and D(text) != 0
            # Debits are negative and "deemed positive"; credits are the opposite.
            assert line.findtext("ISDEEMEDPOSITIVE") == ("Yes" if D(text) < 0 else "No")
            assert line.findtext("LEDGERNAME") not in amounts
            amounts[line.findtext("LEDGERNAME")] = D(text)
        assert sum(amounts.values()) == 0
        party, = [x for x in lines if x.findtext("ISPARTYLEDGER") == "Yes"]
        assert party.findtext("LEDGERNAME") == node.findtext("PARTYLEDGERNAME") == node.findtext("PARTYNAME")
        assert party.findtext("BILLALLOCATIONS.LIST/AMOUNT") == party.findtext("AMOUNT")
        for tag in ("DATE", "EFFECTIVEDATE", "REFERENCEDATE"):
            assert re.fullmatch(r"20\d\d(0[1-9]|1[0-2])([0-2]\d|3[01])", node.findtext(tag))
        assert node.get("VCHTYPE") == node.findtext("VOUCHERTYPENAME") and node.get("REMOTEID")
        result.append((node, amounts))
    return result


def sample():
    return vouchers(make_tally_sample.files()["2-vouchers.xml"])


def test_purchase_with_two_rates_and_negative_round_off():
    node, amounts = sample()[0]
    assert amounts == {'M/s A & B "Super" <Traders>': D("3280.00"), "Purchase @ 5%": D("-2000.35"),
                       "Purchase @ 18%": D("-1000.00"), "Input CGST": D("-140.01"),
                       "Input SGST": D("-140.01"), "Round Off": D("0.37")}
    assert node.get("VCHTYPE") == "Purchase" and node.findtext("DATE") == "20261201"
    assert node.findtext("REFERENCE") == "AB/101" and node.find("VOUCHERNUMBER") is None
    assert node.findtext("PARTYGSTIN") == SUPPLIER and node.findtext("STATENAME") == "Maharashtra"


def test_other_vouchers():
    _, interstate, exempt, sale = sample()
    assert interstate[1] == {"Bengaluru Components": D("11912"), "Purchase @ 18%": D("-10000"),
                             "Input IGST": D("-1800"), "TCS Receivable": D("-11.80"),
                             "Other Charges": D("-100"), "Round Off": D("-0.20")}
    assert exempt[1] == {"Raju Carpentry": D("2150"), "Purchase Exempt": D("-2150")}
    assert exempt[0].find("PARTYGSTIN") is None
    assert sale[1] == {"Garden City Stores": D("-5901"), "Sales @ 18%": D("5000.50"),
                       "Output IGST": D("900.09"), "Round Off": D("0.41")}
    assert sale[0].findtext("VOUCHERNUMBER") == "S-1"
    assert len({node.get("REMOTEID") for node, _ in sample()}) == 4


def test_escaping_and_encoding():
    raw = make_tally_sample.files()["2-vouchers.xml"]
    assert b'M/s A &amp; B "Super" &lt;Traders&gt;' in raw
    rows, lists = build()
    rows[2][0].supplier_name = "राजू ₹ O'Neil"
    plan = tally.plan(rows, lists)
    raw = tally.vouchers_xml(plan.vouchers, {v.party_key: v.party_name for v in plan.vouchers}, "A & Co")
    assert raw.isascii() and raw.startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert "राजू ₹ O'Neil" in vouchers(raw)[2][1]
    assert ET.fromstring(raw).findtext(".//SVCURRENTCOMPANY") == "A & Co"


def one(ledgers=None, items=(), tax_lines=(), **changes):
    """The lines of one 18% purchase of 10,000."""
    rows, _ = build()
    invoice = rows[1][0]
    for name, value in ({"tcs_amount": None, "round_off_amount": None, "igst_amount": None}
                        | money(cgst="900", sgst="900", total="11800") | changes).items():
        setattr(invoice, name, value)
    plan = tally.plan([(invoice, Client(name="C", tally_ledgers=ledgers or {}))], {
        "items": {invoice.id: list(items)}, "tax_lines": {invoice.id: list(tax_lines)}, "charges": {}})
    if plan.skipped:
        return plan.skipped[0][1]
    return {ledger: amount for role, ledger, amount in plan.vouchers[0].lines if role != "party"}


def item(rate, taxable):
    return InvoiceItem(line_number=1, tax_rate=D(rate), taxable_amount=D(taxable))


def test_ledger_names():
    assert one() == {"Purchase @ 18%": 10000, "Input CGST": 900, "Input SGST": 900}
    assert one({"purchase_18": "GST Purchase Local", "input_cgst": "CGST {rate}%"}) == {
        "GST Purchase Local": 10000, "CGST 9%": 900, "Input SGST": 900}
    assert "Purchases A/c" in one({"purchase": "Purchases A/c"})
    assert "Office Furniture" in one(ledger_name="Office Furniture")


def test_split_by_rate():
    mixed = [item("5", "4000"), item("18", "6000")]
    taxes = money(cgst="640", sgst="640", total="11280")
    assert one({"input_sgst": "SGST {rate}%"}, mixed, **taxes) == {
        "Purchase @ 5%": 4000, "Purchase @ 18%": 6000, "Input CGST": 640, "SGST 2.5%": 100, "SGST 9%": 540}
    # A few paise go to the largest rate, so the invoice's own totals never change.
    assert one(items=[item("5", "4000"), item("18", "6000.03")], **taxes)["Purchase @ 18%"] == 6000
    assert "does not add up" in one(items=[item("5", "4000"), item("18", "5000")], **taxes)
    # One ledger for all rates needs no split, so an unclear one does not matter.
    assert one({"purchase": "Purchase"}, [item("5", "4000"), item("18", "5000")], **taxes)["Purchase"] == 10000
    exempt = InvoiceTaxLine(line_number=1, tax_rate=D(0), taxable_amount=D(4000))
    taxed = InvoiceTaxLine(line_number=2, tax_rate=D(18), taxable_amount=D(6000), **money(cgst="540", sgst="540"))
    assert one(tax_lines=[exempt, taxed], **money(cgst="540", sgst="540", total="11080"))["Purchase Exempt"] == 4000


@pytest.mark.parametrize("changes, reason", [
    (money(total="11800.01"), "does not add up"), ({"supplier_name": None}, "supplier name"),
    ({"document_type": "credit_note"}, "credit note"), ({"currency": "USD"}, "USD"),
    (money(cgst="850", sgst="850", total="11700"), "GST rate is not clear")])
def test_left_out_with_a_reason(changes, reason):
    assert reason in one(**changes)


def test_party_matching():
    same = {tally.plain_name(n) for n in (
        "M/s. A & B Traders Pvt. Ltd.", "A and B TRADERS PRIVATE LIMITED", "A&B Traders Pvt Ltd")}
    assert len(same) == 1
    assert tally.party_key("Any", SUPPLIER) == SUPPLIER
    assert tally.party_key("Any", SUPPLIER[:-1] + "0") == "name:any"  # a misread GSTIN is not used
    known = {}
    assert tally.suggest("A & B", SUPPLIER, known) == ("A & B", None)
    assert tally.suggest("M/s A and B", None, known) == ("A & B", "A & B")
    assert tally.suggest("A & B", CUSTOMER, known) == (f"A & B - {CUSTOMER}", "A & B")


def test_masters():
    def party(name, gstin=None):
        return TallyParty(party_name=name, gstin=gstin, ledger_name=name, parent_group="Sundry Creditors")

    root = ET.fromstring(tally.masters_xml(
        [party("A & B", SUPPLIER), party("a & b"), party("Raju")], {"Input CGST": "cgst"}, FIRST))
    assert root.findtext("BODY/IMPORTDATA/REQUESTDESC/REPORTNAME") == "All Masters"
    found = {x.get("NAME"): x for x in root.iter("LEDGER")}
    assert list(found) == ["Input CGST", "A & B", "Raju"]  # the same name is written once
    assert found["Input CGST"].findtext("GSTDUTYHEAD") == "Central Tax"
    assert found["A & B"].findtext("LEDGSTREGDETAILS.LIST/GSTIN") == SUPPLIER
    assert found["A & B"].findtext("LEDGSTREGDETAILS.LIST/APPLICABLEFROM") == "20260401"
    assert found["Raju"].findtext("LEDGSTREGDETAILS.LIST/GSTREGISTRATIONTYPE") == "Unregistered/Consumer"
    # Every ledger that the sample vouchers use is in the sample masters.
    files = make_tally_sample.files()
    created = {x.get("NAME") for x in ET.fromstring(files["1-masters.xml"]).iter("LEDGER")}
    assert {name for _, amounts in vouchers(files["2-vouchers.xml"]) for name in amounts} == created


def test_whole_flow(firm, make_firm):
    client = firm.client(gstin=CLIENT)["id"]
    body = {"format": "tally_xml", "client_id": client}
    url = f"/api/v1/clients/{client}/tally-parties"
    good = firm.invoice(client, invoice_pdf(supplier="M/s A & B <Traders>"))
    reverse = firm.invoice(client, reverse_charge_pdf())
    for invoice in (good, reverse):
        assert firm.decide(invoice, "approved").status_code == 200
    assert firm.admin.post("/api/v1/exports", json={"format": "tally_xml"}).status_code == 400

    check = firm.admin.post("/api/v1/exports/tally/check", json=body).json()
    party, = check["parties"]
    assert check["ready"] == 1 and party["mapped"] is False and party["in_tally"] is None
    assert [s["id"] for s in check["skipped"]] == [reverse["id"]]
    reply = firm.admin.post("/api/v1/exports", json=body)
    assert reply.status_code == 422 and "A & B" in reply.text  # no ledger chosen yet
    assert firm.get(good["id"])["status"] == "approved"

    new = {k: party[k] for k in ("party_name", "gstin", "parent_group")} | {"ledger_name": "A and B", "in_tally": False}
    assert firm.member("staff").put(url, json=[new]).status_code == 403
    assert make_firm().admin.put(url, json=[new]).status_code == 404
    assert firm.admin.put(url, json=[new | {"ledger_name": "Input CGST"}]).status_code == 422
    assert firm.admin.put(url, json=[new]).status_code == 204

    masters = {"client_id": client}
    reply = firm.admin.post("/api/v1/exports/tally/masters", json=masters)
    assert [x.get("NAME") for x in ET.fromstring(reply.content).iter("LEDGER")] == ["A and B"]
    assert firm.admin.post("/api/v1/exports/tally/masters", json=masters).status_code == 404  # only once
    everything = firm.admin.post("/api/v1/exports/tally/masters", json=masters | {"accounting_ledgers": True})
    assert "Purchase @ 18%" in everything.text and "A and B" not in everything.text

    (node, amounts), = vouchers(firm.admin.post("/api/v1/exports", json=body).content)
    assert amounts == {"A and B": 11800, "Purchase @ 18%": -10000, "Input CGST": -900, "Input SGST": -900}
    assert node.get("REMOTEID") == f"invoicepilot-{good['id']}"
    assert firm.get(good["id"])["status"] == "exported"
    assert firm.get(reverse["id"])["status"] == "approved"  # left out, so still waiting
    reply = firm.admin.post("/api/v1/exports", json=body)
    assert reply.status_code == 422 and "reverse charge" in reply.text

    # The next invoice of the same GSTIN uses the same ledger, whatever name is printed.
    firm.decide(firm.invoice(client, invoice_pdf(number="INV-9", supplier="AB TRADER")), "approved")
    party, = firm.admin.post("/api/v1/exports/tally/check", json=body).json()["parties"]
    assert party["mapped"] and party["ledger_name"] == "A and B" and party["in_tally"]
    saved, = firm.admin.get(url).json()
    assert firm.admin.delete(f"{url}/{saved['id']}").status_code == 204
    assert firm.admin.get(url).json() == []
