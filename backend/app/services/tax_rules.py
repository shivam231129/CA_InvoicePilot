"""Suggestions for the tax decisions on a purchase: input credit, reverse charge and TDS.

Only pure functions. Every suggestion says why and names the law, and a person confirms it.
Limits and rates are those in force in December 2026; the 57th GST Council's proposals to
relax section 17(5) are not law yet, so they are not used.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.models import Client, Invoice, InvoiceItem, TaxReview
from app.invoice_processing.validation import NO_GST
from app.services.tally import plain_name
from app.utils.gst import financial_year, gstin_problem, is_not_given, state_code

ZERO = Decimal(0)
HEADS = ("igst", "cgst", "sgst", "cess")
NEW_TDS_ACT = date(2026, 4, 1)
TDS_LIMITS_FROM = date(2025, 4, 1)
NEW_RCM_GOODS = date(2026, 11, 1)


@dataclass(frozen=True)
class Nature:
    label: str
    item: str  # in the Table of section 393(1), Income-tax Act 2025
    old: str  # section of the 1961 Act
    rate: Decimal
    year: int = 0  # deduct once the year's bills go above this
    bill: int | None = None  # or once a single bill does
    month: int | None = None  # or once a month's bills do, instead of the year's
    excess_only: bool = False


NATURES = {
    "contractor": Nature("Contract work", "6(i)", "194C", Decimal(2), 100_000, bill=30_000),
    "professional": Nature("Professional fees", "6(iii)", "194J", Decimal(10), 50_000),
    "technical": Nature("Technical services", "6(iii)", "194J", Decimal(2), 50_000),
    "director": Nature("Director's fees", "6(iii)", "194J", Decimal(10)),
    "commission": Nature("Commission or brokerage", "1(ii)", "194H", Decimal(2), 20_000),
    "rent_property": Nature("Rent of land, building or furniture", "2(ii)", "194-I", Decimal(10), month=50_000),
    "rent_machinery": Nature("Rent of plant or machinery", "2(ii)", "194-I", Decimal(2), month=50_000),
    "goods": Nature("Purchase of goods", "8(ii)", "194Q", Decimal("0.1"), 5_000_000, excess_only=True),
}


def tds_section(nature: str, day: date | None) -> str:
    n = NATURES[nature]
    if day and day < NEW_TDS_ACT:
        return f"section {n.old}"
    return f"section 393(1), Table item {n.item} (old {n.old})"


def usable_code(code: str | None) -> str | None:
    """The code, unless its length shows that it was misread. Then the words decide.

    A code that starts with 99 is a service even when a digit is lost at the end.
    """
    return code if code and (code.startswith("99") or len(code) in (4, 6, 8)) else None


def only_goods(codes: set[str]) -> bool:
    """Services have codes that start with 99."""
    return bool(codes) and not any(c.startswith("99") for c in codes)


@dataclass(frozen=True)
class Rule:
    text: str
    law: str
    codes: tuple[str, ...] = ()  # beginnings of codes; "9972 " is that code only, not the longer ones
    words: str = ""
    value: str = ""  # TDS nature, or the usual reverse-charge rate
    goods: bool = False  # the words also count on a bill that has only goods
    unless: str = ""  # words that show it is something else
    code_first: bool = False  # the words count only when there is no code

    def has_code(self, codes: set[str]) -> bool:
        return bool(self.codes) and any(f"{c} ".startswith(self.codes) for c in codes)

    def has_words(self, codes: set[str], text: str) -> bool:
        if not self.words or not self.goods and only_goods(codes) or self.code_first and codes:
            return False
        return bool(re.search(rf"\b(?:{self.words})\b", text)) and not (
            self.unless and re.search(rf"\b(?:{self.unless})\b", text))

    def fits(self, codes: set[str], text: str) -> bool:
        return self.has_code(codes) or self.has_words(codes, text)


# Things that are rented and are not a property.
MACHINES = (r"(?:machine(?:ry)?|equipment|generator|genset|dg set|crane|jcb|excavator|forklift|scaffolding|computer|laptop|"
            r"printer|photocopier|server|projector)s?")
VEHICLES = r"(?:car|vehicle|bus|truck|tempo)s?"
FURNITURE = r"furniture (?:rent(?:al)?|hire)|(?:rent|hire) of furniture"


def rent_of(things: str) -> str:
    return rf"{things} (?:on )?(?:hire|rent(?:als?)?)|(?:hire|rent(?:als?)?) (?:of|for) (?:an? |the )?{things}"


BLOCKED = (
    Rule("Food, catering or restaurant", "section 17(5)(b)(i)", ("99633",),
         r"cater\w*|restaurants?|dine[- ]?in|meals?|lunch|dinner|food (?:bill|and beverages?)"),
    Rule("Passenger vehicle, up to 13 seats", "section 17(5)(a)", ("8703", "8711"), goods=True),
    Rule("Insurance, repair or hire of a passenger vehicle", "section 17(5)(ab) and (b)(i)", ("996412", "996423", "9966", "997134", "998714"),
         r"cab|cabs|taxis?|car (?:hire|rental|servic(?:e|ing)|repairs?|insurance|wash)|motor insurance|"
         r"(?:motor )?vehicle (?:servic(?:e|ing)|repairs?)"),
    Rule("Spare parts of a passenger vehicle", "section 17(5)(ab)", ("8708",), goods=True),
    Rule("Life or health insurance", "section 17(5)(b)(i)", ("997132", "997133"),
         r"mediclaim|(?:health|medical|life) insurance|term life"),
    Rule("Beauty, health or fitness, or a club membership", "section 17(5)(b)(i) and (ii)", ("99972", "9993"),
         r"gym|fitness|clubs?|spa|salon|cosmetic surgery|hospitals?"),
    Rule("Employee travel on holiday", "section 17(5)(b)(iii)", (), r"holiday package|leave travel|tour package"),
    Rule("Works contract or construction of a building", "section 17(5)(c) and (d)", ("9954",),
         r"construction|civil works?|works contract"),
    Rule("Gifts or free samples", "section 17(5)(h)", (), r"gifts?|gift hampers?|free samples?", goods=True),
)
# Section 17(5)(a) to (ab) is about vehicles for up to 13 people, so not about these.
VEHICLE_LAW, OTHER_VEHICLES = re.compile(r"17\(5\)\(ab?\)"), re.compile(
    r"\b(?:trucks?|lorry|lorries|tractors?|tempos?|bus|buses|ambulances?|goods (?:vehicles?|carriages?)|forklifts?)\b")
BUILDING = Rule("Building material: blocked if used to construct the client's own building", "section 17(5)(d)",
                ("2523", "6810", "6901", "6904", "7214"), r"cement|tmt|bricks|building materials?", goods=True)
UNREGISTERED, NOT_COMPANY = "unregistered", "not a company"
# (rule, condition on the supplier, whether only a company or a firm pays it)
REVERSE = (
    (Rule("Legal services of an advocate", "notification 13/2017, entry 2", ("99821",), r"advocates?|legal (?:fees?|services?|opinion)|solicitors?", "18"), None, False),
    (Rule("Transport of goods by road (GTA)", "notification 13/2017, entry 1", ("9965", "9967"),
          r"transporters?|road ?lines|lorry|truck(?:ing)?|goods transport|freight (?:charges|carriers?)|logistics", "5"), None, False),
    (Rule("Security guards", "notification 13/2017, entry 14", ("99852",), r"security (?:guards?|services?|agency)", "18"), NOT_COMPANY, False),
    (Rule("Director's fees", "notification 13/2017, entry 6", (), r"directors? (?:sitting )?fees?|sitting fees?", "18"), None, True),
    (Rule("Sponsorship", "notification 13/2017, entry 4", ("998397",), r"sponsorship", "18"), NOT_COMPANY, True),
    (Rule("Rent of a commercial property from an unregistered owner", "notification 13/2017, entry 5AB", ("99721", "9972 "), r"rent", "18",
          unless=f"{rent_of(MACHINES)}|{rent_of(VEHICLES)}|{FURNITURE}", code_first=True), UNREGISTERED, False),
    (Rule("Hire of a passenger vehicle", "notification 13/2017, entry 15", ("9966",), r"cab|cabs|taxis?|car (?:hire|rental)", "5",
          unless=r"trucks?|lorry|lorries|tempos?|tractors?"), NOT_COMPANY, True),
    (Rule("Metal scrap from an unregistered seller", "notification 4/2017, metal scrap entry", (), r"(?:metal|iron|steel|copper|aluminium|brass) scrap|scrap", "18", goods=True), UNREGISTERED, False),
)
# From 1 November 2026, when the seller is unregistered.
REVERSE_GOODS = Rule("Used cooking oil, plastic waste, tyre waste or e-waste", "notification 4/2017, entries from 1 Nov 2026",
                     ("1518", "3915", "4004", "8549"), r"used cooking oil|plastic waste|waste tyres?|e-?waste", goods=True)
# The first two are known by their words, whatever the code. For the others a code is surer than a word.
NAMED_RULES = (
    Rule("director's fees", "", (), r"directors? (?:sitting )?fees?|sitting fees?", "director"),
    Rule("commission or brokerage", "", ("9961", "997159", "997222", "997223"), r"commission|brokerage|brokers?", "commission"),
)
NATURE_RULES = (
    *NAMED_RULES,
    Rule("a software licence or royalty", "", ("99733",), r"royalt(?:y|ies)|software licen[cs]es?", "professional"),
    Rule("rent of furniture", "", ("997323",), FURNITURE, "rent_property"),
    Rule("hire of machinery", "", ("9973",), rent_of(MACHINES), "rent_machinery"),
    Rule("transport", "", ("9965", "9966", "9967"), r"transporters?|road ?lines|lorry|truck(?:ing)?|freight (?:charges|carriers?)|logistics|cabs?|taxis?|"
         + rent_of(VEHICLES), "contractor"),
    Rule("courier work", "", ("9968",), r"couriers?", "contractor"),
    Rule("rent of a property", "", ("99721", "9972 "), r"rent", "rent_property"),
    # Not 996331: a meal in a restaurant is no contract, catering is.
    Rule("a contract", "", ("9954", "9985", "9987", "9988", "9989", "99836", "996333", "996334", "996335", "996336", "996337", "997221"),
         r"contractors?|labour|job ?work|security (?:guards?|services?|agency)|housekeeping|manpower|printing|advertis\w+|cater\w*|repairs?|maintenance|construction", "contractor"),
    Rule("professional work", "", ("9982", "9983", "997224"),
         r"advocates?|chartered accountants?|audit|legal|consult\w*|architects?|professional|doctors?|valuation|interior design", "professional"),
)
TRANSPORT = next(r for r in NATURE_RULES if r.text == "transport")
GOODS = "goods"
HALF = Decimal("0.5")
IT_SERVICES = ("998313", "998314", "998315", "998316")
IT_NOTE = "Technical services, such as IT support, are deducted at 2%. Choose that if it fits better than professional work (10%)"
CAR_WORK = re.compile(r"\b(?:servic(?:e|ing)|labour|repairs?|maintenance)\b")
# Errors on a bill that hold its credit, the most telling first. The others follow in the order of the checks.
FIRST_ERRORS = ("tax_type_mismatch", "tax_mix", "gstin_invalid", "total_mismatch")
WITHIN_TOLERANCE = ("round_off_missing",)  # a rupee at most
SMALL_NOTE = "A transporter with 10 or fewer goods carriages who gives a PAN declaration is exempt"


def tax_of(invoice, head: str) -> Decimal:
    return getattr(invoice, f"{head}_amount") or ZERO


def total_tax(invoice) -> Decimal:
    return sum((tax_of(invoice, h) for h in HEADS), ZERO)


def paise(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def supplier_pan(inv: Invoice) -> str | None:
    if inv.supplier_pan:
        return inv.supplier_pan
    return inv.supplier_gstin[2:12] if inv.supplier_gstin and not gstin_problem(inv.supplier_gstin) else None


def supplier_key(inv: Invoice) -> str:
    return supplier_pan(inv) or plain_name(inv.supplier_name or "") or str(inv.id)


def before_tax(inv: Invoice) -> Decimal:
    """The value TDS and reverse charge are worked out on: without GST."""
    if inv.taxable_amount is not None:
        return inv.taxable_amount
    # On reverse charge the tax is not in the total: the buyer pays it to the government.
    tax = ZERO if inv.reverse_charge else total_tax(inv)
    return (inv.total_amount or ZERO) - tax - (inv.tcs_amount or ZERO) - (inv.round_off_amount or ZERO)


def credit_deadline(day: date) -> date:
    """Section 16(4). An annual return filed earlier ends it earlier."""
    return date(financial_year(day) + 1, 11, 30)


@dataclass
class Suggestion:
    itc: str = "none"
    itc_reasons: list[str] = field(default_factory=list)
    itc_sure: bool = False
    rcm_rate: Decimal | None = None
    rcm: bool = False
    rcm_interstate: bool = False
    rcm_reasons: list[str] = field(default_factory=list)
    rcm_sure: bool = True
    tds_nature: str = "none"
    tds_reasons: list[str] = field(default_factory=list)
    tds_sure: bool = True
    tds_rate: Decimal | None = None
    tds_value: Decimal | None = None
    year_total: Decimal = ZERO
    tds_excluded: bool = False  # a possible duplicate: left out of the supplier's total

    @property
    def sure(self) -> bool:
        return self.itc_sure and self.rcm_sure and self.tds_sure


def suggest(inv: Invoice, items: list[InvoiceItem], client: Client, today: date, issues=(),
            duplicate: bool = False) -> Suggestion:
    """Everything except the TDS amount, which depends on the supplier's other bills.

    issues are the open flags of the bill, just checked (Issue) or saved (ValidationIssue). duplicate means it may be a copy of an earlier bill.
    """
    out = Suggestion(tds_excluded=duplicate)
    codes = {c for i in items if (c := usable_code(i.hsn_sac))}
    text = " ".join([*(i.description or "" for i in items), inv.supplier_name or ""]).casefold()
    shares = _shares(inv, items)
    _reverse_charge(inv, items, client, codes, text, shares.get(GOODS, ZERO) >= HALF, out)
    _credit(inv, items, client, codes, text, today, issues, duplicate, out)
    _nature(inv, client, codes, text, shares, out)
    return out


def _values(items: list[InvoiceItem]) -> list[Decimal]:
    values = [i.taxable_amount for i in items]
    if None in values or sum(max(v, ZERO) for v in values) <= 0:
        return [Decimal(1)] * len(items)  # without values every line counts the same
    return [max(v, ZERO) for v in values]


def _shares(inv: Invoice, items: list[InvoiceItem]) -> dict:
    """{GOODS, a NATURE_RULES rule or None: its part of the taxable value}, adding up to 1.

    A small line, such as packing or freight on a bill for goods, must not decide what the bill is.
    """
    def rule_for(codes: set, words: str):
        return next((r for r in NAMED_RULES if r.fits(codes, words)),
                    next((r for r in NATURE_RULES if r.has_code(codes)),
                         next((r for r in NATURE_RULES if r.has_words(codes, words)), None)))

    kinds = [GOODS if only_goods(code) else rule_for(code, words) for code, words in _on_lines(items)]
    # A line that says nothing is goods on a bill with goods, and otherwise what the supplier's name says.
    rest = GOODS if GOODS in kinds else rule_for(set(), (inv.supplier_name or "").casefold())
    kinds = [rest if k is None and not (rest == GOODS and usable_code(i.hsn_sac)) else k for k, i in zip(kinds, items, strict=True)]
    values = _values(items)
    if not items:
        kinds, values = [rest], [Decimal(1)]
    total, result = sum(max(v, ZERO) for v in values), {}
    for kind, value in zip(kinds, values, strict=True):
        result[kind] = result.get(kind, ZERO) + max(value, ZERO) / total
    return result


def _on_lines(items: list[InvoiceItem]) -> list[tuple[set, str]]:
    """The code and the words of each line."""
    return [({usable_code(i.hsn_sac)} - {None}, (i.description or "").casefold()) for i in items]


def _reverse_charge(inv: Invoice, items: list[InvoiceItem], client: Client, codes: set, text: str, mostly_goods: bool,
                    out: Suggestion) -> None:
    foreign = inv.currency != "INR" or state_code(inv.place_of_supply) == "96"
    seller = inv.supplier_gstin[:2] if inv.supplier_gstin else state_code(inv.place_of_supply)
    out.rcm_interstate = foreign or bool(client.gstin and seller and seller != client.gstin[:2])
    if not client.gstin:
        return
    if inv.reverse_charge:
        out.rcm, out.rcm_sure = True, False
        out.rcm_reasons.append("The bill says GST is payable on reverse charge")
    elif total_tax(inv):
        return  # the supplier charged the GST
    pan = supplier_pan(inv)
    for rule, condition, not_for_individuals in REVERSE:
        found = any(rule.fits(*line) for line in _on_lines(items)) if rule.code_first else rule.fits(codes, text)
        if not found or mostly_goods and not rule.goods and not inv.reverse_charge:
            continue
        if not_for_individuals and client.gstin[5] in "PH" and not inv.reverse_charge:
            continue  # a proprietor or a HUF: the 4th letter of the PAN inside the GSTIN
        if condition == UNREGISTERED and inv.supplier_gstin:
            continue
        if condition == NOT_COMPANY and pan and pan[3] == "C":
            continue
        out.rcm, out.rcm_sure, out.rcm_rate = True, False, Decimal(rule.value)
        out.rcm_reasons.append(f"{rule.text}, usually {rule.value}% ({rule.law})")
        break
    else:
        if (not inv.supplier_gstin and inv.invoice_date and inv.invoice_date >= NEW_RCM_GOODS
                and REVERSE_GOODS.fits(codes, text)):
            out.rcm, out.rcm_sure = True, False
            out.rcm_reasons.append(f"{REVERSE_GOODS.text} ({REVERSE_GOODS.law}). Choose the rate")
        elif foreign and not inv.supplier_gstin:
            out.rcm, out.rcm_sure, out.rcm_rate = True, False, Decimal(18)
            out.rcm_reasons.append("Looks like a service bought from abroad (IGST notification 10/2017). "
                                   "Enter the value in rupees")
    if out.rcm and not inv.supplier_gstin:
        out.rcm_reasons.append("Make a self-invoice within 30 days and a payment voucher (rule 47A)")


def _credit(inv: Invoice, items: list[InvoiceItem], client: Client, codes: set, text: str, today: date, issues,
            duplicate: bool, out: Suggestion) -> None:
    """The first rule that applies decides, so the order matters."""
    def say(value: str, reason: str, sure: bool = False) -> None:
        out.itc, out.itc_sure = value, sure
        out.itc_reasons.append(reason)

    if not client.gstin:
        return say("none", "This client has no GSTIN, so it cannot take credit", True)
    if inv.status == "rejected":
        return say("hold", "This bill is rejected")
    if duplicate:
        return say("hold", "Possible duplicate — confirm or reject before claiming ITC")
    if inv.document_type == "credit_note":
        original = original_number(inv)
        return say("reverse", "Supplier credit note: reduce or reverse the ITC claimed on the original invoice"
                   + (f" {original}" if original else ""))
    tax = total_tax(inv)
    # The client can take credit of the GST it pays itself, also on a bill without GST.
    if inv.document_type in NO_GST and not tax and not out.rcm:
        return say("none", "Bill of supply from a composition dealer or for exempt goods: no GST charged, so no credit"
                   if inv.document_type == "bill_of_supply" else "Unregistered seller: no GST charged, so no credit", True)
    if reason := _incomplete(inv, items, tax, issues, out.rcm):
        return say("hold", reason)
    errors = [i for i in issues if i.severity == "error" and i.code not in WITHIN_TOLERANCE]
    if errors:
        errors.sort(key=lambda i: FIRST_ERRORS.index(i.code) if i.code in FIRST_ERRORS else len(FIRST_ERRORS))
        for issue in errors:
            say("hold", _error_reason(inv, issue))
        return
    if not tax and not out.rcm:
        return say("none", "No GST was charged", True)
    if tax and not out.rcm:
        if not inv.supplier_gstin:
            return say("none", "GST was charged without a valid supplier GSTIN (section 16(2)(a))")
        if gstin_problem(inv.supplier_gstin):
            return say("hold", f"Supplier GSTIN {gstin_problem(inv.supplier_gstin)} — hold ITC until it is corrected")
        if inv.document_type in NO_GST:
            return say("hold", "This kind of bill should not charge GST. Ask for a tax invoice")
        if inv.supplier_gstin[:2] != client.gstin[:2] and (inv.cgst_amount or inv.sgst_amount):
            return say("none", "CGST and SGST of another state cannot be credited here")
    if found := _blocked(inv, items, codes, text):
        rule, part, whole = found
        reason = (f"{rule.text}: usually blocked under {rule.law} — "
                  "CA may override if an exception applies, such as the same line of business")
        if part == whole:
            return say("blocked", reason)
        share = f"₹{part:,.2f} of ₹{whole:,.2f}" if _values(items) == [i.taxable_amount for i in items] else "some lines"
        rest = (f"To claim the rest, choose Claim with {(1 - part / whole) * 100:.0f}% after checking the other lines"
                + (f" (₹{whole - part:,.2f})" if share != "some lines" else ""))
        return say("blocked" if part >= whole * HALF else "hold", f"{reason}. This is about {share}. {rest}")
    if flag := reader_block(inv):
        return say("blocked", "Usually blocked under Section 17(5) — CA may override if an exception applies. "
                              f"Noted on the bill: {flag}")
    if tax and not out.rcm and inv.buyer_gstin != client.gstin:
        return say("hold", "The bill does not show this client's GSTIN. Ask for a corrected bill (rule 36)")
    if not inv.invoice_date:
        return say("hold", "The bill has no date")
    # The buyer writes the invoice of an unregistered seller, and the time runs from that one (circular 211/5/2024).
    own_invoice = out.rcm and not inv.supplier_gstin
    if not own_invoice and today > credit_deadline(inv.invoice_date):
        return say("none", f"The last date to claim was {credit_deadline(inv.invoice_date):%d-%m-%Y} (section 16(4))")
    if BUILDING.fits(codes, text):
        return say("claim", f"{BUILDING.text} ({BUILDING.law})")
    if out.rcm:
        return say("claim", "Credit is available after the client pays this GST in cash, for business use"
                   + (". The last date to claim depends on the date of the client's self-invoice" if own_invoice else ""))
    say("claim", "Tax invoice in the client's name. It must be for business use, and paid within 180 days (rule 37)", True)


def _blocked(inv: Invoice, items: list[InvoiceItem], codes: set, text: str) -> tuple[Rule, Decimal, Decimal] | None:
    """The section 17(5) rule that covers most, with the value it covers and the value of all lines."""
    rules = [r for r in BLOCKED if not (VEHICLE_LAW.search(r.law) and OTHER_VEHICLES.search(text))]

    def rule_for(line_codes: set, words: str) -> Rule | None:
        return next((r for r in rules if r.fits(line_codes, words)), None)

    by_name = rule_for(set(), (inv.supplier_name or "").casefold())
    lines, values = _on_lines(items), _values(items)
    found = [rule_for(*line) or (None if line[0] else by_name) for line in lines]
    if car := next((r for r in found if r and VEHICLE_LAW.search(r.law)), None):  # labour on a car bill belongs to the repair
        found = [r or (car if CAR_WORK.search(words) else None) for r, (_, words) in zip(found, lines, strict=True)]
    if not any(found):
        rule = rule_for(codes, text)
        return (rule, Decimal(1), Decimal(1)) if rule else None
    covered = sum((v for r, v in zip(found, values, strict=True) if r), ZERO)
    if not covered:
        return None
    return max(((r, v) for r, v in zip(found, values, strict=True) if r), key=lambda x: x[1])[0], covered, sum(values)


def _incomplete(inv: Invoice, items: list[InvoiceItem], tax: Decimal, issues, rcm: bool) -> str | None:
    lost_page = any(i.code == "pages_uncertain" and "not found" in i.message and " of " in i.message for i in issues)
    if lost_page or items and inv.total_amount is None and inv.taxable_amount is None:
        return "Incomplete invoice — missing page(s); hold ITC until full bill is received"
    if not tax and not rcm and any(i.tax_rate for i in items):
        gst = sum(((i.taxable_amount or ZERO) * (i.tax_rate or ZERO) / 100 for i in items), ZERO)
        if not inv.supplier_gstin and not any(
                i.code == "unreadable" and "supplier_gstin" in (getattr(i, "field_name", None), getattr(i, "field", None)) for i in issues):
            return (f"The seller has no GSTIN, so it cannot charge GST (₹{paise(gst):,.2f} on this bill) and no credit can be "
                    "claimed; hold until it sends a tax invoice with a GSTIN, or a bill without GST")
        return "Incomplete invoice — the lines show a GST rate but no GST total was read; hold ITC until full bill is received"
    return None


def _error_reason(inv: Invoice, issue) -> str:
    if issue.code == "tax_type_mismatch":
        return ("IGST charged on intra-state supply" if inv.igst_amount else "CGST/SGST charged on inter-state supply"
                ) + " — hold ITC until supplier reissues"
    return f"{issue.message.rstrip('.')} — hold ITC until this is corrected"


def reader_block(inv: Invoice) -> str | None:
    """What the reader saw on the bill about section 17(5), from its structured answer."""
    details = (inv.extracted_data or {}).get("details")
    part = details.get("compliance_indicators") if isinstance(details, dict) else None
    flag = part.get("blocked_itc_category") if isinstance(part, dict) else None
    flag = "; ".join(str(f) for f in (flag if isinstance(flag, list) else [flag]) if f)[:200].strip()
    return None if not flag or is_not_given(flag) or re.match(r"(?i)(?:no|not|false)\b", flag) else flag


def original_number(inv: Invoice) -> str | None:
    """The invoice a credit note belongs to, when the reader noted it."""
    notes = " ".join(str(n) for n in (inv.extracted_data or {}).get("warnings") or [])
    found = re.search(r"\b(?:original|against)(?: original)?(?: tax)? (?:invoice|bill)(?: (?:no\.?|number))?:? #?([A-Z0-9][\w/-]*\d)",
                      notes, re.IGNORECASE)
    return found[1] if found else None


def _nature(inv: Invoice, client: Client, codes: set, text: str, shares: dict, out: Suggestion) -> None:
    if client.deducts_tds is False:
        out.tds_reasons.append("This client does not have to deduct TDS")
        return
    if inv.document_type == "credit_note":
        out.tds_reasons.append("Credit note")
        return
    goods = shares.get(GOODS, ZERO)
    if goods == 1:
        out.tds_nature = "goods"
        return
    out.tds_sure = False
    if inv.reverse_charge and TRANSPORT.fits(codes, text):
        rule = TRANSPORT  # a goods transport agency, whatever else is on the bill
    elif goods >= HALF:
        out.tds_nature = "goods"
        if goods < 1:
            out.tds_reasons.append(f"Goods are {goods:.0%} of the value, so the other lines do not change the kind of payment")
        return
    else:
        by_nature: dict = {}
        for rule, share in shares.items():
            if isinstance(rule, Rule):
                by_nature[rule.value] = by_nature.get(rule.value, ZERO) + share
        nature = next((n for n, share in by_nature.items() if share > HALF), None)
        rule = max((r for r in shares if isinstance(r, Rule) and r.value == nature), key=shares.get, default=None)
    if rule is None:
        out.tds_reasons.append("The kind of payment is not clear from the bill. Choose it")
        return
    out.tds_nature = rule.value
    out.tds_reasons.append(f"Looks like {rule.text}")
    if rule is TRANSPORT:
        out.tds_reasons.append(SMALL_NOTE)
    if rule.value == "professional" and any(c.startswith(IT_SERVICES) for c in codes):
        out.tds_reasons.append(IT_NOTE)


def tds_rate(nature: str, pan: str | None) -> Decimal:
    if not pan:
        return Decimal(5) if nature == "goods" else Decimal(20)
    if nature == "contractor" and pan[3] in "PH":
        return Decimal(1)
    return NATURES[nature].rate


def work_out_tds(bills: list[tuple[Invoice, Suggestion, TaxReview | None]], client: Client) -> None:
    """Fill in the TDS of one supplier's bills of one financial year, oldest first.

    A bill below the limit keeps its nature with nothing to deduct, because it counts towards
    the limit. When the limit is crossed, tax is due on the earlier bills too, so the crossing
    bill carries whatever has not been covered yet.
    """
    seen: dict = {}
    covered: dict = {}

    def slot(nature: str, inv: Invoice):
        return nature, inv.invoice_date.month if NATURES[nature].month is not None else None

    for inv, s, review in bills:
        if inv.document_type == "credit_note":
            continue
        if s.tds_excluded:
            s.tds_sure = False
            s.tds_reasons = ["Excluded from TDS total while flagged as a possible duplicate"]
            continue
        if inv.currency != "INR":
            s.tds_nature, s.tds_sure = "none", False
            s.tds_reasons = ["Foreign bill: check TDS on payments abroad"]
            continue
        value, due = before_tax(inv), ZERO
        if s.tds_nature != "none":
            key = slot(s.tds_nature, inv)
            due = _due(inv, s, client, value, seen.get(key, ZERO) + value, covered.get(key, ZERO))
        nature = review.tds_nature if review else s.tds_nature
        if nature != "none":
            key = slot(nature, inv)
            seen[key] = seen.get(key, ZERO) + value
            covered[key] = covered.get(key, ZERO) + ((review.tds_value or ZERO) if review else due)


def _due(inv: Invoice, s: Suggestion, client: Client, value: Decimal, total: Decimal, done: Decimal) -> Decimal:
    """The value to deduct on with this bill. Zero while below the limit."""
    n = NATURES[s.tds_nature]
    s.year_total = total
    limit = n.month if n.month is not None else n.year
    due = ZERO
    if n.excess_only:
        due = max(ZERO, total - limit - done)
    elif total > limit:
        due = max(ZERO, total - done)
    elif n.bill is not None and value > n.bill:
        due = value
    if s.tds_nature == "goods" and due and not client.turnover_over_10cr:
        if client.turnover_over_10cr is None:
            s.tds_sure = False
            s.tds_reasons.append("Purchases from this supplier crossed ₹50 lakh. Say on the client "
                                 "whether its turnover is above ₹10 crore")
        due = ZERO
    if not due:
        if s.tds_nature != "goods":
            when = "month" if n.month is not None else "year"
            s.tds_reasons.append(f"Below the limit: ₹{total:,.2f} so far this {when}, so nothing to deduct yet")
        return due
    pan = supplier_pan(inv)
    s.tds_rate, s.tds_value, s.tds_sure = tds_rate(s.tds_nature, pan), due, False
    s.tds_reasons.append(f"{n.label}: {tds_section(s.tds_nature, inv.invoice_date)}")
    if due > value:
        s.tds_reasons.append(f"The limit is crossed with this bill, so ₹{due - value:,.2f} of earlier bills is included")
    if not pan:
        s.tds_reasons.append("No PAN of the supplier, so the higher rate applies")
    if inv.invoice_date < TDS_LIMITS_FROM:
        s.tds_reasons.append("Limits before April 2025 were different. Check them")
    if client.deducts_tds is None:
        s.tds_reasons.append("Say on the client whether it must deduct TDS")
    return due
