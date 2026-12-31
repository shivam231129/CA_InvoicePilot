"""Vouchers and ledger masters for TallyPrime's XML import.

Tally's conventions: a debit is a negative AMOUNT with ISDEEMEDPOSITIVE Yes, a credit is a positive
AMOUNT with No, and a voucher's amounts add up to exactly zero. Inside this file debits are positive.
"""

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.invoice_processing.validation import GST_RATES, unexplained_difference
from app.models import Client, Invoice, TallyParty
from app.utils.gst import financial_year, gstin_problem, state_code

ZERO, PAISA, RUPEE = Decimal(0), Decimal("0.01"), Decimal(1)
GST = ("cgst", "sgst", "igst")
CREDITORS, DEBTORS = "Sundry Creditors", "Sundry Debtors"
# {rate} becomes the GST rate: 18 in a purchase or IGST ledger, 9 in a CGST or SGST ledger.
DEFAULT_LEDGERS = {
    "company": "",
    "purchase": "Purchase @ {rate}%", "purchase_exempt": "Purchase Exempt",
    "sales": "Sales @ {rate}%", "sales_exempt": "Sales Exempt",
    "input_cgst": "Input CGST", "input_sgst": "Input SGST", "input_igst": "Input IGST",
    "input_cess": "Input Cess", "output_cgst": "Output CGST", "output_sgst": "Output SGST",
    "output_igst": "Output IGST", "output_cess": "Output Cess", "round_off": "Round Off",
    "input_tcs": "TCS Receivable", "output_tcs": "TCS Payable", "other_charges": "Other Charges",
}
# Exact names for single rates, such as purchase_18, override the pattern.
RATE_KEYS = {f"{side}_{rate}" for side in ("purchase", "sales") for rate in GST_RATES if rate}
# (Tally group, GST duty head) of the ledgers that are not parties.
GROUPS = {
    "purchase": ("Purchase Accounts", None), "sales": ("Sales Accounts", None),
    "cgst": ("Duties & Taxes", "Central Tax"), "sgst": ("Duties & Taxes", "State Tax"),
    "igst": ("Duties & Taxes", "Integrated Tax"), "cess": ("Duties & Taxes", "Cess"),
    "input_tcs": ("Current Assets", None), "output_tcs": ("Duties & Taxes", None),
    "round_off": ("Indirect Expenses", None), "other_charges": ("Indirect Expenses", None),
}
STATE_NAMES = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "25": "Dadra & Nagar Haveli and Daman & Diu",
    "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "28": "Andhra Pradesh",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman & Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh",
}


class ExportProblem(ValueError):
    """The message is safe to show to the user."""


@dataclass
class Voucher:
    invoice: Invoice
    party_name: str
    party_gstin: str | None
    lines: list[tuple[str, str, Decimal]]  # (role, ledger, amount); debits are positive

    @property
    def party_key(self) -> str:
        return party_key(self.party_name, self.party_gstin)


@dataclass
class Plan:
    vouchers: list[Voucher] = field(default_factory=list)
    skipped: list[tuple[Invoice, str]] = field(default_factory=list)


# --- parties ---
def plain_name(name: str) -> str:
    """"M/s. A & B Traders Pvt. Ltd." and "A and B TRADERS PRIVATE LIMITED" compare as equal."""
    text = re.sub(r"^\s*m\s*/\s*s\b\.?", "", name.casefold()).replace("&", " and ")
    text = re.sub(r"\bprivate\b", "pvt", re.sub(r"\blimited\b", "ltd", text))
    return re.sub(r"[\W_]+", "", text) or name.casefold()


def valid_gstin(gstin: str | None) -> str | None:
    return gstin if gstin and not gstin_problem(gstin) else None


def party_key(name: str, gstin: str | None) -> str:
    return valid_gstin(gstin) or f"name:{plain_name(name)}"


def suggest(name: str, gstin: str | None, known: dict) -> tuple[str, str | None]:
    """(ledger name to propose, existing ledger that looks like the same party).

    known is {plain name: (ledger, GSTIN)} and grows with every proposal.
    """
    plain = plain_name(name)
    if plain not in known:
        known[plain] = (name[:100], gstin)
        return name[:100], None
    ledger, other = known[plain]
    if gstin and other and gstin != other:  # another registration of the same business
        return f"{name[:80]} - {gstin}", ledger
    return ledger, ledger


# --- amounts ---
def _rate(rate: Decimal) -> str:
    return f"{rate.normalize():f}"


def _fit(parts: dict, total: Decimal, what: str) -> dict:
    """Parts that add up to the invoice's own total. A few paise go to the largest part."""
    difference = total - sum(parts.values(), ZERO)
    if abs(difference) > RUPEE or (difference and not parts):
        raise ExportProblem(f"The {what} by GST rate does not add up to {total:.2f}. Correct the "
                            "tax table")
    if difference:
        parts[max(parts, key=lambda rate: abs(parts[rate]))] += difference
    return parts


def taxable_by_rate(inv: Invoice, items, tax_lines, charges) -> dict[Decimal, Decimal]:
    tax = sum((getattr(inv, f"{t}_amount") or ZERO for t in GST), ZERO)
    if not tax:
        return {ZERO: inv.taxable_amount}
    if tax_lines:
        if any(r.tax_rate is None or r.taxable_amount is None for r in tax_lines):
            raise ExportProblem("The tax table has a row without a GST rate or a taxable value")
        parts = defaultdict(Decimal)
        for row in tax_lines:
            parts[row.tax_rate] += row.taxable_amount
        return _fit(parts, inv.taxable_amount, "taxable value")
    rows = [(i.tax_rate, i.taxable_amount) for i in items]
    rows += [(c.tax_rate, c.amount) for c in charges if c.is_taxable]
    rates = {rate for rate, _ in rows}
    if len(rates) == 1 and None not in rates:
        return {rates.pop(): inv.taxable_amount}
    if len(rates) > 1:
        if None in rates or any(amount is None for _, amount in rows) or inv.discount_amount:
            raise ExportProblem("There are several GST rates but no clear split. Fill in "
                                '"Tax by rate" on the invoice')
        parts = defaultdict(Decimal)
        for rate, amount in rows:
            parts[rate] += amount
        return _fit(parts, inv.taxable_amount, "taxable value")
    # No rate is printed anywhere: accept a usual rate only if it explains the tax.
    fits = [r for r in GST_RATES if r and abs(inv.taxable_amount * r / 100 - tax) <= Decimal("0.05")]
    if len(fits) != 1:
        raise ExportProblem('The GST rate is not clear. Fill in "Tax by rate" on the invoice')
    return {fits[0]: inv.taxable_amount}


def tax_by_rate(inv: Invoice, tax: str, taxable: dict, tax_lines) -> dict[Decimal, Decimal]:
    total, column = getattr(inv, f"{tax}_amount"), f"{tax}_amount"
    parts = defaultdict(Decimal)
    if any(getattr(row, column) is not None for row in tax_lines):
        for row in tax_lines:
            parts[row.tax_rate] += getattr(row, column) or ZERO
    else:
        for rate, amount in taxable.items():
            share = rate if tax == "igst" else rate / 2
            parts[rate] = (amount * share / 100).quantize(PAISA, ROUND_HALF_UP)
    return _fit({r: a for r, a in parts.items() if a}, total, tax.upper())


def _voucher(inv: Invoice, ledgers: dict, items, tax_lines, charges) -> Voucher:
    purchase = inv.invoice_type == "purchase"
    name, gstin = ((inv.supplier_name, inv.supplier_gstin) if purchase
                   else (inv.buyer_name, inv.buyer_gstin))
    missing = [label for label, value in (
        ("supplier name" if purchase else "buyer name", name), ("invoice number", inv.invoice_number),
        ("invoice date", inv.invoice_date), ("taxable value", inv.taxable_amount),
        ("total", inv.total_amount)) if value is None]
    if missing:
        raise ExportProblem(f"The {', '.join(missing)} is missing")
    if inv.currency != "INR":
        raise ExportProblem(f"The amounts are in {inv.currency}; only INR is supported")
    if inv.document_type in ("credit_note", "debit_note") or inv.reverse_charge:
        kind = "reverse charge" if inv.reverse_charge else inv.document_type.replace("_", " ")
        raise ExportProblem(f"This is a {kind} document. Enter it in Tally by hand")
    # Nothing is put into round off to force a balance: only the reviewed figure is used.
    if difference := unexplained_difference(inv, charges):
        raise ExportProblem(f"It does not add up (difference {difference:.2f}). Reopen and correct it")

    kind, side = ("purchase", "input") if purchase else ("sales", "output")
    amounts: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    by_rate = "{rate}" in ledgers[kind] or any(k.startswith(f"{kind}_") for k in ledgers.keys() & RATE_KEYS)
    tax_patterns = any("{rate}" in ledgers[f"{side}_{t}"] and getattr(inv, f"{t}_amount") for t in GST)
    try:
        taxable = taxable_by_rate(inv, items, tax_lines, charges)
    except ExportProblem:
        if tax_patterns or (by_rate and not inv.ledger_name):
            raise
        taxable = None  # one ledger is used for every rate, so no split is needed
    if inv.ledger_name or taxable is None:
        amounts[kind, inv.ledger_name or ledgers[kind]] += inv.taxable_amount
    else:
        for rate, amount in taxable.items():
            ledger = (ledgers.get(f"{kind}_{_rate(rate)}") or ledgers[kind].replace("{rate}", _rate(rate))
                      if rate else ledgers[f"{kind}_exempt"])
            amounts[kind, ledger] += amount
    for tax in GST:
        pattern, total = ledgers[f"{side}_{tax}"], getattr(inv, f"{tax}_amount")
        if not total:
            continue
        if "{rate}" not in pattern:
            amounts[tax, pattern] += total
            continue
        for rate, amount in tax_by_rate(inv, tax, taxable, tax_lines).items():
            amounts[tax, pattern.replace("{rate}", _rate(rate if tax == "igst" else rate / 2))] += amount
    amounts["cess", ledgers[f"{side}_cess"]] += inv.cess_amount or ZERO
    amounts[f"{side}_tcs", ledgers[f"{side}_tcs"]] += inv.tcs_amount or ZERO
    for charge in charges:
        if not charge.is_taxable:
            amounts["other_charges", ledgers["other_charges"]] += charge.amount or ZERO
    amounts["round_off", ledgers["round_off"]] += inv.round_off_amount or ZERO
    sign = 1 if purchase else -1
    lines = [("party", name, -sign * inv.total_amount)]
    lines += [(role, ledger, sign * amount) for (role, ledger), amount in amounts.items() if amount]
    if sum(amount for *_, amount in lines):
        raise ExportProblem("Debits and credits are not equal")  # a last guard; not expected
    return Voucher(inv, name, valid_gstin(gstin), lines)


def plan(rows: list[tuple[Invoice, Client]], lists: dict) -> Plan:
    """Sort invoices into vouchers that Tally can accept and invoices to leave out, with reasons."""
    result = Plan()
    for invoice, client in rows:
        ledgers = DEFAULT_LEDGERS | (client.tally_ledgers or {})
        parts = (lists[name].get(invoice.id, []) for name in ("items", "tax_lines", "charges"))
        try:
            result.vouchers.append(_voucher(invoice, ledgers, *parts))
        except ExportProblem as exc:
            result.skipped.append((invoice, str(exc)))
    return result


# --- XML ---
def _envelope(report: str, company: str) -> tuple[ET.Element, ET.Element]:
    envelope = ET.Element("ENVELOPE")
    _tags(ET.SubElement(envelope, "HEADER"), TALLYREQUEST="Import Data")
    data = ET.SubElement(ET.SubElement(envelope, "BODY"), "IMPORTDATA")
    description = ET.SubElement(data, "REQUESTDESC")
    _tags(description, REPORTNAME=report)
    if company:  # Tally then refuses the file unless this company is open
        _tags(ET.SubElement(description, "STATICVARIABLES"), SVCURRENTCOMPANY=company)
    return envelope, ET.SubElement(data, "REQUESTDATA")


def _tags(parent: ET.Element, **values) -> None:
    for tag, value in values.items():
        if value is not None:
            ET.SubElement(parent, tag).text = value


def _message(request: ET.Element) -> ET.Element:
    return ET.SubElement(request, "TALLYMESSAGE", {"xmlns:UDF": "TallyUDF"})


def _bytes(envelope: ET.Element) -> bytes:
    # Other scripts and symbols are written as &#8377; so no Tally version can misread them.
    ET.indent(envelope, " ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(envelope, encoding="us-ascii")


def vouchers_xml(vouchers: list[Voucher], party_ledgers: dict[str, str], company: str = "") -> bytes:
    """party_ledgers maps party_key to the exact ledger name in Tally."""
    envelope, request = _envelope("Vouchers", company)
    for voucher in vouchers:
        inv, purchase = voucher.invoice, voucher.invoice.invoice_type == "purchase"
        kind, party = "Purchase" if purchase else "Sales", party_ledgers[voucher.party_key]
        key, day = f"invoicepilot-{inv.id}", inv.invoice_date.strftime("%Y%m%d")
        view = "Accounting Voucher View"
        # The same REMOTEID on every export lets Tally recognise a voucher it already has.
        node = ET.SubElement(_message(request), "VOUCHER", {
            "REMOTEID": key, "VCHTYPE": kind, "ACTION": "Create", "OBJVIEW": view})
        gstin = voucher.party_gstin
        place = state_code(inv.place_of_supply) or (valid_gstin(inv.buyer_gstin) or "")[:2]
        _tags(node, DATE=day, EFFECTIVEDATE=day, GUID=key, VOUCHERTYPENAME=kind,
              # A supplier's number is only a reference: two suppliers may both use "101".
              VOUCHERNUMBER=None if purchase else inv.invoice_number,
              REFERENCE=inv.invoice_number, REFERENCEDATE=day,
              PARTYNAME=party, PARTYLEDGERNAME=party, PARTYGSTIN=gstin,
              GSTREGISTRATIONTYPE="Regular" if gstin else None,
              STATENAME=STATE_NAMES.get((gstin or "")[:2]), COUNTRYOFRESIDENCE="India",
              PLACEOFSUPPLY=STATE_NAMES.get(place), PERSISTEDVIEW=view, ISINVOICE="No",
              NARRATION=f"{inv.invoice_number} imported from InvoicePilot AI")
        for role, ledger, debit in voucher.lines:
            amount = f"{-debit:.2f}"
            line = ET.SubElement(node, "ALLLEDGERENTRIES.LIST")
            _tags(line, LEDGERNAME=party if role == "party" else ledger,
                  ISDEEMEDPOSITIVE="Yes" if debit > 0 else "No",
                  ISPARTYLEDGER="Yes" if role == "party" else "No", AMOUNT=amount)
            if role == "party":
                _tags(ET.SubElement(line, "BILLALLOCATIONS.LIST"),
                      NAME=inv.invoice_number, BILLTYPE="New Ref", AMOUNT=amount)
    return _bytes(envelope)


def masters_xml(parties: list[TallyParty], accounts: dict[str, str], since: date,
                company: str = "") -> bytes:
    """New party ledgers, and accounts as {ledger name: role} when the user also wants those."""
    envelope, request = _envelope("All Masters", company)
    written = set()

    def ledger(name: str, parent: str) -> ET.Element | None:
        if name.casefold() in written:
            return None
        written.add(name.casefold())
        node = ET.SubElement(_message(request), "LEDGER", {"NAME": name, "ACTION": "Create"})
        _tags(node, NAME=name, PARENT=parent)
        return node

    for name, role in accounts.items():
        parent, head = GROUPS[role]
        if (node := ledger(name, parent)) is not None:
            _tags(node, ISBILLWISEON="No", TAXTYPE="GST" if head else None, GSTDUTYHEAD=head)
    start = f"{financial_year(since)}0401"
    for party in parties:
        node = ledger(party.ledger_name, party.parent_group)
        if node is None:
            continue
        gstin = party.gstin
        state = STATE_NAMES.get((gstin or "")[:2])
        _tags(node, ISBILLWISEON="Yes", COUNTRYNAME="India", LEDSTATENAME=state,
              INCOMETAXNUMBER=gstin and gstin[2:12],
              GSTREGISTRATIONTYPE="Regular" if gstin else "Unregistered", PARTYGSTIN=gstin)
        # TallyPrime 3.0 and later read the two dated lists; older versions read the tags above.
        _tags(ET.SubElement(node, "LEDGSTREGDETAILS.LIST"), APPLICABLEFROM=start,
              GSTREGISTRATIONTYPE="Regular" if gstin else "Unregistered/Consumer",
              STATE=state, PLACEOFSUPPLY=state, GSTIN=gstin)
        _tags(ET.SubElement(node, "LEDMAILINGDETAILS.LIST"), APPLICABLEFROM=start,
              MAILINGNAME=party.party_name, STATE=state, COUNTRY="India")
    return _bytes(envelope)
