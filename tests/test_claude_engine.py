"""Runs the real Anthropic SDK against a fake server, so no key or network is needed."""

import base64
import io
import json

import anthropic
import httpx2
import pytest
from PIL import Image

from app.invoice_processing import claude_engine
from app.invoice_processing.schema import HEADER_FIELDS, ExtractionError, build_record
from make_samples import invoice_pdf, photo

READ = {"invoice_number": "A-1", "invoice_date": "2025-04-03",
        "supplier_gstin": "27 aapfu0939f1zv", "total_amount": "1,18,000.00"}
ITEM = {"description": "Chair", "hsn_sac": "9401", "quantity": "4 Nos", "unit": "Nos",
        "unit_price": "2500", "cgst_amount": "900", "sgst_amount": "900", "igst_amount": None,
        "cess_amount": None,
        "discount_amount": None, "tax_rate": "18%", "taxable_amount": "10000",
        "total_amount": None, "confidence": "low"}
RESULT = {"invoices": [{
    "document_type": "invoice", "reverse_charge": False, "is_sez": False,
    "warnings": ["The date is overwritten"],
    # The reader forgot igst_amount, which must count as unread and not as absent.
    "fields": [{"field": f, "printed": READ.get(f), "value": READ.get(f),
                "confidence": "high" if f in READ else "not_printed"}
               for f in HEADER_FIELDS if f != "igst_amount"],
    "items": [ITEM],
    "tax_lines": [{"hsn_sac": "9401", "tax_rate": "18", "taxable_amount": "1,00,000.00",
                   "cgst_amount": "9000", "sgst_amount": "9000", "igst_amount": None,
                   "cess_amount": None}],
    "charges": [{"label": "Freight", "amount": "100", "gst_applies": "unclear", "tax_rate": None}],
}]}


def extract_with_usage(data, mime):
    usage = {}
    return claude_engine.extract_document(claude_engine.document_content(data, mime), usage), usage


def extract(data, mime):
    return extract_with_usage(data, mime)[0]


def use(monkeypatch, main, backup=""):
    settings = claude_engine.get_settings().model_copy(
        update={"anthropic_model": main, "anthropic_backup_model": backup})
    monkeypatch.setattr(claude_engine, "get_settings", lambda: settings)


@pytest.fixture
def fake(monkeypatch):
    use(monkeypatch, "claude-opus-5-6")
    state = {"status": 200, "stop": "end_turn", "text": json.dumps(RESULT), "requests": []}

    def handle(request):
        body = json.loads(request.content)
        state["requests"].append((request, body))
        reply = state | state.get(body["model"], {})
        if reply["status"] != 200:
            return httpx2.Response(reply["status"], json={
                "type": "error", "error": {"type": "api_error", "message": "secret detail"}})
        message = {"id": "msg_1", "type": "message", "role": "assistant", "content": [],
                   "model": "claude-opus-5-6", "stop_reason": None, "stop_sequence": None,
                   "usage": {"input_tokens": 7, "output_tokens": 1}}
        events = [{"type": "message_start", "message": message}]
        if reply["text"]:
            events += [
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "text_delta", "text": reply["text"]}},
                {"type": "content_block_stop", "index": 0}]
        events += [{"type": "message_delta", "usage": {"output_tokens": 9},
                    "delta": {"stop_reason": reply["stop"], "stop_sequence": None}},
                   {"type": "message_stop"}]
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text="".join(
            f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))

    client = anthropic.Anthropic(api_key="test", max_retries=0, http_client=httpx2.Client(
        transport=httpx2.MockTransport(handle)))
    monkeypatch.setattr(claude_engine, "_client", lambda: client)
    return state


def test_pdf_request_and_result(fake):
    pdf = invoice_pdf()
    result, usage = extract_with_usage(pdf, "application/pdf")
    invoice = result.invoices[0]
    assert usage == {"claude-opus-5-6": {"input_tokens": 7, "output_tokens": 9}}
    request, body = fake["requests"][0]
    assert body["model"] == "claude-opus-5-6" and body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    block = body["messages"][0]["content"][0]
    assert block["type"] == "document" and base64.b64decode(block["source"]["data"]) == pdf

    values, lists, original = build_record(invoice, "claude")
    assert values["supplier_gstin"] == "27AAPFU0939F1ZV"
    assert str(values["total_amount"]) == "118000.00"
    assert str(lists["items"][0]["quantity"]) == "4.000"
    assert str(lists["tax_lines"][0]["taxable_amount"]) == "100000.00"
    assert lists["charges"][0]["is_taxable"] is None
    assert original["printed"]["total_amount"] == "1,18,000.00"
    assert original["confidence"]["igst_amount"] == "unreadable"
    assert original["unclear_items"] == [1]
    assert original["warnings"] == ["The date is overwritten"]
    assert lists["items"][0]["unit"] == "Nos" and str(lists["items"][0]["cgst_amount"]) == "900.00"


def test_photo_is_sent_as_jpeg(fake):
    extract(photo(invoice_pdf(), "PNG"), "image/png")
    block = fake["requests"][0][1]["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/jpeg"


def test_long_receipt_is_sent_in_overlapping_parts(fake):
    out = io.BytesIO()
    Image.new("RGB", (900, 7000), "white").save(out, "PNG")
    extract(out.getvalue(), "image/png")
    content = fake["requests"][0][1]["messages"][0]["content"]
    heights = [Image.open(io.BytesIO(base64.b64decode(b["source"]["data"]))).height
               for b in content[:-1]]
    assert len(heights) > 2 and sum(heights) > 7000 and "overlap" in content[-1]["text"]


@pytest.mark.parametrize("change", [
    {"stop": "refusal", "text": ""}, {"stop": "schema_enforcement_failed", "text": ""},
    {"stop": "max_tokens", "text": '{"invoices": ['}, {"status": 401}, {"status": 429},
    {"status": 400}, {"status": 529}])
def test_failures_become_safe_messages(fake, change):
    fake.update(change)
    with pytest.raises(ExtractionError) as error:
        extract(invoice_pdf(), "application/pdf")
    assert "secret" not in str(error.value)


HAIKU, OPUS = "claude-haiku-5-5", "claude-opus-5-6"


def reading(**changes) -> str:
    """A reply that passes every check, unless changed."""
    values = {"invoice_number": "A-1", "invoice_date": "2025-04-03", "supplier_name": "Acme",
              "supplier_gstin": "27AAPFU0939F1ZV", "taxable_amount": "100", "cgst_amount": "9",
              "sgst_amount": "9", "total_amount": "118"} | changes
    return json.dumps({"invoices": [{
        "document_type": "invoice", "reverse_charge": False, "is_sez": False, "warnings": [],
        "fields": [{"field": f, "printed": values.get(f), "value": values.get(f),
                    "confidence": "high" if values.get(f) else "not_printed"} for f in HEADER_FIELDS],
        "items": [], "tax_lines": [], "charges": []}]})


def test_good_first_reading_is_not_read_again(fake, monkeypatch):
    use(monkeypatch, HAIKU, OPUS)
    fake["text"] = f"```json\n{reading()}\n```"
    result, usage = extract_with_usage(invoice_pdf(), "application/pdf")
    assert list(usage) == [HAIKU] and result._model == HAIKU
    body = fake["requests"][0][1]
    # Haiku cannot take the schema as an enforced format, so it is in the prompt.
    assert "format" not in body["output_config"] and "JSON schema" in body["system"]


@pytest.mark.parametrize("first", [
    {"text": reading(supplier_gstin="27AAPFU0939F12V")}, {"text": reading(total_amount="181")},
    {"text": '{"invoices": []}'}, {"text": '{"invoices": [{}]}'}, {"text": "Sorry, no"},
    {"text": "", "stop": "refusal"}, {"stop": "max_tokens"}, {"status": 400}])
def test_problem_in_first_reading_uses_the_backup(fake, monkeypatch, first):
    use(monkeypatch, HAIKU, OPUS)
    fake.update({"text": reading(), HAIKU: first})
    result = extract(invoice_pdf(), "application/pdf")
    assert [body["model"] for _, body in fake["requests"]] == [HAIKU, OPUS]
    assert result._model == OPUS
    assert result.invoices[0].reading("supplier_gstin").value == "27AAPFU0939F1ZV"


@pytest.mark.parametrize("second", [{"status": 529}, {"text": '{"invoices": []}'}])
def test_first_reading_is_kept_when_the_backup_fails(fake, monkeypatch, second):
    use(monkeypatch, HAIKU, OPUS)
    fake.update({"text": reading(total_amount="181"), OPUS: second})
    result = extract(invoice_pdf(), "application/pdf")
    assert result._model == HAIKU and len(result.invoices) == 1


def test_no_backup_when_switched_off(fake, monkeypatch):
    use(monkeypatch, HAIKU)
    fake["text"] = reading(total_amount="181")
    assert extract(invoice_pdf(), "application/pdf")._model == HAIKU
    assert len(fake["requests"]) == 1


@pytest.mark.parametrize("answer, taxable, total, kept", [
    ("included", "10500", "13200", []),       # said on the bill
    ("yes", "10500", "13200", []),            # the lines alone already make up the taxable value
    ("included", "10800", "13200", [True]),   # the sum shows that it was still added
    ("yes", "10800", "13200", [True]), ("no", "10500", "12600", [False]), ("unclear", "10500", "12600", [None]),
])
def test_a_charge_inside_the_lines_is_not_added_again(answer, taxable, total, kept):
    from app.invoice_processing.schema import ExtractedCharge, ExtractionResult
    raw = ExtractionResult.model_validate(RESULT).invoices[0]
    raw.items = [raw.items[0].model_copy(update={"taxable_amount": v}) for v in ("9000", "1500")]
    for field in raw.fields:
        field.value = {"taxable_amount": taxable, "total_amount": total, "discount_amount": None}.get(field.field, field.value)
    raw.charges = [ExtractedCharge(label="Freight", amount="300", gst_applies=answer, tax_rate=None)]
    _, lists, original = build_record(raw, "claude")
    assert [c["is_taxable"] for c in lists["charges"]] == kept
    assert any("already included" in w and "300.00" in w for w in original["warnings"]) == (not kept)
