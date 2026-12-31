from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from app.models import Client, Invoice, InvoiceItem
from app.services.tax_rules import suggest, work_out_tds
from make_samples import CLIENT, CUSTOMER, SUPPLIER

TODAY = date(2026, 12, 26)


def client(**values):
    return Client(**{"gstin": CLIENT, "deducts_tds": True, "turnover_over_10cr": False} | values)


def bill(value="10000", tax="900", **values):
    """A purchase inside Maharashtra with CGST and SGST of `tax` each."""
    base = {"document_type": "invoice", "currency": "INR", "supplier_gstin": SUPPLIER, "buyer_gstin": CLIENT,
            "supplier_name": "Shree Traders", "invoice_date": date(2026, 11, 5), "place_of_supply": "27-Maharashtra",
            "reverse_charge": False, "taxable_amount": D(value), "cgst_amount": D(tax), "sgst_amount": D(tax)}
    return Invoice(**base | values)


def ask(inv, words="Office chairs", code="9401", who=None, today=TODAY):
    return suggest(inv, [InvoiceItem(description=words, hsn_sac=code)], who or client(), today)


def test_a_plain_goods_bill_needs_no_judgement():
    s = ask(bill())
    assert (s.itc, s.rcm, s.tds_nature, s.sure) == ("claim", False, "goods", True)


@pytest.mark.parametrize("change, itc, word", [
    ({"supplier_gstin": None}, "none", "16(2)(a)"),
    ({"buyer_gstin": None}, "hold", "GSTIN"),
    ({"buyer_gstin": CUSTOMER}, "hold", "GSTIN"),
    ({"supplier_gstin": CUSTOMER}, "none", "another state"),
    ({"cgst_amount": None, "sgst_amount": None}, "none", "No GST"),
    ({"document_type": "bill_of_supply"}, "hold", "tax invoice"),
    ({"invoice_date": date(2026, 3, 31)}, "none", "30-11-2026"),
    ({"invoice_date": date(2026, 4, 1)}, "claim", "business use"),
])
def test_credit_conditions(change, itc, word):
    s = ask(bill(**change))
    assert s.itc == itc and word in s.itc_reasons[0]


def test_credit_can_be_claimed_on_the_last_day_only():
    march = bill(invoice_date=date(2026, 3, 31))
    assert ask(march, today=date(2026, 11, 30)).itc == "claim"
    assert ask(march, today=date(2026, 12, 1)).itc == "none"


@pytest.mark.parametrize("words, code, itc", [
    ("Outdoor catering for staff party", "996334", "blocked"),
    ("Group health insurance premium", "997133", "blocked"),
    ("Motor car", "8703", "blocked"),
    ("Civil work at factory shed", "995411", "blocked"),
    ("Diwali gift hampers", "1704", "blocked"),
    ("Cement 50 kg", "2523", "claim"),          # allowed for a dealer, so only a warning
    ("Seat covers for motor car", "8714", "claim"),
    ("Pump repair kit, food grade", "8413", "claim"),
    ("Scarves", "6214", "claim"),               # not "car"
])
def test_blocked_credit(words, code, itc):
    s = ask(bill(), words, code)
    assert s.itc == itc
    if itc == "blocked" or code == "2523":
        assert not s.sure and "17(5)" in s.itc_reasons[0]


NO_TAX = {"cgst_amount": None, "sgst_amount": None}


@pytest.mark.parametrize("change, words, code, rate", [
    ({}, "Legal services of advocate", "998211", "18"),
    ({}, "Transport of goods by lorry", "996511", "5"),
    ({"supplier_gstin": None}, "Office rent for November", "997212", "18"),
    ({}, "Office rent for November", "997212", None),          # a registered owner charges GST
    ({}, "Security guards", "998525", "18"),
    ({"supplier_pan": "AAPCS1234C"}, "Security guards", "998525", None),   # a company
    ({"supplier_gstin": None}, "Mixed iron scrap", "7204", "18"),
    ({"supplier_gstin": None}, "Office chairs", "9401", None),
    ({"supplier_gstin": None}, "Office chairs, freight charges", "9401", None),
])
def test_reverse_charge(change, words, code, rate):
    s = ask(bill(**NO_TAX | change), words, code)
    assert (s.rcm, s.rcm_rate) == ((True, D(rate)) if rate else (False, None))
    if rate:
        assert s.itc == "claim" and not s.sure
        assert any("self-invoice" in r for r in s.rcm_reasons) == (change.get("supplier_gstin", 1) is None)


def test_reverse_charge_is_not_suggested_when_the_supplier_charged_gst():
    assert not ask(bill(), "Transport of goods by lorry", "996511").rcm


def test_waste_from_unregistered_sellers_only_from_november_2026():
    old, new = (ask(bill(**NO_TAX, supplier_gstin=None, invoice_date=d), "E-waste", "8549")
                for d in (date(2026, 10, 31), date(2026, 11, 1)))
    assert not old.rcm and new.rcm and new.rcm_rate is None


def tds(who, *bills):
    """Each bill is (value, words, code, date, saved decision, other fields)."""
    rows = []
    for value, words, code, day, review, extra in ((b + (None, {}))[:6] if len(b) == 4 else b for b in bills):
        inv = bill(value, invoice_date=day, **extra)
        rows.append((inv, ask(inv, words, code, who), review))
    work_out_tds(rows, who)
    return [(s.tds_value, s.tds_rate) for _, s, _ in rows], rows


LEGAL = ("Consultancy fees", "998311")
PAINT = ("Painting contract labour", "998739")
NOV = date(2026, 11, 5)


def test_professional_fees_catch_up_when_the_limit_is_crossed():
    result, rows = tds(client(), ("30000", *LEGAL, NOV), ("20000", *LEGAL, NOV), ("5000", *LEGAL, NOV), ("10000", *LEGAL, NOV))
    # 50,000 is not above the limit; 55,000 is, and then the whole 55,000 is due at once.
    assert result == [(None, None), (None, None), (D(55000), D(10)), (D(10000), D(10))]
    assert "₹50,000.00 of earlier bills" in " ".join(rows[2][1].tds_reasons)


def test_a_confirmed_small_bill_still_counts_towards_the_limit():
    small = NS(tds_nature="professional", tds_value=None)
    result, _ = tds(client(), ("30000", *LEGAL, NOV, small, {}), ("30000", *LEGAL, NOV))
    assert result[1] == (D(60000), D(10))
    ruled_out = NS(tds_nature="none", tds_value=None)
    result, _ = tds(client(), ("30000", *LEGAL, NOV, ruled_out, {}), ("30000", *LEGAL, NOV))
    assert result[1] == (None, None)


def test_contract_limits_and_rates():
    result, _ = tds(client(), ("30000", *PAINT, NOV), ("30000.01", *PAINT, NOV), ("45000", *PAINT, NOV))
    # One bill above 30,000 is due by itself; the year crosses 1,00,000 with the third.
    assert [v for v, _ in result] == [None, D("30000.01"), D("75000.00")]
    result, _ = tds(client(), ("40000", *PAINT, NOV, None, {"supplier_pan": "ABCPS1234D"}))
    assert result == [(D(40000), D(1))]  # an individual
    result, _ = tds(client(), ("40000", *PAINT, NOV, None, {"supplier_gstin": None}))
    assert result == [(D(40000), D(20))]  # no PAN


def test_rent_limit_is_for_each_month():
    rent = ("Office rent", "997212")
    result, _ = tds(client(), ("50000", *rent, date(2026, 10, 1)), ("50000", *rent, NOV), ("1000", *rent, NOV))
    assert result == [(None, None), (None, None), (D(51000), D(10))]


def test_goods_only_above_50_lakh_and_for_a_large_buyer():
    steel = ("Steel coils", "7208")
    bills = (("4900000", *steel, NOV), ("300000", *steel, NOV))
    assert tds(client(turnover_over_10cr=True), *bills)[0] == [(None, None), (D(200000), D("0.1"))]
    assert tds(client(), *bills)[0] == [(None, None), (None, None)]
    unknown, rows = tds(client(turnover_over_10cr=None), *bills)
    assert unknown[1] == (None, None) and not rows[1][1].sure


def test_no_tds_for_a_client_that_does_not_deduct_and_old_section_names():
    result, rows = tds(client(deducts_tds=False), ("90000", *LEGAL, NOV))
    assert result == [(None, None)] and rows[0][1].tds_nature == "none"
    _, rows = tds(client(), ("90000", *LEGAL, date(2026, 3, 1)))
    assert "section 194J" in rows[0][1].tds_reasons[1]
    _, rows = tds(client(), ("90000", *LEGAL, NOV))
    assert "section 393(1)" in rows[0][1].tds_reasons[1]
