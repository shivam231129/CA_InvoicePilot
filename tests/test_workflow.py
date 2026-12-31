import csv
import io

import pymupdf
from openpyxl import load_workbook

from app.invoice_processing.schema import ExtractionError
from app.services import worker
from make_samples import CLIENT, CUSTOMER, SUPPLIER, invoice_pdf, photo, reverse_charge_pdf, scanned_pdf


def correct(firm, invoice, by=None, **changes):
    return (by or firm.admin).patch(f"/api/v1/invoices/{invoice['id']}",
                                    json={"version": invoice["version"], **changes})


def test_upload_reads_the_invoice(firm):
    invoice = firm.invoice(firm.client(gstin=CLIENT)["id"], invoice_pdf())
    expected = {
        "invoice_number": "INV/2025/001", "invoice_date": "2025-04-15",
        "supplier_name": "Shree Traders", "supplier_gstin": SUPPLIER,
        "buyer_name": "Demo Client Pvt Ltd", "buyer_gstin": CLIENT,
        "place_of_supply": "27-Maharashtra", "taxable_amount": "10000.00",
        "cgst_amount": "900.00", "sgst_amount": "900.00", "igst_amount": None,
        "total_amount": "11800.00", "status": "pending_review", "errors": 0}
    assert {k: invoice[k] for k in expected} == expected
    assert [h["action"] for h in invoice["history"]] == ["extracted", "uploaded"]


def test_batch_reports_each_file(firm):
    client = firm.client()["id"]
    with pymupdf.open() as pdf:
        pdf.new_page()
        locked = pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    results = firm.upload(client, ("ok.pdf", invoice_pdf()), ("..\\..\\photo.png", photo(invoice_pdf(), "PNG")),
                          ("virus.pdf", b"MZ not a pdf"), ("empty.pdf", b""),
                          ("locked.pdf", locked), ("broken.pdf", b"%PDF-1.7 rubbish"),
                          ("broken.jpg", b"\xff\xd8\xff rubbish"), ("ok2.pdf", invoice_pdf()))
    assert [bool(r["document"]) for r in results] == [True, True] + [False] * 5 + [True]
    assert results[1]["filename"] == "photo.png"
    assert "password" in results[4]["error"]


def test_scan_without_ai_is_blank_for_manual_entry(firm):
    invoice = firm.invoice(firm.client()["id"], scanned_pdf(invoice_pdf()))
    assert invoice["total_amount"] is None and invoice["errors"] >= 4


def test_preview_and_download(firm):
    data = invoice_pdf()
    document = firm.invoice(firm.client()["id"], data)["document"]["id"]
    page = firm.admin.get(f"/api/v1/documents/{document}/pages/1")
    assert page.headers["content-type"] == "image/png" and page.content.startswith(b"\x89PNG")
    assert firm.admin.get(f"/api/v1/documents/{document}/pages/2").status_code == 404
    file = firm.admin.get(f"/api/v1/documents/{document}/file")
    assert file.content == data and file.headers["content-disposition"].startswith("attachment")


def test_correction_is_recorded_and_rechecked(firm):
    invoice = firm.invoice(firm.client()["id"], invoice_pdf(total="12,800.00"))
    assert "total_mismatch" in [i["code"] for i in invoice["issues"]]
    staff = firm.member("staff")
    fixed = correct(firm, invoice, staff, total_amount="11800.00").json()
    assert fixed["status"] == "corrected" and fixed["errors"] == 0
    entry = fixed["history"][0]
    assert entry["user_name"] == "A staff"
    assert entry["details"]["corrections"] == [{
        "field": "total_amount", "label": "Invoice total", "from": "12800.00", "to": "11800.00",
        "extracted": "12800.00"}]
    assert fixed["extracted_data"]["fields"]["total_amount"] == "12800.00"  # original kept
    flagged = {i["field_name"] for i in fixed["issues"] if i["code"] == "low_confidence"}
    assert "total_amount" not in flagged and "invoice_number" in flagged


def test_stale_and_empty_corrections(firm):
    invoice = firm.invoice(firm.client()["id"], invoice_pdf())
    assert correct(firm, invoice, total_amount="11800.00").json()["version"] == 1  # no change
    assert correct(firm, invoice, supplier_name="New name").status_code == 200
    assert correct(firm, invoice, supplier_name="Old screen").status_code == 409
    assert correct(firm, firm.get(invoice["id"]), total_amount="1.234").status_code == 422


def test_line_items_can_be_edited(firm):
    invoice = firm.invoice(firm.client()["id"], invoice_pdf())
    item = {"description": "Chairs", "hsn_sac": "9401", "quantity": "4", "taxable_amount": "9000"}
    saved = correct(firm, invoice, items=[item]).json()
    assert saved["items"][0]["taxable_amount"] == "9000.00"
    assert "items_mismatch" in [i["code"] for i in saved["issues"]]
    same = correct(firm, saved, items=saved["items"]).json()
    assert same["version"] == saved["version"]
    assert correct(firm, saved, items=[]).json()["items"] == []


def test_tax_rows_and_charges_can_be_edited_and_exported(firm):
    client = firm.client()["id"]
    invoice = firm.invoice(client, invoice_pdf(total="11,950.00"))
    assert invoice["errors"] == 1
    row = {"hsn_sac": "9401", "tax_rate": "18", "taxable_amount": "10,000.00", "cgst_amount": "900",
           "sgst_amount": "900"}
    saved = correct(firm, invoice, tax_lines=[row], charges=[
        {"label": "Packing", "amount": "150", "is_taxable": False}]).json()
    assert saved["errors"] == 0 and saved["tax_lines"][0]["taxable_amount"] == "10000.00"
    assert [c["field"] for c in saved["history"][0]["details"]["corrections"]] == ["tax_lines", "charges"]
    assert firm.decide(saved, "approved").status_code == 200
    body = {"client_id": client, "include_exported": True}
    book = load_workbook(io.BytesIO(firm.admin.post(
        "/api/v1/exports", json=body | {"format": "xlsx"}).content))
    assert book["Tax rates"]["E2"].value == 18 and book["Other charges"]["F2"].value == "No"


def test_reverse_charge_is_read_and_kept_out_of_tally(firm):
    client = firm.client()["id"]
    invoice = firm.invoice(client, reverse_charge_pdf())
    assert invoice["reverse_charge"] is True and invoice["errors"] == 0
    firm.decide(invoice, "approved")
    reply = firm.admin.post("/api/v1/exports", json={"format": "tally_xml", "client_id": client})
    assert reply.status_code == 422 and "reverse charge" in reply.text


def test_approval_rules(firm):
    invoice = firm.invoice(firm.client()["id"], invoice_pdf(total="12,800.00"))
    assert firm.decide(invoice, "approved", by=firm.member("staff")).status_code == 403
    manager = firm.member("manager")
    assert firm.decide(invoice, "returned", by=manager).status_code == 400  # needs a comment
    assert firm.decide(invoice, "returned", "Check total", manager).json()["status"] == "returned"
    assert firm.decide(invoice, "approved", by=manager).status_code == 409  # still has an error
    approved = firm.decide(invoice, "approved", "Total confirmed by supplier", manager).json()
    assert approved["status"] == "approved"
    assert approved["history"][0]["details"]["accepted_errors"]
    assert correct(firm, approved, supplier_name="X").status_code == 409
    assert firm.decide(invoice, "reopened", "Mistake").json()["status"] == "pending_review"


def test_duplicates_must_be_decided(firm):
    client = firm.client()["id"]
    first = firm.invoice(client, invoice_pdf())
    second = firm.invoice(client, invoice_pdf(number="INV-2025-001"))
    match = second["duplicate_matches"][0]
    assert match["other_id"] == first["id"] and match["status"] == "open"
    assert firm.get(first["id"])["duplicates"] == 1  # shown on both
    assert firm.decide(second, "approved").status_code == 409

    url = f"/api/v1/duplicates/{match['id']}"
    assert firm.admin.post(url, json={"status": "confirmed"}).status_code == 204
    assert firm.decide(second, "approved").status_code == 409
    assert firm.decide(second, "rejected", "Duplicate").status_code == 200
    assert firm.decide(first, "approved").status_code == 200

    third = firm.invoice(client, invoice_pdf(number="INV2025001"))
    assert [m["other_id"] for m in third["duplicate_matches"]] == [first["id"]]  # not the rejected
    firm.admin.post(f"/api/v1/duplicates/{third['duplicate_matches'][0]['id']}",
                    json={"status": "dismissed"})
    kept = correct(firm, firm.get(third["id"]), place_of_supply="Maharashtra").json()
    assert [m["status"] for m in kept["duplicate_matches"]] == ["dismissed"]  # decision kept
    assert firm.decide(third, "approved").status_code == 200


def test_same_invoice_for_two_clients_is_not_a_duplicate(firm):
    firm.invoice(firm.client(name="A")["id"], invoice_pdf())
    assert firm.invoice(firm.client(name="B")["id"], invoice_pdf())["duplicate_matches"] == []


def test_failed_reading_can_be_retried_or_typed(firm, monkeypatch):
    def broken(*_):
        raise ExtractionError("The AI service is busy")

    client = firm.client()["id"]
    monkeypatch.setattr(worker.pipeline, "run", broken)
    document = firm.upload(client, ("a.pdf", invoice_pdf()))[0]["document"]["id"]

    def state():
        return firm.admin.get("/api/v1/documents").json()["documents"][0]

    assert (state()["status"], state()["error_message"]) == ("failed", "The AI service is busy")
    manual = firm.admin.post(f"/api/v1/documents/{document}/manual").json()
    assert firm.get(manual["invoice_ids"][0])["status"] == "pending_review"

    document = firm.upload(client, ("b.pdf", invoice_pdf(number="B1")))[0]["document"]["id"]
    monkeypatch.undo()
    firm.admin.post(f"/api/v1/documents/{document}/retry")
    worker.process_next()
    assert state()["status"] == "extracted"


def test_read_again_only_replaces_untouched_invoices(firm, make_firm):
    client = firm.client()["id"]
    firm.invoice(client, invoice_pdf())
    first = firm.invoice(client, invoice_pdf(number="INV-2025-001"))  # has a duplicate match
    url = f"/api/v1/documents/{first['document']['id']}/reread"
    assert make_firm().admin.post(url).status_code == 404
    assert firm.admin.post(url).status_code == 200
    assert firm.admin.post(url).status_code == 409  # already waiting
    worker.process_next()
    assert firm.admin.get(f"/api/v1/invoices/{first['id']}").status_code == 404
    documents = firm.admin.get("/api/v1/documents").json()["documents"]
    new = firm.get(next(d for d in documents if d["id"] == first["document"]["id"])["invoice_ids"][0])
    assert new["invoice_number"] == "INV-2025-001" and new["duplicates"] == 1
    correct(firm, new, supplier_name="Fixed by hand")
    assert firm.admin.post(url).status_code == 409
    assert firm.get(new["id"])["supplier_name"] == "Fixed by hand"


def test_list_filters(firm):
    client = firm.client()["id"]
    good = firm.invoice(client, invoice_pdf())
    bad = firm.invoice(client, invoice_pdf(number="ZZ-9", date="20/06/2025", total="1.00"))

    def ids(**params):
        return {i["id"] for i in firm.admin.get("/api/v1/invoices", params=params).json()["invoices"]}

    assert ids(status="open") == {good["id"], bad["id"]}
    assert ids(flag="errors") == ids(q="zz-9") == ids(date_from="2025-05-01") == {bad["id"]}
    assert ids(q="%") == ids(status="approved") == ids(flag="duplicates") == set()


def approved_pair(firm, **client_values):
    client = firm.client(gstin=CLIENT, **client_values)["id"]
    purchase = firm.invoice(client, invoice_pdf(supplier="=cmd|calc & <Sons>"))
    sale = firm.invoice(client, invoice_pdf(
        number="S-1", supplier="Demo Client Pvt Ltd", supplier_gstin=CLIENT, buyer="Garden City",
        buyer_gstin=CUSTOMER, cgst=None, igst="1,800.00", place="29-Karnataka", round_off="0.40", total="11,800.40"),
                        invoice_type="sales")
    for invoice in (purchase, sale):
        assert firm.decide(invoice, "approved").status_code == 200
    return client, purchase, sale


def test_csv_and_excel_export(firm):
    client, purchase, _ = approved_pair(firm)
    firm.invoice(client, invoice_pdf(number="NOT-APPROVED", date="01/01/2025"))
    body = {"format": "csv", "client_id": client}
    assert firm.admin.post("/api/v1/exports/preview", json=body).json() == {"count": 2}
    reply = firm.admin.post("/api/v1/exports", json=body)
    rows = list(csv.DictReader(io.StringIO(reply.content.decode("utf-8-sig"))))
    assert {r["Invoice No"] for r in rows} == {"INV/2025/001", "S-1"}
    row = next(r for r in rows if r["Type"] == "purchase")
    assert row["Supplier"].startswith("'=")  # cannot run as a formula
    assert row["Invoice Total"] == "11800.00"
    assert firm.get(purchase["id"])["status"] == "exported"

    assert firm.admin.post("/api/v1/exports", json=body).status_code == 404  # already exported
    reply = firm.admin.post("/api/v1/exports", json={"format": "xlsx", "include_exported": True})
    sheet = load_workbook(io.BytesIO(reply.content))["Invoices"]
    assert sheet.max_row == 3
    values = dict(zip([c.value for c in sheet[1]], [c.value for c in sheet[2]]))
    assert values["Taxable Value"] == 10000 and values["Reverse Charge"] == "No"
    assert [e["invoice_count"] for e in firm.admin.get("/api/v1/exports").json()] == [2, 2]


def test_dashboard_and_activity(firm):
    invoice = firm.invoice(firm.client()["id"], invoice_pdf())
    correct(firm, invoice, supplier_name="Fixed")
    board = firm.admin.get("/api/v1/dashboard").json()
    assert board["invoices"] == {"corrected": 1} and board["corrected_invoices"] == 1
    assert firm.admin.get("/api/v1/activity", params={"q": "corrected"}).json()
