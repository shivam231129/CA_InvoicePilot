"""PDFs that hold several bills: finding each bill, reading it alone, and accounting for every page."""

import pymupdf
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.invoice_processing import claude_engine, ocr, page_groups
from app.invoice_processing.schema import ExtractionError
from app.models import AuditLog, Document, DocumentPage, Invoice, PageGroup
from app.services import bundles, storage, worker
from make_samples import (
    CUSTOMER, SUPPLIER, b2b_pdf, gstin, invoice_pdf, pages_pdf, photo, product_pdf, retail_pdf, supply_pdf, unregistered_pdf)

TERMS = ["TERMS AND CONDITIONS", "Goods once sold will not be taken back or exchanged.", "Interest at 24% on late payment."]
BLANK = [""]


def join(*parts) -> bytes:
    """Each part is a PDF, or the lines of one page."""
    with pymupdf.open() as out:
        for part in parts:
            with pymupdf.open(stream=part if isinstance(part, bytes) else pages_pdf(part), filetype="pdf") as pdf:
                out.insert_pdf(pdf)
        return out.tobytes()


def bills(count, first=1):
    return [invoice_pdf(number=f"INV/2025/{n:03}", date=f"{(n - 1) % 28 + 1:02}/04/2025") for n in range(first, first + count)]


def grouped(data):
    """([pages of each bill], {page: reason} of the unknown pages, {bill: reasons})"""
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        texts = [p.get_text("text", sort=True) for p in pdf]
    pages = []
    for n, text in enumerate(texts, 1):
        lines = [ocr.Line(t.strip(), 0.99, None) for t in text.splitlines() if t.strip()]
        pages.append((n, ocr.Page(n, lines, b"", text=text, is_blank=not lines, is_exact=True)))
    groups, places = page_groups.find_groups(pages)
    assert [p.page for p in places] == list(range(1, len(texts) + 1))  # every page once, in order
    assert sorted(n for g in groups for n in g.pages) == [p.page for p in places if p.group is not None]
    return [g.pages for g in groups], {p.page: p.reason for p in places if p.group is None}, {
        n: g.reasons for n, g in enumerate(groups, 1) if g.reasons}


# --- finding the bills ---
def test_bills_of_one_page_each():
    assert grouped(join(*bills(3), retail_pdf(), product_pdf(), supply_pdf(), unregistered_pdf())) == (
        [[1], [2], [3], [4], [5], [6], [7]], {}, {})


def test_a_bill_of_two_pages_stays_together_among_others():
    assert grouped(join(*bills(1), b2b_pdf(), retail_pdf())) == ([[1], [2, 3], [4]], {}, {})


def test_a_continuation_without_page_numbers_is_joined():
    first = ["Shree Traders", f"GSTIN: {SUPPLIER}", "TAX INVOICE", "Invoice No: LONG/77", "Date: 01/05/2025",
             "Chairs  1,000.00", "Continued on next page"]
    second = ["Tables  2,000.00", "Grand Total   3,540.00"]
    assert grouped(join(first, second, *bills(1))) == ([[1, 2], [3]], {}, {})


def test_the_bill_number_alone_does_not_decide():
    page = lambda number, *more: ["Item  Qty  Amount", f"Invoice No: {number}", "Chairs  1,000.00", *more]  # noqa: E731
    pages, _, doubts = grouped(join(["Shree Traders", *page("A-100")], page("A-108")))
    assert pages == [[1], [2]] and "Only the bill number" in doubts[2][0]
    # The same number from another seller is another bill.
    other = gstin("29", "AACCG9012M")
    pages, _, doubts = grouped(join(invoice_pdf(number="101"), invoice_pdf(number="101", supplier="Garden Stores", supplier_gstin=other)))
    assert pages == [[1], [2]] and doubts == {}


def test_copies_and_distant_pages_are_marked_not_merged_in_silence():
    pages, _, doubts = grouped(join(*bills(1), *bills(1)))
    assert pages == [[1, 2]] and "second copy" in doubts[1][0]
    pages, _, doubts = grouped(join(*bills(2), *bills(1)))
    assert pages == [[1], [2], [3]] and "same bill number as page 1" in doubts[3][0]


def test_a_missing_page_is_noticed():
    with pymupdf.open(stream=b2b_pdf(), filetype="pdf") as pdf:
        pdf.delete_page(1)
        first = pdf.tobytes()
    with pymupdf.open(stream=b2b_pdf(), filetype="pdf") as pdf:
        pdf.delete_page(0)
        second = pdf.tobytes()
    pages, _, doubts = grouped(join(first, *bills(1)))
    assert pages == [[1], [2]] and "page 1 of 2" in doubts[1][0]
    pages, _, doubts = grouped(join(*bills(1), second))
    assert pages == [[1], [2]] and "page before it was not found" in doubts[2][0]


def test_print_job_page_numbers_do_not_join_different_bills():
    numbered = [["Shree Traders", f"GSTIN: {SUPPLIER}", "TAX INVOICE", f"Page {n} of 3", f"Invoice No: Z/{n}",
                 f"Date: 0{n}/05/2025", "Grand Total 100.00"] for n in (1, 2, 3)]
    assert grouped(join(*numbered)) == ([[1], [2], [3]], {}, {})


def test_a_misread_number_on_the_next_page_is_joined_but_marked():
    first = ["Shree Traders", "TAX INVOICE   Page 1 of 2", "Invoice No: KE-22910", "Chairs  1,000.00"]
    second = ["Shree Traders   Page 2 of 2", "Invoice No: RE-22910", "Grand Total  1,180.00"]
    pages, _, doubts = grouped(join(first, second))
    assert pages == [[1, 2]] and "bill number looks different" in doubts[1][0]


def test_unknown_blank_and_unclear_pages():
    pages, unknown, doubts = grouped(join(*bills(1), TERMS, BLANK, *bills(1, 2), ["12"]))
    assert pages == [[1], [4]] and doubts == {} and set(unknown) == {2, 3, 5}
    assert "blank" in unknown[3] and "too little text" in unknown[5]
    smudged = ocr.Page(1, [ocr.Line("lnvo1ce ~~ 12", 0.3, None)] * 5, b"", text="lnvo1ce ~~ 12")
    groups, places = page_groups.find_groups([(1, smudged), (2, None)])
    assert [g.pages for g in groups] == [[1], [2]] and not any(p.sure for p in places)  # Vision reads them, staff check


@pytest.mark.parametrize(("text", "number"), [
    ("Invoice No: MEH/ POS / 00981   Date: 1/4/25", "MEHPOS00981"), ("Invoice No.   Dated\nKE-22/91   1-Apr-26", "KE2291"),
    ("CASH MEMO     No. 58", "58"), ("Bill No : 114", "114"), ("Invoice Date: 01/04/2025", ""), ("Thank you for the bill", ""),
    ("Credit Note No: CN/9\nAgainst Invoice No: A/1", "CN9")])
def test_bill_number_on_a_page(text, number):
    assert page_groups.signs_of(text).number == number


# --- through the upload, the worker and the database ---
def send(firm, data, client=None):
    client = client or firm.client()["id"]
    document = firm.upload(client, ("bundle.pdf", data))[0]["document"]["id"]
    return document, view(firm, document)


def view(firm, document):
    reply = firm.admin.get(f"/api/v1/documents/{document}/pages")
    assert reply.status_code == 200, reply.text
    return reply.json()


def change(firm, document, bills, by=None, version=None, **more):
    version = view(firm, document)["version"] if version is None else version
    reply = (by or firm.admin).put(f"/api/v1/documents/{document}/pages", json={"version": version, "bills": bills, **more})
    while worker.process_next():
        pass
    return reply


def shape(data):
    return [b["pages"] for b in data["bills"]]


def settled(data):
    """Every page of the file is in exactly one place."""
    s = data["summary"]
    assert [p["page_number"] for p in data["pages"]] == list(range(1, s["total_pages"] + 1))
    placed = [n for b in data["bills"] for n in b["pages"]] + s["unidentified"] + s["not_a_bill"]
    assert sorted(placed) == list(range(1, s["total_pages"] + 1)) and s["not_processed"] == []
    return s


def test_a_mixed_bundle(firm):
    document, data = send(firm, join(*bills(1), b2b_pdf(), retail_pdf(), TERMS, BLANK))
    s = settled(data)
    assert shape(data) == [[1], [2, 3], [4]] and data["document"]["status"] == "extracted"
    assert (s["total_pages"], s["pages_read"], s["invoices_detected"], s["pages_in_invoices"]) == (6, 6, 3, 4)
    assert s["unidentified"] == [5, 6] and s["failures"] == 0 and s["problems"] == ["In no bill yet: page 5, 6"]
    invoices = [b["invoices"][0] for b in data["bills"]]
    assert [i["invoice_number"] for i in invoices] == ["INV/2025/001", "DW/26-27/0482", "FB-20391"]
    assert invoices[1]["total_amount"] == "131091.00"  # printed on its second page
    invoice = firm.get(invoices[1]["id"])
    order = [firm.get(i)["page_numbers"] for i in invoice["document"]["invoice_ids"]]
    assert order == sorted(order) and [2, 3] in order  # "Next" follows the pages of the file
    assert invoice["page_numbers"] == [2, 3] and invoice["document"]["id"] == document and len(invoice["document"]["invoice_ids"]) == 3
    row = firm.admin.get("/api/v1/documents").json()["documents"][0]
    assert (row["pages_read"], row["to_check"], len(row["invoice_ids"])) == (6, 2, 3)
    history = [h["action"] for h in invoice["history"]]
    assert "extracted" in history and "pages_grouped" in history


def test_a_hundred_pages_lose_nothing(firm):
    data = send(firm, join(*bills(100)))[1]
    s = settled(data)
    assert s["invoices_detected"] == s["pages_in_invoices"] == 100 and s["problems"] == []
    assert len({b["invoices"][0]["invoice_number"] for b in data["bills"]}) == 100
    too_long = firm.admin.post("/api/v1/documents", data={"client_id": data["document"]["client_id"]},
                               files=[("files", ("b.pdf", join(*bills(101))))]).json()[0]
    assert "101 pages; the limit is 100" in too_long["error"]


def test_file_size_limits(firm, monkeypatch):
    client = firm.client()["id"]
    monkeypatch.setattr(get_settings(), "max_file_mb", 0)
    monkeypatch.setattr(get_settings(), "max_pdf_mb", 1)
    results = firm.upload(client, ("a.pdf", photo(invoice_pdf(), "PNG")), ("a.pdf", invoice_pdf()), ("b.pdf", invoice_pdf() + b" " * 2**20))
    assert ["error" in r and r["error"] for r in results] == [
        "The file is larger than 0 MB", None, "The file is larger than 1 MB"]


def test_one_page_files_are_read_as_before(firm):
    client = firm.client()["id"]
    invoice = firm.invoice(client, invoice_pdf())
    assert invoice["page_group_id"] is None and invoice["page_numbers"] == []
    data = view(firm, invoice["document"]["id"])
    assert data["pages"] == [] == data["bills"] and data["document"]["status"] == "extracted"
    assert change(firm, invoice["document"]["id"], [[1]]).status_code == 409
    assert firm.decide(invoice, "approved", "Checked").status_code == 200


def test_each_bill_is_sent_to_the_ai_on_its_own(firm, monkeypatch):
    monkeypatch.setattr(get_settings(), "extraction_engine", "claude")
    sent, vision = [], []
    from test_claude_engine import reading
    from app.invoice_processing.schema import ExtractionResult

    def result(number):
        found = ExtractionResult.model_validate_json(reading(invoice_number=number))
        found._model = "test"
        return found

    def extract_text(text, usage):
        sent.append(text)
        return result(f"N-{len(sent)}")

    monkeypatch.setattr(claude_engine, "extract_text", extract_text)
    monkeypatch.setattr(claude_engine, "reading_issues", lambda _: [])
    real = ocr.read_page

    def read_page(data, number):
        page = real(data, number)
        return ocr.Page(number, [ocr.Line(x.text, .3, None) for x in page.lines], b"", text=page.text) if number == 4 else page

    monkeypatch.setattr(ocr, "read_page", read_page)
    monkeypatch.setattr(claude_engine, "extract_document", lambda content, usage: vision.append(content) or result("V-1"))
    document, data = send(firm, join(*bills(1), b2b_pdf(), retail_pdf()))
    assert len(sent) == 2 and "INV/2025/001" in sent[0] and "DW/26-27" not in sent[0]
    assert "--- Page 2 ---" in sent[1] and "--- Page 3 ---" in sent[1] and "INV/2025" not in sent[1]
    assert len(vision) == 1 and vision[0][0]["type"] == "document"  # only the unclear page, as a file of one page
    pdf = __import__("base64").b64decode(vision[0][0]["source"]["data"])
    assert storage.inspect_file(pdf)[1] == 1 and "FRESH BASKET" in storage.pdf_text(pdf)
    assert data["bills"][2]["certainty"] == "check"
    assert firm.admin.get("/api/v1/dashboard").json()["ocr"] == {"processed": 3, "used_vision": 1}
    with Session(get_engine()) as db:
        logs = [d["processing"] for d in db.scalars(select(AuditLog.details).where(
            AuditLog.details["processing"]["document_id"].astext == document))]
    assert sorted(x["page_numbers"] for x in logs) == [[1], [2, 3], [4]] and SUPPLIER not in str(logs)


def test_one_failed_bill_does_not_lose_the_others(firm, monkeypatch):
    from app.invoice_processing import pipeline
    real, broken = pipeline.run, [True]

    def run(engine, data, mime, log, usage=None, pages=None):
        if broken[0] and log["page_numbers"] == [2]:
            raise ExtractionError("The AI service is busy")
        return real(engine, data, mime, log, usage, pages)

    monkeypatch.setattr(pipeline, "run", run)
    document, data = send(firm, join(*bills(3)))
    assert [b["status"] for b in data["bills"]] == ["extracted", "failed", "extracted"]
    assert data["summary"]["failures"] == 1 and data["document"]["status"] == "extracted"
    assert "1 bill could not be read" in data["document"]["error_message"] and data["bills"][1]["error_message"] == "The AI service is busy"
    kept = data["bills"][0]["invoices"][0]["id"]
    url = f"/api/v1/documents/{document}/bills/{data['bills'][1]['id']}"
    assert firm.admin.post(f"{url}/reread").json()["document"]["status"] == "processing"
    while worker.process_next():
        pass
    assert view(firm, document)["bills"][1]["status"] == "failed"
    assert firm.admin.post(f"{url}/manual").json()["bills"][1]["invoices"][0]["invoice_number"] is None
    broken[0] = False
    assert firm.admin.post(f"{url}/reread").status_code == 200
    while worker.process_next():
        pass
    data = view(firm, document)
    assert settled(data)["problems"] == [] and data["document"]["error_message"] is None
    assert data["bills"][1]["invoices"][0]["invoice_number"] == "INV/2025/002" and data["bills"][0]["invoices"][0]["id"] == kept


def test_when_every_bill_fails_the_file_can_be_tried_again(firm, monkeypatch):
    from app.invoice_processing import pipeline
    real = pipeline.run
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: (_ for _ in ()).throw(ExtractionError("Down")))
    document, data = send(firm, join(*bills(2)))
    assert data["document"]["status"] == "failed" and data["summary"]["failures"] == 2
    assert firm.admin.post(f"/api/v1/documents/{document}/manual").status_code == 409
    monkeypatch.setattr(pipeline, "run", real)
    monkeypatch.setattr(ocr, "read_page", lambda *_: 1 / 0)  # the saved OCR is used again
    assert firm.admin.post(f"/api/v1/documents/{document}/retry").status_code == 200
    while worker.process_next():
        pass
    data = view(firm, document)
    assert data["document"]["status"] == "extracted" and settled(data)["failures"] == 0


def test_a_page_whose_ocr_fails_is_kept(firm, monkeypatch):
    real = ocr.read_page
    monkeypatch.setattr(ocr, "read_page", lambda data, n: 1 / 0 if n == 2 else real(data, n))
    data = send(firm, join(*bills(3)))[1]
    s = settled(data)
    assert s["ocr_failed"] == [2] and s["pages_read"] == 2 and data["bills"][1]["certainty"] == "check"


def test_a_restart_carries_on_where_it_stopped(firm, monkeypatch):
    client, real, read = firm.client()["id"], ocr.read_page, []

    def stops(data, number):
        if number == 3:
            raise KeyboardInterrupt  # the server is stopped during page 3
        return real(data, number)

    monkeypatch.setattr(ocr, "read_page", stops)
    with pytest.raises(KeyboardInterrupt):
        firm.upload(client, ("bundle.pdf", join(*bills(4))))
    document = firm.admin.get("/api/v1/documents").json()["documents"][0]
    assert document["status"] == "processing" and document["pages_read"] == 2
    monkeypatch.setattr(ocr, "read_page", lambda data, n: read.append(n) or real(data, n))
    worker.recover_interrupted()
    assert worker.process_next() and read == [3, 4]
    with Session(get_engine()) as db:  # stopped again, while a bill was being read
        first = db.scalar(select(PageGroup.id).where(PageGroup.document_id == document["id"], PageGroup.position == 1))
        db.execute(update(PageGroup).where(PageGroup.id == first).values(status="processing"))
        db.commit()
    worker.recover_interrupted()
    while worker.process_next():
        pass
    data = view(firm, document["id"])
    assert settled(data)["invoices_detected"] == 4 == len(data["document"]["invoice_ids"]) and read == [3, 4]


def test_a_long_file_does_not_hold_up_single_bills(firm):
    client = firm.client()["id"]
    with worker._one_bundle:  # another thread is splitting a long file
        results = firm.upload(client, ("long.pdf", join(*bills(3))), ("one.pdf", invoice_pdf(number="ONE")))
        states = {d["id"]: d["status"] for d in firm.admin.get("/api/v1/documents").json()["documents"]}
        assert [states[r["document"]["id"]] for r in results] == ["uploaded", "extracted"]
    while worker.process_next():
        pass
    assert shape(view(firm, results[0]["document"]["id"])) == [[1], [2], [3]]


# --- corrections by staff ---
def test_staff_correct_the_grouping(firm):
    document, data = send(firm, join(*bills(3), TERMS, BLANK))
    kept = data["bills"][0]["invoices"][0]["id"]
    staff = firm.member("staff")
    assert change(firm, document, [[1], [2, 4], [3]], by=staff, not_a_bill=[5]).status_code == 200
    data = view(firm, document)
    s = settled(data)
    assert shape(data) == [[1], [2, 4], [3]] and s["not_a_bill"] == [5] and s["problems"] == []
    assert data["bills"][0]["invoices"][0]["id"] == kept  # an unchanged bill is not read again
    assert data["bills"][1]["certainty"] == "confirmed" and data["document"]["error_message"] is None
    log = next(a for a in firm.admin.get("/api/v1/activity").json() if a["action"] == "pages_regrouped")
    assert log["details"]["before"]["bills"] == [[1], [2], [3]] and log["details"]["after"] == {"bills": [[1], [2, 4], [3]], "not_a_bill": [5]}
    # A page that is left out goes back to "check"; it does not disappear.
    assert change(firm, document, [[1], [2], [3]]).status_code == 200
    assert settled(view(firm, document))["unidentified"] == [4, 5]


def test_wrong_groupings_are_refused(firm):
    document, data = send(firm, join(*bills(3)))
    for wrong in ([[1], [1, 2], [3]], [[1, 1], [2], [3]], [[1], [], [2, 3]], [[1], [2], [9]]):
        assert change(firm, document, wrong).status_code == 400, wrong
    assert change(firm, document, [[1], [2], [3]], not_a_bill=[3]).status_code == 400
    assert change(firm, document, [[1, 2], [3]], version=7).status_code == 409
    assert shape(view(firm, document)) == [[1], [2], [3]] and view(firm, document)["version"] == 0


def test_work_and_approvals_are_protected(firm):
    document, data = send(firm, join(*bills(3)))
    first, second = (firm.get(b["invoices"][0]["id"]) for b in data["bills"][:2])
    assert firm.decide(first, "approved", "Checked").status_code == 200
    edited = firm.admin.patch(f"/api/v1/invoices/{second['id']}", json={"version": 1, "supplier_name": "New name"})
    assert edited.status_code == 200
    assert "Reopen" in change(firm, document, [[1, 2], [3]]).json()["error"]["message"]
    assert change(firm, document, [[1, 2], [3]], discard_changes=True).status_code == 409  # approved stays
    assert "already worked" in change(firm, document, [[1], [2, 3]]).json()["error"]["message"]
    assert firm.get(second["id"])["supplier_name"] == "New name"
    assert change(firm, document, [[1], [2, 3]], discard_changes=True).status_code == 200
    assert shape(view(firm, document)) == [[1], [2, 3]] and firm.get(first["id"])["status"] == "approved"
    assert firm.admin.post(f"/api/v1/documents/{document}/reread").status_code == 409


def test_uncertain_pages_must_be_confirmed_before_approval(firm):
    document, data = send(firm, join(*bills(1), *bills(1)))  # two copies
    bill = data["bills"][0]
    invoice = firm.get(bill["invoices"][0]["id"])
    assert bill["certainty"] == "check" and "pages_uncertain" in [i["code"] for i in invoice["issues"]]
    refused = firm.decide(invoice, "approved", "Checked")
    assert refused.status_code == 409 and "Check its pages first" in refused.json()["error"]["message"]
    data = firm.admin.post(f"/api/v1/documents/{document}/bills/{bill['id']}/confirm").json()
    assert data["bills"][0]["certainty"] == "confirmed" and data["summary"]["problems"] == []
    assert "pages_uncertain" not in [i["code"] for i in firm.get(invoice["id"])["issues"]]
    assert firm.decide(invoice, "approved", "Checked").status_code == 200


def test_checks_still_run_on_every_bill(firm):
    client = firm.client()["id"]
    firm.invoice(client, bills(1)[0])
    data = send(firm, join(*bills(1), invoice_pdf(number="BAD/1", total="12,800.00")), client)[1]
    repeated, wrong = (firm.get(b["invoices"][0]["id"]) for b in data["bills"])
    assert repeated["duplicates"] == 1 and "total_mismatch" in [i["code"] for i in wrong["issues"]]


def test_reading_a_bundle_again_and_deleting_it(firm):
    document, data = send(firm, join(*bills(2), TERMS))
    assert firm.admin.post(f"/api/v1/documents/{document}/reread").status_code == 200
    while worker.process_next():
        pass
    again = view(firm, document)
    assert shape(again) == [[1], [2]] and settled(again) and len(again["document"]["invoice_ids"]) == 2
    assert firm.member("staff").delete(f"/api/v1/documents/{document}").status_code == 403
    assert firm.admin.delete(f"/api/v1/documents/{document}").status_code == 204
    with Session(get_engine()) as db:
        for model in (DocumentPage, PageGroup, Invoice):
            assert db.scalar(select(func.count()).select_from(model).where(model.document_id == document)) == 0


def test_other_firms_see_nothing(firm, make_firm):
    document, data = send(firm, join(*bills(2)))
    other, bill = make_firm(), data["bills"][0]["id"]
    url = f"/api/v1/documents/{document}"
    assert other.admin.get(f"{url}/pages").status_code == 404
    assert other.admin.put(f"{url}/pages", json={"version": 0, "bills": [[1, 2]]}).status_code == 404
    for action in ("confirm", "reread", "manual"):
        assert other.admin.post(f"{url}/bills/{bill}/{action}").status_code == 404
    mine = send(other, join(*bills(2)))[0]  # its own file, with another firm's bill
    assert other.admin.post(f"/api/v1/documents/{mine}/bills/{bill}/confirm").status_code == 404
    assert shape(view(firm, document)) == [[1], [2]]


def test_the_database_itself_refuses_a_page_in_two_places(firm):
    document, _ = send(firm, join(*bills(2)))
    with Session(get_engine()) as db:
        page = db.scalar(select(DocumentPage).where(DocumentPage.document_id == document, DocumentPage.page_number == 1))
        db.add(DocumentPage(firm_id=page.firm_id, document_id=page.document_id, page_number=1, ocr_status="read",
                            ocr_lines=[], ocr_confidence=1, is_exact=False, rotation=0))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
        with pytest.raises(IntegrityError):  # in a bill, but without saying which
            db.execute(update(DocumentPage).where(DocumentPage.document_id == document).values(group_id=None))


def test_a_lost_page_would_be_reported(firm):
    document, _ = send(firm, join(*bills(3)))
    with Session(get_engine()) as db:
        db.execute(DocumentPage.__table__.delete().where(DocumentPage.document_id == document, DocumentPage.page_number == 2))
        row = db.get_one(Document, document)
        bundles.finish(db, row)
        assert "Not read at all: page 2" in row.error_message
        db.commit()
    assert view(firm, document)["summary"]["not_processed"] == [2]


@pytest.mark.real_ocr
def test_real_ocr_of_a_scanned_bundle(firm):
    def scan(data):
        with pymupdf.open() as out:
            page = out.new_page()
            page.insert_image(page.rect, stream=photo(data, "JPEG"))
            return out.tobytes()

    with pymupdf.open(stream=b2b_pdf(), filetype="pdf") as pdf:
        parts = [storage.pick_pages(pdf.tobytes(), [n]) for n in (1, 2)]
    data = send(firm, join(*(scan(d) for d in (*bills(1), *parts, unregistered_pdf())), BLANK))[1]
    assert shape(data) == [[1], [2, 3], [4]] and settled(data)["unidentified"] == [5]
    assert [p["ocr_status"] for p in data["pages"]] == ["read"] * 4 + ["blank"]
    assert CUSTOMER and data["bills"][1]["certainty"] == "sure"
