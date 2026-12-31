"""Rules that need no database rows."""

from datetime import date
from decimal import Decimal as D

import pytest

from app.invoice_processing.duplicates import compare
from app.invoice_processing.schema import to_date, to_decimal, to_irn, to_pan, to_text
from app.invoice_processing.validation import validate
from app.models import Client, Invoice, InvoiceCharge, InvoiceItem, InvoiceTaxLine
from app.utils.gst import gstin_problem, state_code
from make_samples import CLIENT, CUSTOMER, SUPPLIER


def make(**changes):
    values = dict(
        invoice_type="purchase", invoice_number="INV/001", invoice_date=date(2025, 4, 15),
        supplier_name="Shree Traders", supplier_gstin=SUPPLIER, buyer_gstin=CLIENT, currency="INR",
        taxable_amount=D("10000"), cgst_amount=D("900"), sgst_amount=D("900"),
        total_amount=D("11800"))
    return Invoice(**values | changes)


def check(invoice, **lists):
    return validate(invoice, Client(name="C", gstin=CLIENT), today=date(2026, 12, 1), **lists)


def codes(invoice, **lists):
    return {i.code for i in check(invoice, **lists)}


def errors(invoice, **lists):
    return {i.code for i in check(invoice, **lists) if i.severity == "error"}


def item(taxable, rate="18", **values):
    return InvoiceItem(line_number=1, taxable_amount=taxable and D(taxable), tax_rate=D(rate), **values)


def tax(rate, taxable, cgst=None, igst=None):
    return InvoiceTaxLine(line_number=1, tax_rate=D(rate), taxable_amount=D(taxable),
                          cgst_amount=cgst and D(cgst), sgst_amount=cgst and D(cgst),
                          igst_amount=igst and D(igst))


def charge(amount, taxable, label="Freight"):
    return InvoiceCharge(line_number=1, label=label, amount=D(amount), is_taxable=taxable)


def test_known_gstin_check_digits():
    # Published example GSTINs, so the algorithm is not only tested against itself.
    assert gstin_problem("27AAPFU0939F1ZV") is None
    assert gstin_problem("29AAGCB7383J1Z4") is None
    assert "check digit" in gstin_problem("27AAPFU0939F1ZW")
    assert "format" in gstin_problem("27AAPFU0939")


def test_clean_invoice_has_no_issues():
    assert codes(make()) == set()


@pytest.mark.parametrize("changes, code", [
    ({"invoice_number": None}, "missing"),
    ({"supplier_gstin": None}, "missing"),
    ({"supplier_gstin": SUPPLIER[:-1] + ("A" if SUPPLIER[-1] != "A" else "B")}, "gstin_invalid"),
    ({"invoice_date": date(2027, 1, 1)}, "future_date"),
    ({"total_amount": D("12800")}, "total_mismatch"),
    ({"sgst_amount": D("800"), "total_amount": D("11700")}, "cgst_sgst_differ"),
    ({"igst_amount": D("100"), "total_amount": D("11900")}, "tax_mix"),
    ({"buyer_gstin": CUSTOMER}, "client_gstin_mismatch"),
    ({"buyer_gstin": CUSTOMER}, "tax_type_mismatch"),
    ({"invoice_number": "X" * 17}, "number_too_long"),
    ({"currency": "USD"}, "foreign_currency"),
    ({"taxable_amount": D("-10000")}, "negative_amount"),
])
def test_problem_is_flagged(changes, code):
    assert code in codes(make(**changes))


def receipt(taxable):
    """The real receipt where 5338.00 was read in place of 5337.79."""
    return make(taxable_amount=D(taxable), cgst_amount=D("480.40"), sgst_amount=D("480.40"),
                round_off_amount=D("0.41"), total_amount=D("6299.00"))


def test_a_few_paise_are_no_longer_ignored():
    assert errors(receipt("5337.79")) == set()
    wrong = check(receipt("5338.00"), tax_lines=[tax("18", "5337.79", "480.40")])
    assert {i.code for i in wrong} == {"total_mismatch", "tax_table_mismatch"}
    assert "-0.21" in next(i.message for i in wrong if i.code == "total_mismatch")


def test_round_off():
    assert codes(make(total_amount=D("11799.65"), round_off_amount=D("-0.35"))) == set()
    assert errors(make(total_amount=D("11801.01"), round_off_amount=D("1.01"))) == {"round_off_large"}
    assert errors(make(total_amount=D("11801"), round_off_amount=D("1.00"))) == set()
    # Not printed: suggested to staff, never filled in.
    invoice = make(total_amount=D("11800.40"))
    assert errors(invoice) == {"round_off_missing"} and invoice.round_off_amount is None
    assert errors(make(total_amount=D("11800.01"))) == set()
    assert errors(make(total_amount=D("11800.02"))) == {"round_off_missing"}


def test_full_b2b_invoice():
    values = dict(buyer_gstin=CLIENT, supplier_gstin=CUSTOMER, taxable_amount=D("122000"),
                  discount_amount=D("5000"), cgst_amount=None, sgst_amount=None,
                  igst_amount=D("8960"), tcs_amount=D("130.96"), round_off_amount=D("0.04"),
                  total_amount=D("131091"))
    lists = dict(items=[item("100000", "5"), item("25000")], charges=[charge("2000", True)],
                 tax_lines=[tax("5", "100000", igst="5000"), tax("18", "22000", igst="3960")])
    assert codes(make(**values), **lists) == set()
    assert "total_mismatch" in errors(make(**values | {"tcs_amount": None}), **lists)
    assert errors(make(**values | {"discount_amount": None}), **lists) == {"items_mismatch"}
    lists["tax_lines"][1].igst_amount = D("1100")  # 5% charged on an 18% row
    assert errors(make(**values), **lists) == {"tax_table_mismatch", "tax_rate_mismatch"}


def test_charges_after_tax():
    with_freight = make(total_amount=D("11900"))
    assert errors(with_freight, charges=[charge("100", False)]) == set()
    assert codes(with_freight, charges=[charge("100", None)]) == {"charge_unclear"}
    assert errors(with_freight, charges=[charge("100", True)]) == {"total_mismatch"}
    assert errors(make(total_amount=D("11700")), charges=[charge("-100", False, "Discount")]) == set()


def test_wrong_rate_without_a_tax_table():
    invoice = make(cgst_amount=D("250"), sgst_amount=D("250"), total_amount=D("10500"))
    assert errors(invoice, items=[item("10000")]) == {"tax_rate_mismatch"}
    assert errors(invoice, items=[item(None)]) == {"tax_rate_mismatch"}
    mixed = make(taxable_amount=D("20000"), cgst_amount=D("1150"), sgst_amount=D("1150"),
                 total_amount=D("22300"))
    assert codes(mixed, items=[item("10000", "5"), item("10000")]) == set()


def test_rates():
    zero = dict(cgst_amount=None, sgst_amount=None, total_amount=D("10000"))
    assert codes(make(**zero), items=[item("10000", "0")]) == set()
    old = dict(items=[item("10000", "28")])
    values = dict(cgst_amount=D("1400"), sgst_amount=D("1400"), total_amount=D("12800"))
    assert codes(make(**values), **old) == set()
    assert codes(make(**values, invoice_date=date(2026, 1, 5)), **old) == {"rate_old"}
    assert "rate_unknown" in codes(make(), items=[item("10000", "17")])


IGST = dict(cgst_amount=None, sgst_amount=None, igst_amount=D("1800"))


@pytest.mark.parametrize("changes, wrong", [
    ({}, False),
    (IGST, True),                                             # same state, IGST
    (IGST | {"is_sez": True}, False),
    (IGST | {"place_of_supply": "Karnataka"}, False),         # billed here, delivered elsewhere
    ({"place_of_supply": "29-Karnataka"}, True),              # delivered elsewhere, CGST
    ({"supplier_gstin": CUSTOMER}, True),                     # different states, CGST
    ({"supplier_gstin": CUSTOMER} | IGST, False),
    ({"supplier_gstin": CUSTOMER, "place_of_supply": "Karnataka"}, False),
    ({"buyer_gstin": None} | IGST, False),                    # nothing to compare with
])
def test_tax_type_against_states(changes, wrong):
    assert ("tax_type_mismatch" in errors(make(**changes))) is wrong


@pytest.mark.parametrize("text, code", [
    ("29-Karnataka", "29"), ("Karnataka (29)", "29"), ("KARNATAKA", "29"), ("29", "29"),
    ("Jammu & Kashmir", "01"), ("Andhra Pradesh", "37"), ("27-Karnataka", None), ("Mumbai", None),
    (None, None)])
def test_state_code(text, code):
    assert state_code(text) == code


def test_reverse_charge():
    assert errors(make(reverse_charge=True, total_amount=D("10000"))) == set()
    assert errors(make(reverse_charge=True)) == {"reverse_charge_total"}


def read(printed, confidence="high", **changes):
    """An invoice with one field as the reader returned it."""
    (field, value), = changes.items()
    invoice = make(**changes)
    invoice.extracted_data = {"fields": {field: value and str(value)}, "printed": {field: printed},
                              "confidence": {field: confidence}}
    return invoice


def test_doubtful_readings():
    assert "unreadable" in errors(read("27AAPFU?939F1?V", "unreadable", supplier_gstin=None))
    assert "unreadable" in errors(read("1,18?.00", "unreadable", total_amount=None))
    assert "low_confidence" in codes(read("Shree", "low", supplier_name="Shree"))
    assert codes(read("Rs. 10,000.00", "medium", taxable_amount=D("10000.00"))) == set()
    # The value must match what was printed; "Less: 0.35" is a correct -0.35.
    assert "differs_from_print" in errors(read("10,090.00", taxable_amount=D("10000.00")))
    assert codes(read("0.35", round_off_amount=D("-0.35"), )) == {"total_mismatch"}
    corrected = read("Shree", "low", supplier_name="Shree")
    corrected.supplier_name = "Shree Traders"
    assert codes(corrected) == set()


NO_TAX = dict(cgst_amount=None, sgst_amount=None, total_amount=D("10000"))


def test_bills_without_gst():
    assert codes(make(document_type="bill_of_supply", **NO_TAX)) == set()
    assert errors(make(document_type="bill_of_supply")) == {"gst_not_allowed"}
    kachcha = NO_TAX | dict(document_type="unregistered_bill", supplier_gstin=None, buyer_gstin=None)
    assert codes(make(**kachcha)) == set()
    assert codes(make(**kachcha | {"taxable_amount": None})) == {"value_not_printed"}
    assert "missing" in errors(make(taxable_amount=None))  # still needed on a tax invoice
    assert "not_an_invoice" not in codes(make(document_type="retail_receipt"))


def test_pan_irn_and_reader_notes():
    assert to_pan("aapfu 0939f") == "AAPFU0939F" and to_pan("AAPFU09") is None
    assert to_irn("AB" * 16 + " " + "cd" * 16) == "ab" * 16 + "cd" * 16 and to_irn("abc") is None
    good = make().supplier_gstin[2:12]
    assert codes(make(supplier_pan=good)) == set()
    assert codes(make(supplier_pan="ABCDE1234F")) == {"pan_mismatch"}
    noted = make()
    noted.extracted_data = {"warnings": ["The date is overwritten"]}
    assert codes(noted) == {"reader_note"} and errors(noted) == set()


def test_tax_printed_on_lines():
    taxes = dict(cgst_amount=D("900"), sgst_amount=D("900"))
    assert codes(make(), items=[item("10000", **taxes)]) == set()
    low = dict(cgst_amount=D("800"), sgst_amount=D("800"))
    assert errors(make(), items=[item("10000", **low)]) == {"tax_table_mismatch", "tax_rate_mismatch"}


def test_items_and_hsn():
    assert codes(make(), items=[item("9000", hsn_sac="94012")]) == {"items_mismatch", "hsn_invalid"}
    assert errors(make(), items=[item("9999.95")]) == set()  # a few paise is only a warning


def test_reading_values():
    assert to_decimal("₹1,18,000.00") == D("118000.00")
    assert to_decimal("Rs. 500/-") == D("500.00")
    assert to_decimal("(0.40)") == to_decimal("0.40-") == to_decimal("(-) 0.40") == D("-0.40")
    assert to_decimal("500.00 Cr") == D("500.00")
    assert to_decimal("12S0.00") is None and to_decimal("5,90") is None  # refused, not repaired
    assert to_decimal("abc") is None and to_decimal("NaN") is None and to_decimal("1e30") is None
    assert to_date("2025-02-30") is None
    assert to_text(" a\x00\x0b b ", 10) == "a b"


def test_duplicates():
    a = make()
    assert compare(a, make(invoice_number="inv-001")).score == pytest.approx(0.99)
    assert compare(a, make(invoice_number=None)).score == pytest.approx(0.7)
    assert compare(a, make(invoice_number="INV/002")) is not None  # similar number, same day/total
    assert compare(a, make(supplier_gstin=CUSTOMER)) is None
    assert compare(a, make(document_type="credit_note")) is None
    assert compare(a, make(document_type="retail_receipt")) is not None
    assert compare(a, make(invoice_number="ZX9", total_amount=D("5"))) is None
    # The same number next financial year is normal, unless the total repeats too.
    assert compare(a, make(invoice_date=date(2026, 4, 15), total_amount=D("5"))) is None
    assert compare(a, make(invoice_date=date(2026, 4, 15))).score == pytest.approx(0.6)
    assert compare(a, make(), same_file=True).score == 1


# --- a taxable value that is not printed ---
def no_value(total, half_tax=None, **more):
    return make(**dict(taxable_amount=None, total_amount=D(total), cgst_amount=half_tax and D(half_tax),
                       sgst_amount=half_tax and D(half_tax)) | more)


BULBS = [item("480", "12"), item("450")]


def test_the_lines_check_a_total_without_a_taxable_value():
    [found] = [i for i in check(no_value("1020.60", "69.30"), items=BULBS) if i.code == "total_mismatch"]
    assert found.severity == "error"
    assert "The lines (930.00)" in found.message and "1068.60" in found.message and "(difference -48.00)" in found.message
    invoice = no_value("1020.60", "69.30")
    check(invoice, items=BULBS)
    assert invoice.taxable_amount is None  # staff fill it in


@pytest.mark.parametrize("invoice, lists, wrong", [
    (no_value("1068.60", "69.30"), dict(items=BULBS), False),
    (no_value("1069", "69.30"), dict(items=BULBS), False),                          # rounded, but not said
    (no_value("1068.60"), dict(items=BULBS), False),                                # the GST total was not read
    (no_value("930", "49.82"), dict(items=BULBS), False),                           # prices include GST
    (no_value("1020.60", "69.30"), dict(items=[item("480", "12"), item(None)]), False),  # a line is unknown
    (no_value("930", "69.30", reverse_charge=True), dict(items=BULBS), False),
    (no_value("1168.60", "69.30"), dict(items=BULBS, charges=[charge("100", False)]), False),
    (no_value("1186.60", "78.30"), dict(items=BULBS, charges=[charge("100", True)]), False),
    (no_value("1168.60", "69.30"), dict(items=BULBS), True),
])
def test_when_the_lines_do_not_fit_the_total(invoice, lists, wrong):
    assert ("total_mismatch" in errors(invoice, **lists)) is wrong


def test_both_ways_to_read_a_discount_are_shown():
    lines = [item("3750"), item("800")]
    [found] = [i for i in check(no_value("5318", "409.50", discount_amount=D("200")), items=lines) if i.code == "total_mismatch"]
    assert "5369.00, or 5169.00 after the discount of 200.00" in found.message and "(difference -51.00 or 149.00)" in found.message
    for total in ("5369", "5169"):
        assert "total_mismatch" not in errors(no_value(total, "409.50", discount_amount=D("200")), items=lines)
