"""Create made-up invoices for demos and tests: python scripts/make_samples.py

Writes to the samples folder: a normal PDF, a second copy with another filename (duplicate), one
with a wrong total, a sales invoice, a scanned PDF and a phone-style JPG.
"""

import csv
import io
import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.utils.gst import gstin_check_digit  # noqa: E402


def gstin(state: str, pan: str) -> str:
    base = f"{state}{pan}1Z"
    return base + gstin_check_digit(base)


SUPPLIER = gstin("27", "AAAPL1234C")
CLIENT = gstin("27", "AABCS5678K")
CUSTOMER = gstin("29", "AACCG9012M")


def invoice_pdf(number="INV/2025/001", date="15/04/2025", supplier="Shree Traders",
                supplier_gstin=SUPPLIER, buyer="Demo Client Pvt Ltd", buyer_gstin=CLIENT,
                taxable="10,000.00", cgst="900.00", sgst="900.00", igst=None,
                total="11,800.00", place="27-Maharashtra", round_off=None) -> bytes:
    lines = [supplier, "14 Market Road", f"GSTIN: {supplier_gstin}", "", "TAX INVOICE",
             f"Invoice No: {number}", f"Invoice Date: {date}", f"Place of Supply: {place}", "",
             f"Bill To: {buyer}", f"GSTIN: {buyer_gstin}", "",
             "Description            HSN     Qty    Rate        Amount",
             f"Office chairs          9401    4      2,500.00    {taxable}", "",
             f"Taxable Value          {taxable}"]
    if cgst:
        lines += [f"CGST @ 9%              {cgst}", f"SGST @ 9%              {sgst}"]
    if igst:
        lines += [f"IGST @ 18%             {igst}"]
    if round_off:
        lines += [f"Round Off              {round_off}"]
    lines += [f"Grand Total            {total}"]
    return pages_pdf(lines)


def pages_pdf(*pages: list[str], size: float = 11) -> bytes:
    with pymupdf.open() as pdf:
        for lines in pages:
            page = pdf.new_page()
            for n, line in enumerate(lines):
                page.insert_text((45, 70 + n * 22), line, fontname="cour", fontsize=size)
        return pdf.tobytes()


def b2b_pdf() -> bytes:
    """Two pages, two GST rates, trade discount, taxable freight, TCS and round off."""
    return pages_pdf([
        "Deccan Wholesale LLP", "Plot 8, Industrial Area, Pune", f"GSTIN: {SUPPLIER}",
        "TAX INVOICE                              Page 1 of 2", "Invoice No: DW/26-27/0482",
        "Date: 03/11/2026        Reverse Charge: No", "Place of Supply: Karnataka (29)", "",
        "Bill To: Garden City Stores", f"GSTIN: {CUSTOMER}", "",
        "Sr Description       HSN    Qty      Rate     GST%    Taxable",
        "1  Packed rice 25kg  1006   100    1,000.00    5   1,00,000.00", "",
        "Carried forward                                    1,00,000.00",
    ], [
        "Deccan Wholesale LLP    DW/26-27/0482    Page 2 of 2",
        "Brought forward                                    1,00,000.00",
        "2  Ceiling fan       8414    20    1,250.00   18     25,000.00", "",
        "Sub total                                          1,25,000.00",
        "Less: Trade discount (fans)                          5,000.00",
        "Add: Freight (GST 18%)                               2,000.00",
        "Taxable value                                      1,22,000.00", "",
        "Rate    Taxable        IGST", "5%      1,00,000.00    5,000.00",
        "18%     22,000.00      3,960.00", "Total   1,22,000.00    8,960.00", "",
        "IGST                                                 8,960.00",
        "TCS @ 0.1%                                             130.96",
        "Round off                                          (+)   0.04",
        "GRAND TOTAL                                    Rs. 1,31,091.00",
    ])


def retail_pdf() -> bytes:
    """Prices include GST; the exact tax is only in the summary."""
    return pages_pdf([
        "FRESH BASKET SUPERMARKET", "FC Road, Pune", f"GSTIN: {SUPPLIER}", "Bill No: FB-20391",
        "Date: 07.11.2026  19:42", "", "Item            Qty   MRP     Amount",
        "Shampoo 340ml    1   354.00   354.00", "Biscuits         4    26.25   105.00", "",
        "Total (inclusive of all taxes)   459.00", "", "GST SUMMARY",
        "GST%   Taxable    CGST     SGST", "18%    300.00     27.00    27.00",
        "5%     100.00      2.50     2.50", "Total  400.00     29.50    29.50", "",
        "NET PAYABLE   Rs. 459.00", "Thank you, visit again"])


def product_pdf() -> bytes:
    """Products with an IMEI, batch, expiry, free quantity, and both an MRP and a rate."""
    return pages_pdf([
        "Om Sai Traders", f"GSTIN: {SUPPLIER}", "TAX INVOICE", "Invoice No: OST/918",
        "Invoice Date: 21/11/2026", "Place of Supply: 27-Maharashtra",
        f"Bill To: Demo Client Pvt Ltd  GSTIN: {CLIENT}", "",
        "Item                 HSN    Qty+Free    MRP      Rate   GST%   Taxable",
        "Nova X5 Phone Blue   8517   2 Pcs    15,999  12,000.00  18   24,000.00",
        "  IMEI: 356789104523687, 356789104523695",
        "Paracetamol 500mg    3004   10+1 Box    120     80.00   5       800.00",
        "  Batch: PCM2291  Exp: 08/2028", "",
        "Taxable Value         24,800.00", "CGST                   2,180.00",
        "SGST                   2,180.00", "Grand Total           29,160.00"], size=10)


def supply_pdf() -> bytes:
    return pages_pdf([
        "Anand Provision Stores", f"GSTIN: {SUPPLIER}", "BILL OF SUPPLY",
        "Composition taxable person, not eligible to collect tax on supplies", "Bill No: 114",
        "Date: 12-Nov-26", "", f"Bill To: Demo Client Pvt Ltd   GSTIN: {CLIENT}", "",
        "Tea powder    5 Kg    420.50    2,102.50", "", "Sub Total             2,102.50",
        "Round off             (+) 0.50", "Grand Total           2,103.00"])


def unregistered_pdf() -> bytes:
    return pages_pdf([
        "Raju Carpentry Works", "Near Bus Stand, Nashik", "CASH MEMO     No. 58", "Dt. 05/12/26", "",
        "To: Demo Client", "", "Repair of 3 tables     1,500", "Polish                   650", "",
        "Total                2,150/-"])


def reverse_charge_pdf() -> bytes:
    return pages_pdf([
        "Sahyadri Roadlines", f"GSTIN: {SUPPLIER}", "TAX INVOICE", "Invoice No: SR-771",
        "Invoice Date: 18/10/2026", "Place of Supply: 27-Maharashtra", "",
        "Bill To: Demo Client Pvt Ltd", f"GSTIN: {CLIENT}", "",
        "Goods transport service   SAC 9965            8,000.00", "", "Taxable Value          8,000.00",
        "Tax payable on reverse charge: Yes", "GST @ 5% to be paid by the recipient",
        "Grand Total            8,000.00"])


def faded(pdf: bytes, angle: float = 5) -> bytes:
    """A pale, tilted, slightly blurred photo."""
    with Image.open(io.BytesIO(photo(pdf, "PNG", angle))) as image:
        pale = Image.eval(image.convert("L"), lambda v: 150 + v * 80 // 255)
        out = io.BytesIO()
        pale.filter(ImageFilter.GaussianBlur(0.8)).convert("RGB").save(out, "JPEG", quality=60)
        return out.getvalue()


def photo(pdf: bytes, fmt: str = "JPEG", angle: float = 0) -> bytes:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        png = doc[0].get_pixmap(dpi=130).tobytes("png")
    out = io.BytesIO()
    image = Image.open(io.BytesIO(png)).convert("RGB")
    image.rotate(angle, expand=True, fillcolor="#777").save(out, fmt)
    return out.getvalue()


def scanned_pdf(pdf: bytes) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, stream=photo(pdf, angle=0.7))
        return doc.tobytes()


TRUTH_FIELDS = ("supplier_gstin", "buyer_gstin", "invoice_number", "invoice_date", "taxable_amount",
                "discount_amount", "cgst_amount", "sgst_amount", "igst_amount", "tcs_amount",
                "round_off_amount", "total_amount", "document_type")
_LOCAL = {"supplier_gstin": SUPPLIER, "buyer_gstin": CLIENT}
_KONKAN = _LOCAL | {"invoice_number": "KE-2291", "invoice_date": "2025-04-22",
                    "taxable_amount": "5000.00", "cgst_amount": "450.00", "sgst_amount": "450.00",
                    "total_amount": "5900.00"}
_SHREE = _LOCAL | {"taxable_amount": "10000.00", "cgst_amount": "900.00", "sgst_amount": "900.00"}
TRUTH = [
    _SHREE | {"file": "purchase-clean.pdf", "invoice_number": "INV/2025/001",
              "invoice_date": "2025-04-15", "total_amount": "11800.00"},
    # The wrong total is what the invoice prints, so it is the correct reading.
    _SHREE | {"file": "purchase-wrong-total.pdf", "invoice_number": "INV/2025/017",
              "invoice_date": "2025-05-02", "total_amount": "12800.00"},
    {"file": "sales-interstate.pdf", "supplier_gstin": CLIENT, "buyer_gstin": CUSTOMER,
     "invoice_number": "S-101", "invoice_date": "2025-05-10", "taxable_amount": "10000.00",
     "igst_amount": "1800.00", "total_amount": "11800.00"},
    _KONKAN | {"file": "purchase-scanned.pdf"},
    _KONKAN | {"file": "purchase-photo.jpg"},
    {"file": "b2b-two-page.pdf", "supplier_gstin": SUPPLIER, "buyer_gstin": CUSTOMER,
     "invoice_number": "DW/26-27/0482", "invoice_date": "2026-11-03", "taxable_amount": "122000.00",
     "discount_amount": "5000.00", "igst_amount": "8960.00", "tcs_amount": "130.96",
     "round_off_amount": "0.04", "total_amount": "131091.00"},
    _LOCAL | {"file": "b2b-faded-photo.jpg", "invoice_number": "MT/1189", "invoice_date": "2026-10-09",
              "taxable_amount": "125410.60", "cgst_amount": "11286.95", "sgst_amount": "11286.95",
              "round_off_amount": "0.50", "total_amount": "147985.00"},
    _LOCAL | {"file": "b2b-reverse-charge.pdf", "invoice_number": "SR-771",
              "invoice_date": "2026-10-18", "taxable_amount": "8000.00", "total_amount": "8000.00"},
    {"file": "retail-inclusive.pdf", "supplier_gstin": SUPPLIER, "invoice_number": "FB-20391",
     "invoice_date": "2026-11-07", "taxable_amount": "400.00", "cgst_amount": "29.50",
     "sgst_amount": "29.50", "total_amount": "459.00", "document_type": "retail_receipt"},
    _LOCAL | {"file": "bill-of-supply.pdf", "invoice_number": "114", "invoice_date": "2026-11-12",
              "taxable_amount": "2102.50", "round_off_amount": "0.50", "total_amount": "2103.00",
              "document_type": "bill_of_supply"},
    _LOCAL | {"file": "product-bill.pdf", "invoice_number": "OST/918", "invoice_date": "2026-11-21",
              "taxable_amount": "24800.00", "cgst_amount": "2180.00", "sgst_amount": "2180.00",
              "total_amount": "29160.00"},
    {"file": "unregistered-photo.jpg", "invoice_number": "58", "invoice_date": "2026-12-05",
     "total_amount": "2150.00", "document_type": "unregistered_bill"},
]


def main() -> None:
    folder = Path(__file__).resolve().parents[1] / "samples"
    folder.mkdir(exist_ok=True)
    clean = invoice_pdf()
    other = invoice_pdf(number="KE-2291", date="22/04/2025", supplier="Konkan Electricals",
                        taxable="5,000.00", cgst="450.00", sgst="450.00", total="5,900.00")
    files = {
        "purchase-clean.pdf": clean,
        "purchase-duplicate.pdf": invoice_pdf(number="INV-2025-001"),
        "purchase-wrong-total.pdf": invoice_pdf(number="INV/2025/017", date="02/05/2025",
                                                total="12,800.00"),
        "sales-interstate.pdf": invoice_pdf(
            number="S-101", date="10/05/2025", supplier="Demo Client Pvt Ltd",
            supplier_gstin=CLIENT, buyer="Garden City Stores", buyer_gstin=CUSTOMER, cgst=None,
            sgst=None, igst="1,800.00", place="29-Karnataka"),
        "purchase-scanned.pdf": scanned_pdf(other),
        "purchase-photo.jpg": photo(other, angle=3),
        "b2b-two-page.pdf": b2b_pdf(),
        "b2b-faded-photo.jpg": faded(invoice_pdf(
            number="MT/1189", date="09/10/2026", supplier="Malhar Textiles", taxable="1,25,410.60",
            cgst="11,286.95", sgst="11,286.95", total="1,47,985.00", round_off="0.50")),
        "b2b-reverse-charge.pdf": reverse_charge_pdf(),
        "retail-inclusive.pdf": retail_pdf(),
        "bill-of-supply.pdf": supply_pdf(),
        "product-bill.pdf": product_pdf(),
        "unregistered-photo.jpg": faded(unregistered_pdf(), angle=4),
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
        print("samples/" + name)
    with (folder / "truth.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, ["file", *TRUTH_FIELDS], restval="")
        writer.writeheader()
        writer.writerows({"document_type": "invoice", **row} for row in TRUTH)
    print("samples/truth.csv (the correct values, for scripts/evaluate.py)")
    print(f"\nFor matching GSTINs, create the demo client with GSTIN {CLIENT}")


if __name__ == "__main__":
    main()
