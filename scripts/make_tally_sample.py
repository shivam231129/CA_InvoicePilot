"""Write made-up Tally files to samples\\tally, for trying the import in a test company.

    backend\\.venv\\Scripts\\python scripts\\make_tally_sample.py

Follow docs\\TALLY_TEST.md. The files are built by the same code as the app's Tally export.
Dates are the 1st and 2nd of the month, because Educational Mode accepts only a few days.
"""

import sys
import uuid
from datetime import date
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "scripts")]
from app.models import Client, Invoice, InvoiceCharge, InvoiceTaxLine, TallyParty  # noqa: E402
from app.services import tally  # noqa: E402
from make_samples import CLIENT, CUSTOMER, SUPPLIER  # noqa: E402

FIRST, SECOND = date(2026, 12, 1), date(2026, 12, 2)


def money(**values) -> dict:
    return {f"{name}_amount": D(value) for name, value in values.items()}


def build() -> tuple[list, dict]:
    """(rows, lists) in the shape the export code takes."""
    client = Client(name="InvoicePilot Test", tally_ledgers={})
    own = {"buyer_name": client.name, "buyer_gstin": CLIENT, "place_of_supply": "27-Maharashtra"}
    invoices = [
        # Special characters, two GST rates, and a round off that is deducted.
        Invoice(invoice_type="purchase", invoice_number="AB/101", invoice_date=FIRST, **own,
                supplier_name='M/s A & B "Super" <Traders>', supplier_gstin=SUPPLIER,
                **money(taxable="3000.35", cgst="140.01", sgst="140.01", round_off="-0.37",
                        total="3280.00")),
        # From another state: IGST, freight after tax, TCS, and a round off that is added.
        Invoice(invoice_type="purchase", invoice_number="101", invoice_date=SECOND, **own,
                supplier_name="Bengaluru Components", supplier_gstin=CUSTOMER,
                **money(taxable="10000.00", igst="1800.00", tcs="11.80", round_off="0.20",
                        total="11912.00")),
        # The same bill number from another supplier, without a GSTIN and without GST.
        Invoice(invoice_type="purchase", invoice_number="101", invoice_date=SECOND, **own,
                supplier_name="Raju Carpentry", document_type="unregistered_bill",
                **money(taxable="2150.00", total="2150.00")),
        Invoice(invoice_type="sales", invoice_number="S-1", invoice_date=SECOND,
                supplier_name=client.name, supplier_gstin=CLIENT, buyer_name="Garden City Stores", place_of_supply="29-Karnataka",
                **money(taxable="5000.50", igst="900.09", round_off="0.41", total="5901.00")),
    ]
    for number, invoice in enumerate(invoices):
        invoice.id = uuid.uuid5(uuid.NAMESPACE_URL, f"invoicepilot-sample-{number}")
        invoice.currency, invoice.reverse_charge = "INR", False
        invoice.document_type = invoice.document_type or "invoice"
    lists = {
        "items": {},
        "tax_lines": {invoices[0].id: [
            InvoiceTaxLine(line_number=1, tax_rate=D(5), **money(taxable="2000.35", cgst="50.01", sgst="50.01")),
            InvoiceTaxLine(line_number=2, tax_rate=D(18),
                           **money(taxable="1000.00", cgst="90.00", sgst="90.00"))]},
        "charges": {invoices[1].id: [
            InvoiceCharge(line_number=1, label="Freight", amount=D("100.00"), is_taxable=False)]},
    }
    return [(i, client) for i in invoices], lists


def files() -> dict[str, bytes]:
    plan = tally.plan(*build())
    if plan.skipped:
        raise SystemExit(plan.skipped)
    parties = {}
    for v in plan.vouchers:
        sale = v.invoice.invoice_type == "sales"
        parties[v.party_key] = TallyParty(
            party_name=v.party_name, gstin=v.party_gstin, ledger_name=v.party_name,
            parent_group=tally.DEBTORS if sale else tally.CREDITORS, in_tally=False)
    accounts = {ledger: role for v in plan.vouchers for role, ledger, _ in v.lines if role != "party"}
    return {
        "1-masters.xml": tally.masters_xml(list(parties.values()), accounts, FIRST),
        "2-vouchers.xml": tally.vouchers_xml(
            plan.vouchers, {k: p.ledger_name for k, p in parties.items()}),
    }


if __name__ == "__main__":
    folder = ROOT / "samples" / "tally"
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files().items():
        (folder / name).write_bytes(content)
        print(folder / name)
