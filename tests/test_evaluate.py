import csv

import pytest

import evaluate
from make_samples import CLIENT, SUPPLIER, invoice_pdf

ROW = {"file": "a.pdf", "supplier_gstin": SUPPLIER, "buyer_gstin": CLIENT,
       "invoice_number": "INV/2025/001", "invoice_date": "15-04-2025", "taxable_amount": "10,000.00",
       "igst_amount": "", "total_amount": "11800"}


def write(folder, *rows):
    with (folder / "truth.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, ROW.keys())
        writer.writeheader()
        writer.writerows(rows)


def test_report(tmp_path, capsys):
    (tmp_path / "a.pdf").write_bytes(invoice_pdf())
    (tmp_path / "b.pdf").write_bytes(b"not a pdf")
    write(tmp_path, ROW | {"total_amount": "11900", "supplier_gstin": "?"}, ROW | {"file": "b.pdf"})
    rows = evaluate.main([str(tmp_path), "--engine", "local"])
    first = {r["field"]: r for r in rows if r["file"] == "a.pdf"}
    assert "supplier_gstin" not in first
    assert {f for f, r in first.items() if r["result"] == "correct"} == set(first) - {"total_amount"}
    assert first["total_amount"]["result"] == "wrong"
    second = [r for r in rows if r["file"] == "b.pdf"]
    assert all(r["result"] == "blank" for r in second)  # an unread file never counts as correct
    text = capsys.readouterr().out
    assert "b.pdf: not read" in text and "ALL FIELDS" in text
    assert list(csv.DictReader((tmp_path / "report.csv").open(encoding="utf-8-sig")))
    assert len(list((tmp_path / ".results").iterdir())) == 1  # failures are tried again


def test_bad_truth_stops_before_reading(tmp_path):
    (tmp_path / "a.pdf").write_bytes(invoice_pdf())
    write(tmp_path, ROW | {"total_amount": "eleven"})
    with pytest.raises(SystemExit, match="eleven"):
        evaluate.main([str(tmp_path), "--engine", "local"])
    write(tmp_path, ROW | {"file": "missing.pdf"})
    with pytest.raises(SystemExit, match=r"missing\.pdf"):
        evaluate.main([str(tmp_path), "--engine", "local"])


def test_template_does_not_overwrite(tmp_path):
    (tmp_path / "a.pdf").write_bytes(invoice_pdf())
    evaluate.main([str(tmp_path), "--template"])
    assert evaluate.read_truth(tmp_path / "truth.csv") == {"a.pdf": [{}]}
    with pytest.raises(SystemExit, match="already exists"):
        evaluate.main([str(tmp_path), "--template"])


def test_claude_needs_a_yes(tmp_path, monkeypatch):
    (tmp_path / "a.pdf").write_bytes(invoice_pdf())
    write(tmp_path, ROW)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(evaluate, "read_file", lambda *_: pytest.fail("a file was read"))
    with pytest.raises(SystemExit, match="Nothing was sent"):
        evaluate.main([str(tmp_path), "--engine", "claude"])


def test_two_invoices_in_one_file():
    a, b = ({"invoice_number": n} for n in "AB")
    assert evaluate.pair_up([a, b], [(b, "b"), (a, "a")]) == [[a, (a, "a")], [b, (b, "b")]]
    assert evaluate.pair_up([a, b], [(b, "b")]) == [[a, None], [b, (b, "b")]]
