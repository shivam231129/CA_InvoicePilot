"""Mistakes found when the tax rules were reviewed the way a CA would: law, codes and words."""

from datetime import date
from decimal import Decimal as D

import pytest

from app.models import Client
from app.services.tax_rules import before_tax, suggest, work_out_tds
from test_rule_layer import LOST_PAGE, TODAY, WHO, ask, bill, lines
from test_tax_month import setup  # noqa: F401

OWNER = Client(gstin="08ABCPS5678K1Z5", deducts_tds=True, turnover_over_10cr=False)  # P: a proprietor


def one(words, code, value="10000", rate="18"):
    return lines((words, code, value, rate))


def full(value="10000", **more):
    """A bill that adds up, with 18% CGST and SGST."""
    tax = D(value) * 9 / 100
    return bill("X/1", value, str(tax), total=str(D(value) + 2 * tax), **more)


def untaxed(value="10000", **more):
    return bill("X/1", value, total=value, **more)


# --- codes that cannot be right ---
@pytest.mark.parametrize("code", ["97212", "972", None, "997212", "99721", "9972"])
def test_rent_with_a_misread_code_is_still_rent(code):
    inv, items = full("55000"), one("Commercial Office Rent - Dec 2026 (Suit", code, "55000")
    s = ask(inv, items)
    work_out_tds([(inv, s, None)], WHO)
    assert (s.tds_nature, s.tds_value, s.tds_rate) == ("rent_property", 55000, 10)


def test_a_proper_goods_code_still_beats_the_words():
    assert ask(full(), one("Rent receipt books", "4820")).tds_nature == "goods"


def test_a_service_without_a_code_is_not_hidden_by_a_small_coded_part():
    s = ask(full(), lines(("AC repairs and maintenance", None, "9000", "18"), ("Filter", "8415", "1000", "18")))
    assert s.tds_nature == "contractor"


# --- the seller has no GSTIN ---
def test_gst_charged_without_a_gstin_says_so():
    inv = bill("SRW-77", "1800", total="2124", supplier_gstin=None, buyer_gstin=None, supplier_name="Sharma Repair Works")
    items = one("Printer servicing and parts", "9987", "1800")
    s = ask(inv, items)
    assert s.itc == "hold" and "no GSTIN" in s.itc_reasons[0] and "₹324.00" in s.itc_reasons[0]
    assert "Incomplete" not in " ".join(s.itc_reasons)
    assert ask(inv, items, LOST_PAGE).itc_reasons[0].startswith("Incomplete")  # the GSTIN may be on that page
    inv.extracted_data = {"printed": {"supplier_gstin": "08??"}}  # printed, but not readable
    assert "no GSTIN" not in ask(inv, items).itc_reasons[0]


def test_the_same_on_a_saved_bill(setup):  # noqa: F811
    firm, _, purchase = setup
    invoice = purchase("SRW-77", approve=False, supplier_gstin="", cgst_amount="", sgst_amount="", taxable_amount="1800", total_amount="2124",
                       tax_lines=[], items=[{"description": "Printer servicing", "hsn_sac": "9987", "taxable_amount": "1800", "tax_rate": 18}])
    found = firm.admin.get(f"/api/v1/tax/invoices/{invoice['id']}").json()["suggestion"]
    assert found["itc"] == "hold" and "no GSTIN" in found["itc_reasons"][0]


# --- travel ---
@pytest.mark.parametrize("words, code", [("Air ticket Jaipur-Mumbai", "996425"), ("Rail ticket", "996421"), ("Air ticket", "9964")])
def test_tickets_for_business_travel(words, code):
    s = ask(full(), one(words, code))
    assert (s.itc, s.tds_nature) == ("claim", "none")
    assert not ask(untaxed(), one(words, code)).rcm


def test_a_taxi_is_still_blocked():
    assert ask(full(), one("Taxi service", "996412")).itc == "blocked"
    assert ask(full(), one("Monthly vehicle", "996601")).itc == "blocked"


# --- what kind of payment it is ---
@pytest.mark.parametrize("words, code, nature", [
    ("Generator rent for December", None, "rent_machinery"), ("Rent of laptops", None, "rent_machinery"),
    ("Monthly charges", "997315", "rent_machinery"), ("Monthly charges", "9973", "rent_machinery"),
    ("Furniture rent", None, "rent_property"), ("Monthly charges", "997323", "rent_property"),
    ("Car rent with driver", None, "contractor"),
    ("Accounting software licence", "997331", "professional"), ("Royalty", None, "professional"),
    ("Logistics park warehouse, December", "997212", "rent_property"),  # the code is surer than the word
    ("Property management", "997221", "contractor"), ("Sale of land", "997223", "commission"),
    ("Document parcel", "996812", "contractor"), ("Courier charges", None, "contractor"),
    ("Paneer Tikka", "996331", "none"), ("Outdoor catering", "996334", "contractor"),
    ("Director sitting fees", "998311", "director"),
])
def test_the_kind_of_payment(words, code, nature):
    assert ask(full(), one(words, code)).tds_nature == nature


def test_it_support_says_that_two_rates_are_possible():
    assert "2%" in " ".join(ask(full(), one("IT support", "998313")).tds_reasons)
    assert "2%" not in " ".join(ask(full(), one("Legal advice", "998211")).tds_reasons)


# --- reverse charge ---
@pytest.mark.parametrize("words, code, rate", [
    ("Shop rent", None, 18), ("Shop rent", "97212", 18), ("Generator rent", None, None), ("Scaffolding rent", "997319", None),
    ("Property management", "997221", None),
])
def test_rent_from_an_unregistered_owner(words, code, rate):
    s = ask(untaxed(supplier_gstin=None), one(words, code, rate=None))
    assert (s.rcm, s.rcm_rate) == (bool(rate), rate)


@pytest.mark.parametrize("words, code", [("Car hire", "996601"), ("Directors sitting fees", None), ("Sponsorship of event", "998397")])
def test_reverse_charge_that_only_a_company_or_firm_pays(words, code):
    inv, items = untaxed(supplier_pan="ABCPS1234D"), one(words, code, rate=None)
    assert ask(inv, items).rcm
    assert not suggest(inv, items, OWNER, TODAY).rcm
    inv.reverse_charge = True  # printed on the bill: a person has to look
    assert suggest(inv, items, OWNER, TODAY).rcm


def test_a_proprietor_still_pays_on_transport_and_legal_fees():
    for words, code in (("Transport by lorry", "996511"), ("Advocate fees", "998211")):
        assert suggest(untaxed(), one(words, code, rate=None), OWNER, TODAY).rcm


def test_the_last_date_does_not_run_from_an_unregistered_sellers_bill():
    old = {"invoice_date": date(2025, 3, 31)}
    s = ask(untaxed(supplier_gstin=None, **old), one("Shop rent", "997212", rate=None))
    assert s.itc == "claim" and "self-invoice" in s.itc_reasons[0]
    assert ask(untaxed(**old), one("Transport by lorry", "996511", rate=None)).itc == "none"


# --- blocked credit on a part of a bill ---
def test_a_small_blocked_line_does_not_block_the_whole_bill():
    s = ask(full("100000"), lines(("Consultancy", "998311", "95000", "18"), ("Working lunch", "996331", "5000", "18")))
    assert s.itc == "hold" and not s.sure
    assert "₹5,000.00 of ₹100,000.00" in s.itc_reasons[0] and "95%" in s.itc_reasons[0] and "17(5)" in s.itc_reasons[0]


def test_a_mostly_blocked_bill_is_blocked_and_names_the_rest():
    s = ask(full(), lines(("Catering", "996334", "9000", "18"), ("Printing", "998912", "1000", "18")))
    assert s.itc == "blocked" and "₹1,000.00" in s.itc_reasons[0]


def test_labour_on_a_car_bill_is_part_of_the_repair():
    s = ask(full(), lines(("Oil filter", "8708", "2000", "18"), ("Periodic service labour", "998729", "8000", "18")))
    assert s.itc == "blocked" and "other lines" not in s.itc_reasons[0]


def test_lines_without_a_code_follow_the_restaurants_name():
    s = ask(full(supplier_name="Spice Restaurant"), lines(("Dal", None, "9000", "18"), ("Lunch thali", None, "1000", "18")))
    assert s.itc == "blocked"


# --- the value when no taxable value is printed ---
def test_the_value_without_a_printed_taxable_value():
    inv = bill("X", None, igst="180", total="1181.30", tcs_amount=D("1.18"), round_off_amount=D("0.12"))
    assert before_tax(inv) == 1000
    assert before_tax(bill("X", None, igst="50", total="1000", reverse_charge=True)) == 1000  # the total is without the tax
