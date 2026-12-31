"""OCR runs first, always. Tests marked real_ocr run the PaddleOCR models; the others are quick."""

import io
import json

import pymupdf
import pytest
from PIL import Image, ImageFilter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_engine
from app.invoice_processing import claude_engine, ocr, ocr_quality, ocr_reply, pipeline
from app.invoice_processing.schema import ExtractionError, build_record
from app.models import AuditLog
from make_samples import CLIENT, SUPPLIER, invoice_pdf, photo, scanned_pdf
from test_claude_engine import HAIKU, OPUS, fake, reading, use  # noqa: F401  (fake is a fixture)

real_ocr = pytest.mark.real_ocr
PDF = "application/pdf"


def reply(**changes):
    """What the prompt's JSON looks like for make_samples.invoice_pdf()."""
    data = {
        "document_type": "Tax Invoice",
        "invoice_details": {"invoice_number": "INV/2025/001", "invoice_date": "2025-04-15", "due_date": "2025-05-15",
                            "reverse_charge_mentioned": False},
        "seller": {"name": "Shree Traders", "gstin": SUPPLIER}, "buyer": {"name": "Demo Client Pvt Ltd", "gstin": CLIENT},
        "line_items": [{"serial_number": 1, "description": "Office chairs", "hsn_sac_code": 9401, "quantity": 4,
                        "unit_price": 2500.00, "taxable_value": 10000.00, "gst_rate": 18}],
        "tax_table": [{"gst_rate": 18, "taxable_value": 10000.00, "cgst_amount": 900.00, "sgst_amount": 900.00}],
        "tax_summary": {"total_taxable_value": 10000.00, "total_cgst": 900.00, "total_sgst": 900.00},
        "additional_charges": [{"description": None, "amount": None, "taxable": None}],
        "payment_details": {"grand_total": 11800.00}, "document_verification": {"uncertain_fields": [], "warnings": []}}
    for path, value in changes.items():
        section, name = path.split("__")
        data[section] = data[section] | {name: value}
    return json.dumps(data)


def page(text, confidence=0.99, number=1, exact=False, picture=b""):
    lines = [ocr.Line(t.strip(), confidence, None) for t in text.splitlines() if t.strip()]
    return ocr.Page(number, lines, picture, text=text, is_exact=exact)


BILL = f"""Shree Traders
GSTIN: {SUPPLIER}
Invoice No: INV/2025/001   Date: 15/04/2025
Description   Qty   Amount
Office chairs   4   10,000.00
Taxable Value   10,000.00
CGST @ 9%   900.00
SGST @ 9%   900.00
Grand Total   11,800.00"""


@pytest.fixture
def ai(fake, monkeypatch):  # noqa: F811
    """Answers text requests with ai["as_text"] and Vision requests with ai["as_picture"]."""
    use(monkeypatch, HAIKU)
    fake |= {"as_text": reply(), "as_picture": reading(), "calls": []}
    real = claude_engine._read

    def read(model, content, usage, ocr_text=None):
        kind = "picture" if ocr_text is None else "text"
        fake["calls"].append((kind, content))
        fake["text"] = fake[f"as_{kind}"]
        return real(model, content, usage, ocr_text)

    monkeypatch.setattr(claude_engine, "_read", read)
    return fake


def run(data=None, mime=PDF, engine="claude"):
    log = pipeline.new_log()
    return pipeline.run(engine, data or invoice_pdf(), mime, log), log


def kinds(ai):  # noqa: F811
    return [kind for kind, _ in ai["calls"]]


# --- the OCR itself ---
def turned(degrees):
    out = io.BytesIO()
    Image.open(io.BytesIO(photo(invoice_pdf(), "PNG"))).convert("RGB").rotate(degrees, expand=True).save(out, "PNG")
    return out.getvalue()


@real_ocr
@pytest.mark.parametrize(("make", "mime", "exact"), [
    (invoice_pdf, PDF, True), (lambda: scanned_pdf(invoice_pdf()), PDF, False),
    (lambda: photo(invoice_pdf(), "JPEG"), "image/jpeg", False), (lambda: turned(90), "image/png", False),
    (lambda: turned(180), "image/png", False)], ids=["digital", "scan", "jpg", "sideways", "upside-down"])
def test_real_ocr_of_clear_bills(make, mime, exact):
    [read] = ocr.read_pages(make(), mime)
    quality = ocr_quality.assess([read])
    assert quality.status == "good" and quality.score > 0.95 and read.is_exact is exact
    assert read.lines and all(0 < x.confidence <= 1 and x.box.shape == (4, 2) for x in read.lines)
    assert SUPPLIER in ocr_reply.tidy(read.text) and "INV/2025/001" in read.text
    assert "Total" in next(row for row in read.text.splitlines() if "11,800.00" in row)


@real_ocr
def test_real_ocr_of_a_blurry_photo_and_a_blank_page():
    out = io.BytesIO()
    Image.open(io.BytesIO(photo(invoice_pdf(), "PNG"))).convert("RGB").filter(ImageFilter.GaussianBlur(5)).save(out, "PNG")
    assert not ocr_quality.assess(ocr.read_pages(out.getvalue(), "image/png")).is_good
    with pymupdf.open(stream=invoice_pdf(), filetype="pdf") as pdf:
        pdf.new_page()
        pages = ocr.read_pages(pdf.tobytes(), PDF)
    assert [p.is_blank for p in pages] == [False, True] and ocr_quality.assess(pages).is_good


def test_a_tilted_photo_keeps_its_rows():
    # Two rows, with the right side lower by more than the height of a row.
    box = lambda x, y: ocr.np.array([[x, y], [x + 200, y + 40], [x + 196, y + 60], [x - 4, y + 20]], float)  # noqa: E731
    lines = [ocr.Line(t, .99, b) for b, t in (
        (box(0, 0), "Taxable"), (box(500, 100), "100.00"), (box(-6, 30), "Total"), (box(494, 130), "118.00"))]
    assert ocr._layout(lines) == "Taxable   100.00\nTotal   118.00"


def test_a_pdf_text_that_is_not_what_is_visible_is_not_trusted():
    assert ocr._agrees(BILL, BILL.replace("Office", "0ffice"))
    assert not ocr._agrees(BILL, "Other Company Invoice No 999 Total 50,000.00 GSTIN 29AACCG9012M1ZB")


# --- the quality check ---
def test_what_is_not_printed_is_not_an_ocr_failure():
    quality = ocr_quality.assess([page("Raju Carpentry Works\nNear Bus Stand, Nashik\nRepair of 3 tables   1,500\nTotal   1,500")])
    assert quality.is_good
    assert quality.checks["gstin"] == quality.checks["invoice_number"] == quality.checks["taxable_amount"] == "not_printed"
    assert set(ocr_quality.assess([page(BILL)]).checks.values()) == {"found"}


@pytest.mark.parametrize(("text", "confidence", "status", "unread"), [
    (BILL, 0.7, "low_confidence", []), ("Total", 0.99, "failed", []), ("", 0, "failed", []),
    (BILL.replace(SUPPLIER, "27AAAPL12?"), 0.99, "incomplete", ["gstin"]),
    (BILL.replace("11,800.00", ""), 0.99, "incomplete", ["grand_total"]),
    (BILL.replace("15/04/2025", "1S/"), 0.99, "incomplete", ["invoice_date"])])
def test_kinds_of_poor_ocr(text, confidence, status, unread):
    quality = ocr_quality.assess([page(text, confidence)])
    assert quality.status == status and quality.score < 0.9
    assert [k for k, v in quality.checks.items() if v == "unreadable"] == unread


FAKE = SUPPLIER[:14] + ("A" if SUPPLIER[14] != "A" else "B")  # fails the check digit


def test_a_wrong_or_absent_gstin_is_not_an_ocr_failure_when_the_text_is_certain():
    wrong = BILL.replace(SUPPLIER, FAKE)
    assert ocr_quality.assess([page(wrong, exact=True)]).is_good
    assert ocr_quality.assess([page(wrong)]).checks["gstin"] == "unreadable"  # in a photo it may be misread
    for words in ("Not provided", "absent", "N/A", "URP", "Unregistered"):
        quality = ocr_quality.assess([page(BILL.replace(SUPPLIER, words))])
        assert quality.is_good and quality.checks["gstin"] == "not_printed", words
    assert ocr_quality.assess([page(BILL.replace(SUPPLIER, "Nashik27"))]).checks["gstin"] == "unreadable"


def test_a_cut_off_edge_is_unclear():
    cut = BILL.replace("Invoice No", "nvoice No").replace("Grand Total", "and Total").replace("Taxable", "axable")
    quality = ocr_quality.assess([page(cut)])
    assert quality.status == "cut_off" and [p.number for p in quality.poor_pages] == [1]
    assert ocr_quality.assess([page(cut, exact=True)]).is_good  # a PDF's own text is not cut off
    assert ocr_quality.assess([page(BILL.replace("Taxable", "axable"))]).is_good  # one could be a misreading
    assert ocr._cut_label("ill No") and ocr._cut_label("ub Total   118.00") and not ocr._cut_label("Total   118.00")
    assert not any(ocr._cut_label(t) for t in ("Mount Road", "Dress shirt", "Store Room", "Product", "Item 5", ""))


def test_thresholds_come_from_the_settings(monkeypatch):
    blurred = page(BILL, 0.85)
    assert not ocr_quality.assess([blurred]).is_good
    monkeypatch.setenv("OCR_MIN_CONFIDENCE", "0.8")
    get_settings.cache_clear()
    try:
        assert ocr_quality.assess([page(BILL, 0.85)]).is_good
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# --- the order of the steps ---
def test_prompt_is_used_as_given():
    assert ocr_reply.PROMPT.startswith("# ROLE\nYou are an expert Indian GST invoice data extraction")
    assert "{{OCR_TEXT}}" not in ocr_reply.PROMPT and "2. Never invent missing values." in ocr_reply.PROMPT


def test_good_ocr_goes_to_the_json_extraction_only(ai):  # noqa: F811
    result, log = run()
    assert kinds(ai) == ["text"] and "INV/2025/001" in ai["calls"][0][1][0]["text"]
    assert ai["requests"][0][1]["system"] == ocr_reply.PROMPT
    expected = {"ocr_engine": "PaddleOCR", "ocr_status": "good", "fallback_required": False, "fallback_used": False,
                "fallback_provider": None, "extraction_method": "ocr_text", "processing_status": "extracted", "error_message": None}
    assert {k: log[k] for k in expected} == expected and log["ocr_quality_score"] >= 0.9 and log["average_confidence"] == 0.99

    values, lists, original = build_record(result.invoices[0], "claude")
    assert values["document_type"] == "invoice" and str(values["total_amount"]) == "11800.00"
    assert lists["items"][0]["hsn_sac"] == "9401" and str(lists["tax_lines"][0]["cgst_amount"]) == "900.00"
    assert lists["charges"] == [] and original["details"]["invoice_details"]["due_date"] == "2025-05-15"


def test_poor_ocr_goes_to_vision_in_one_call(ai):  # noqa: F811
    result, log = run(photo(invoice_pdf(), "PNG"), "image/png")
    assert kinds(ai) == ["picture"] and ai["calls"][0][1][0]["type"] == "image"
    assert (log["ocr_status"], log["fallback_used"], log["fallback_provider"]) == ("failed", True, "Claude Vision")
    assert log["extraction_method"] == "claude_vision" and result._model == f"{HAIKU} from picture"


def test_only_the_unclear_pages_are_sent_as_pictures(ai, monkeypatch):  # noqa: F811
    picture = photo(invoice_pdf(), "JPEG")
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(BILL), page(BILL, 0.5, 2, picture=picture), page(BILL, number=3)])
    _, log = run()
    [(kind, content)] = ai["calls"]
    assert kind == "picture" and [b["type"] for b in content] == ["text", "image", "text"]
    assert "Page 2" in content[0]["text"] and "--- Page 3 ---" in content[2]["text"] and "--- Page 2" not in content[2]["text"]
    assert log["poor_pages"] == [2] and log["extraction_method"] == "ocr_text_and_claude_vision"


def test_a_sideways_photo_is_sent_upright(ai, monkeypatch):  # noqa: F811
    upright = photo(invoice_pdf(), "JPEG")
    read = page(BILL, 0.5, picture=upright)
    read.rotation = 90
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [read])
    run(turned(90), "image/png")
    sent = Image.open(io.BytesIO(__import__("base64").b64decode(ai["calls"][0][1][0]["source"]["data"])))
    assert sent.height > sent.width


@pytest.mark.parametrize(("change", "reason"), [
    (reply(invoice_details__invoice_number="INV/2025/007"), "low_confidence_fields"),  # not in the OCR text
    (reply(invoice_details__invoice_date="2025-04-16"), "low_confidence_fields"),
    (reply(document_verification__uncertain_fields=["seller.gstin"]), "low_confidence_fields"),
    (reply(seller__gstin=None), "extraction_incomplete"), (reply(payment_details__grand_total=None), "extraction_incomplete"),
    ("[]", "extraction_incomplete"), ("{", "extraction_incomplete"), ("Sorry", "extraction_incomplete"),
    ('["text"]', "extraction_incomplete")])
def test_an_unreliable_extraction_uses_vision(ai, change, reason):  # noqa: F811
    ai["as_text"] = change
    _, log = run()
    assert kinds(ai) == ["text", "picture"] and log["fallback_required"] and log["fallback_reason"] == reason


def test_a_bill_that_is_itself_wrong_does_not_use_vision(ai, monkeypatch):  # noqa: F811
    wrong = invoice_pdf(total="12,800.00")
    ai["as_text"] = reply(payment_details__grand_total=12800.00)
    result, log = run(wrong)
    assert kinds(ai) == ["text"] and not log["fallback_required"]  # staff see the error
    doubted = json.loads(ai["as_text"]) | {"document_verification": {"uncertain_fields": ["payment_details.grand_total"]}}
    ai["as_text"] = json.dumps(doubted)  # the model doubts the total only because it does not add up
    assert not run(wrong)[1]["fallback_required"]
    ai["calls"].clear()
    ai["as_text"] = reply(payment_details__grand_total=12900.00)  # not what is printed
    assert run(wrong)[1]["fallback_reason"] == "low_confidence_fields"
    ai["calls"].clear()
    ai["as_text"] = reply(payment_details__grand_total=12800.00)
    assert any(i.code == "total_mismatch" for i in claude_engine.reading_issues(result))
    # From a photo it could also be a misread digit, so there it is checked.
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(BILL.replace("11,800", "12,800") + f"\nBuyer GSTIN: {CLIENT}")])
    assert run(wrong)[1]["fallback_reason"] == "amounts_do_not_agree"


def test_a_cut_off_photo_goes_straight_to_vision(ai, monkeypatch):  # noqa: F811
    cut = BILL.replace("Invoice No", "nvoice No").replace("Grand Total", "and Total").replace("Taxable", "axable")
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(cut)])
    _, log = run(photo(invoice_pdf(), "PNG"), "image/png")
    assert kinds(ai) == ["picture"] and log["fallback_reason"] == "ocr_cut_off"


def test_certain_text_with_a_wrong_or_absent_gstin_is_read_once(ai, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(BILL.replace(SUPPLIER, FAKE), exact=True)])
    ai["as_text"] = reply(seller__gstin=FAKE, buyer__gstin=None)
    result, log = run()
    assert kinds(ai) == ["text"] and not log["fallback_required"]
    assert any(i.code == "gstin_invalid" for i in claude_engine.reading_issues(result))  # staff are still told
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(BILL.replace(SUPPLIER, "Not provided"))])
    ai["as_text"] = reply(seller__gstin="Not provided", buyer__gstin=None)
    result, log = run()
    assert kinds(ai) == ["text", "text"] and not log["fallback_required"]
    assert result.invoices[0].reading("supplier_gstin").value is None


def test_a_taxable_total_printed_only_on_the_lines_does_not_use_vision(ai):  # noqa: F811
    ai["as_text"] = reply(tax_summary__total_taxable_value=None)
    assert run()[1]["fallback_required"] is False and kinds(ai) == ["text"]


def test_a_missing_optional_detail_does_not_use_vision(ai, monkeypatch):  # noqa: F811
    text = BILL.replace("Invoice No: INV/2025/001   ", "")
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(text)])
    ai["as_text"] = reply(invoice_details__invoice_number=None, buyer__gstin=None)
    assert run()[1]["fallback_required"] is False and kinds(ai) == ["text"]


def test_vision_failure_needs_manual_review(ai):  # noqa: F811
    ai["status"] = 529
    log = pipeline.new_log()
    with pytest.raises(ExtractionError, match="needs manual review"):
        pipeline.run("claude", photo(invoice_pdf(), "PNG"), "image/png", log)
    assert log["processing_status"] == "manual_review" and log["fallback_used"] and "secret" not in str(log)
    # With good OCR the service is asked once: when it is down, Vision would fail as well.
    ai["calls"].clear()
    with pytest.raises(ExtractionError):
        run()
    assert kinds(ai) == ["text"]


def test_first_reading_is_kept_when_vision_fails(ai):  # noqa: F811
    ai["as_text"], ai["as_picture"] = reply(invoice_details__invoice_number="INV/2025/007"), "Sorry"
    result, log = run()
    assert result.invoices[0].reading("invoice_number").confidence == "low"  # flagged for staff
    assert log["processing_status"] == "manual_review" and log["extraction_method"] == "ocr_text"


def test_a_fault_in_ocr_does_not_lose_the_document(ai, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ocr, "read_pages", lambda *_: 1 / 0)
    assert run()[1]["ocr_status"] == "failed" and kinds(ai) == ["picture"]


def test_backup_model_still_works_after_vision(ai, monkeypatch):  # noqa: F811
    use(monkeypatch, HAIKU, OPUS)
    ai["as_picture"] = reading(total_amount="181")
    _, log = run(photo(invoice_pdf(), "PNG"), "image/png")
    assert log["processing_status"] == "manual_review"  # neither model could make it add up
    assert [body["model"] for _, body in ai["requests"]] == [HAIKU, OPUS]


# --- the reply ---
def test_gstin_is_repaired_only_when_the_check_digit_agrees():
    wrong = SUPPLIER[:13] + "2" + SUPPLIER[14]
    assert ocr_reply.tidy(f"GSTIN:{wrong} x") == f"GSTIN:{SUPPLIER} x"
    other = wrong[:14] + ("A" if SUPPLIER[14] != "A" else "B")
    assert ocr_reply.tidy(other) == other


def test_several_invoices_and_nothing_invented():
    two = f"[{reply()}, {reply(invoice_details__invoice_number='B-2')}]"
    a, b = ocr_reply.to_result(f"```json\n{two}\n```", "INV/2025/001 15/04/2025 11,800.00").invoices
    assert a.reading("invoice_number").confidence == "high" and b.reading("invoice_number").confidence == "low"
    assert a.reading("total_amount").confidence == "high" and a.reading("taxable_amount").confidence == "low"
    assert a.reading("igst_amount").value is None and a.reading("igst_amount").confidence == "not_printed"


# --- through the upload API and the database ---
def test_upload_runs_ocr_first_and_keeps_a_log(firm, ai, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "extraction_engine", "claude")
    order, real = [], ocr.read_pages
    monkeypatch.setattr(ocr, "read_pages", lambda *a: order.append(len(ai["calls"])) or real(*a))
    client = firm.client()["id"]
    good = firm.invoice(client, invoice_pdf())
    assert good["total_amount"] == "11800.00" and good["errors"] == 0
    results = firm.upload(client, ("photo.png", photo(invoice_pdf(), "PNG")))
    ai["status"] = 529
    failed = firm.upload(client, ("photo2.png", photo(invoice_pdf(number="9"), "PNG")))
    assert order == [0, 1, 2]  # the OCR ran before each of the three calls to the AI

    with Session(get_engine()) as db:
        def log(document):
            rows = db.scalars(select(AuditLog.details).where(AuditLog.details["processing"]["document_id"].astext == document)).all()
            assert len(rows) == 1
            return rows[0]["processing"]
        first, second, third = (log(d) for d in (good["document"]["id"], results[0]["document"]["id"], failed[0]["document"]["id"]))
    assert (first["extraction_method"], second["extraction_method"]) == ("ocr_text", "claude_vision")
    assert third["processing_status"] == "manual_review" and "secret" not in json.dumps(third)
    assert SUPPLIER not in json.dumps([first, second, third])  # nothing from the bill is in the log
    document = firm.admin.get("/api/v1/documents", params={"status": "failed"}).json()["documents"][0]
    assert "needs manual review" in document["error_message"]
    assert firm.admin.get("/api/v1/dashboard").json()["ocr"] == {"processed": 3, "used_vision": 2}


def test_ocr_runs_without_an_ai_key_too(firm, monkeypatch):
    monkeypatch.setattr(ocr, "read_pages", lambda *_: [page(BILL)])
    invoice = firm.invoice(firm.client()["id"], scanned_pdf(invoice_pdf()))
    assert invoice["total_amount"] == "11800.00" and invoice["supplier_gstin"] == SUPPLIER
