"""Measure how accurately invoices are read, field by field.

  1. Put invoices (PDF, JPG, PNG) in a folder, for example evaluation\\
  2. python scripts/evaluate.py evaluation --template     writes evaluation\\truth.csv to fill in
  3. python scripts/evaluate.py evaluation                reads the files and prints the report

In truth.csv, type each value exactly as the invoice shows it. Leave a cell EMPTY when the invoice
does not print that value, and leave ? when you do not want the cell checked. For a file with two
invoices, add a second row with the same file name. truth.json also works: a list of objects with
the same names, where null means "not printed" and a missing name means "not checked".

Reading with Claude sends the files to Anthropic and costs money, so the script asks first. Results
are kept in the folder's .results directory: running it again is free until the files, prompt,
schema or model change.
"""

import argparse
import csv
import hashlib
import json
import sys
import threading
import time
import typing
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core.config import get_settings  # noqa: E402
from app.invoice_processing import local_engine, pipeline  # noqa: E402
from app.invoice_processing.schema import (  # noqa: E402
    AMOUNT_FIELDS, HEADER_FIELDS, DocumentType, ExtractionError, ExtractionResult, build_record, clean_field)
from app.invoice_processing.validation import validate  # noqa: E402
from app.models import Client, Invoice, InvoiceCharge, InvoiceItem, InvoiceTaxLine  # noqa: E402
from app.services.storage import BadFile, inspect_file  # noqa: E402

FIELDS = [*(f for f in HEADER_FIELDS if f != "currency"), "document_type"]
KEY_FIELDS = ("supplier_gstin", "buyer_gstin", "invoice_number", "invoice_date", "taxable_amount",
              "cgst_amount", "sgst_amount", "igst_amount", "round_off_amount", "total_amount")
SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png"}
# US dollars per million tokens (input, output). Update when prices change.
PRICES = {"claude-opus-5-6": (4, 20), "claude-sonnet-5-6": (2, 10), "claude-haiku-5-5": (0.1, 0.5)}
SKIP = object()


def files_in(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in SUFFIXES)


def expected_value(field: str, text):
    """Turn a truth cell into the value the app would store."""
    text = "" if text is None else str(text).strip()
    if text == "?":
        return SKIP
    if not text:
        return None
    if field == "invoice_date":  # Excel likes to rewrite dates as 15-04-2025
        parts = text.replace("/", "-").split("-")
        if len(parts) == 3 and len(parts[0]) <= 2:
            text = f"{parts[2]:0>4}-{parts[1]:0>2}-{parts[0]:0>2}"
    if field == "document_type":
        text = text.lower().replace(" ", "_").replace("tax_invoice", "invoice")
        value = text if text in typing.get_args(DocumentType) else None
    else:
        value = clean_field(field, text)
    if value is None:
        raise ValueError(f'"{text}" is not a valid {field}')
    return value


def read_truth(path: Path) -> dict[str, list[dict]]:
    if path.suffix.lower() == ".json":
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(rows, dict):
            rows = [{"file": name, **row} for name, row in rows.items()]
    else:
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:  # saved by Excel as plain CSV
            text = data.decode("cp1252")
        rows = list(csv.DictReader(text.splitlines()))
    truth, problems = defaultdict(list), []
    for number, row in enumerate(rows, 2):
        name = (row.get("file") or "").strip()
        if unknown := {k for k in row if k} - {"file", *FIELDS}:
            sys.exit(f"Unknown column in {path.name}: {', '.join(sorted(unknown))}\n"
                     f"Allowed: file, {', '.join(FIELDS)}")
        if not name:
            continue
        expected = {}
        for field in FIELDS:
            if field not in row:
                continue
            try:
                value = expected_value(field, row[field])
            except ValueError as exc:
                problems.append(f"  row {number} ({name}): {exc}")
                continue
            if value is not SKIP:
                expected[field] = value
        truth[name].append(expected)
    if problems:
        sys.exit(f"Fix these cells in {path.name} first:\n" + "\n".join(problems))
    return truth


def write_template(folder: Path) -> None:
    path = folder / "truth.csv"
    if path.exists():
        sys.exit(f"{path} already exists, so it was left alone")
    with path.open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.writer(out)
        writer.writerow(["file", *FIELDS])
        writer.writerows([p.name, *("?" for _ in FIELDS)] for p in files_in(folder))
    print(f"Wrote {path}. Replace each ? with the value printed on the invoice.")


def models() -> str:
    """The main model, and the backup that reads again when the checks fail."""
    settings = get_settings()
    return " + ".join(filter(None, (settings.anthropic_model, settings.anthropic_backup_model.strip())))


def cache_path(folder: Path, file: Path, engine: str) -> Path:
    digest = hashlib.sha256(file.read_bytes())
    if engine == "claude":
        from app.invoice_processing.claude_engine import SYSTEM
        from app.invoice_processing.ocr_reply import PROMPT

        digest.update((models() + SYSTEM + PROMPT + str(get_settings().ocr_quality_threshold)
                       + json.dumps(ExtractionResult.model_json_schema())).encode())
    else:
        digest.update(Path(local_engine.__file__).read_bytes())
    return folder / ".results" / f"{engine}-{digest.hexdigest()[:24]}.json"


def read_file(file: Path, cache: Path, engine: str) -> dict:
    """{"result": ...} or {"error": ...}. Only successful readings are kept."""
    if cache.exists():
        return {**json.loads(cache.read_text(encoding="utf-8")), "cached": True}
    started = time.monotonic()
    try:
        data = file.read_bytes()
        mime, _ = inspect_file(data)
        usage = {}
        result = pipeline.run(engine, data, mime, pipeline.new_log(), usage)
    except (BadFile, ExtractionError) as exc:
        return {"error": str(exc)}
    reply = {"result": result.model_dump(), "usage": usage,
             "seconds": round(time.monotonic() - started, 1)}
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(json.dumps(reply), encoding="utf-8")
    return reply


def to_invoice(raw, engine: str):
    """The stored values, and the fields that the app's own checks would flag."""
    values, lists, data = build_record(raw, engine)
    invoice = Invoice(invoice_type="purchase", extracted_data=data, **values)
    rows = {name: [model(line_number=n, **row) for n, row in enumerate(lists[name], 1)]
            for name, model in (("items", InvoiceItem), ("tax_lines", InvoiceTaxLine),
                                ("charges", InvoiceCharge))}
    issues = validate(invoice, Client(name="", gstin=None), **rows)
    flagged = {i.field for i in issues}
    if any(i.severity == "error" and i.field in AMOUNT_FIELDS for i in issues):
        flagged |= set(AMOUNT_FIELDS)  # staff must resolve the sum, so they look at every amount
    return values, flagged, [i for i in issues if i.severity == "error"]


def same(field: str, a, b) -> bool:
    if field.endswith("_name") or field == "place_of_supply":
        return a is not None and b is not None and a.casefold() == b.casefold()
    return a == b


def pair_up(expected: list[dict], found: list[tuple]) -> list[tuple]:
    """Match by invoice number first, then in order."""
    left, pairs = list(found), []
    for row in sorted(expected, key=lambda r: r.get("invoice_number") is None):
        match = next((f for f in left if row.get("invoice_number")
                      and f[0]["invoice_number"] == row["invoice_number"]), None)
        pairs.append([row, match])
        if match:
            left.remove(match)
    for pair in pairs:
        if pair[1] is None and left:
            pair[1] = left.pop(0)
    return pairs


def score(truth: dict, replies: dict, engine: str) -> tuple[list[dict], list[str], int]:
    rows, notes, clean = [], [], 0
    for name, expected in truth.items():
        reply = replies[name]
        if "error" in reply:
            notes.append(f"{name}: not read. {reply['error']}")
            found = []
        else:
            found = [to_invoice(raw, engine)
                     for raw in ExtractionResult.model_validate(reply["result"]).invoices]
            if len(found) != len(expected):
                notes.append(f"{name}: expected {len(expected)} invoice(s), found {len(found)}")
        for row, match in pair_up(expected, found):
            values, flagged, errors = match or ({}, set(), [])
            clean += bool(match) and not errors
            for field, want in row.items():
                got = values.get(field)
                outcome = ("correct" if match and (same(field, got, want) or got is want is None)
                           else "blank" if got is None else "wrong")
                rows.append({"file": name, "field": field, "expected": want, "read": got,
                             "result": outcome,
                             "flagged": "" if outcome == "correct" else
                             "yes" if field in flagged or not match else "NO"})
    return rows, notes, clean


def report(rows, notes, clean, replies, truth, engine, folder: Path) -> str:
    lines = [f"Reader: {engine}" + (f" ({models()})" if engine == "claude" else ""),
             f"Invoices: {sum(map(len, truth.values()))} in {len(truth)} files", "",
             f"{'Field':<20}{'Checked':>8}{'Correct':>9}{'Exact':>8}{'Blank':>7}{'Wrong':>7}{'Not flagged':>13}"]

    def line(label, subset):
        count = {k: sum(r["result"] == k for r in subset) for k in ("correct", "blank", "wrong")}
        silent = sum(r["flagged"] == "NO" for r in subset)
        lines.append(f"{label:<20}{len(subset):>8}{count['correct']:>9}"
                     f"{count['correct'] / len(subset):>8.1%}{count['blank']:>7}{count['wrong']:>7}{silent:>13}")

    for field in (*KEY_FIELDS, *(f for f in FIELDS if f not in KEY_FIELDS)):
        if subset := [r for r in rows if r["field"] == field]:
            line(field, subset)
    if rows:
        line("ALL FIELDS", rows)
    by_invoice = defaultdict(list)
    for r in rows:
        by_invoice[r["file"]].append(r["result"] == "correct")
    lines += ["", f"Files with every checked field correct: {sum(map(all, by_invoice.values()))} of {len(truth)}",
              f"Invoices with no error flag from the app: {clean} of {sum(map(len, truth.values()))}",
              "Blank = not read, so staff type it in. Wrong = a different value was read.",
              "Not flagged = the app gave no warning about it. These matter most."]
    silent = [r for r in rows if r["flagged"] == "NO"]
    if silent:
        lines += ["", "Mistakes the app did not flag:"]
        lines += [f"  {r['file']}: {r['field']} is {r['expected']}, read as {r['read']}" for r in silent]
    if notes:
        lines += ["", "Notes:", *(f"  {n}" for n in notes)]
    new = [r for r in replies.values() if r.get("usage") and not r.get("cached")]
    if new:
        lines += ["", f"This run: {len(new)} files read, "
                      f"{sum(r['seconds'] for r in new) / len(new):.0f}s per file"]
        for model in sorted({m for r in new for m in r["usage"]}):
            used = [r["usage"][model] for r in new if model in r["usage"]]
            tokens = [sum(u[k] for u in used) for k in ("input_tokens", "output_tokens")]
            price = PRICES.get(model)
            cost = f", about ${(tokens[0] * price[0] + tokens[1] * price[1]) / 1e6:.3f}" if price else ""
            lines.append(f"  {model}: {len(used)} files, {tokens[0]:,} input and {tokens[1]:,} "
                         f"output tokens{cost}")
    lines += ["", f"Every value: {folder / 'report.csv'}"]
    return "\n".join(lines)


def main(argv=None) -> list[dict]:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--truth", type=Path, help="default: truth.csv or truth.json in the folder")
    parser.add_argument("--template", action="store_true", help="write a truth.csv to fill in")
    parser.add_argument("--engine", choices=["claude", "local"], help="default: as in .env")
    parser.add_argument("--yes", action="store_true", help="do not ask before spending money")
    args = parser.parse_args(argv)
    if not args.folder.is_dir():
        sys.exit(f"{args.folder} is not a folder")
    if args.template:
        write_template(args.folder)
        return []
    path = args.truth or next((p for p in (args.folder / "truth.csv", args.folder / "truth.json")
                               if p.exists()), None)
    if path is None:
        sys.exit("No truth.csv or truth.json found. Run again with --template to create one")
    truth = read_truth(path)
    if missing := [n for n in truth if not (args.folder / n).is_file()]:
        sys.exit("These files are in the truth list but not in the folder: " + ", ".join(missing))
    if not truth:
        sys.exit(f"{path} lists no files")
    if extra := [p.name for p in files_in(args.folder) if p.name not in truth]:
        print(f"Skipped, not in {path.name}: {', '.join(extra)}")

    engine = args.engine or get_settings().engine
    caches = {n: cache_path(args.folder, args.folder / n, engine) for n in truth}
    waiting = [n for n, c in caches.items() if not c.exists()]
    if engine == "claude" and waiting and not args.yes:
        print(f"{len(waiting)} file(s) will be sent to Anthropic, at very roughly $0.003 each, or $0.10 when the backup model is needed.")
        if input("Type yes to continue: ").strip().lower() != "yes":
            sys.exit("Stopped. Nothing was sent")

    lock, done = threading.Lock(), 0

    def work(name):
        nonlocal done
        reply = read_file(args.folder / name, caches[name], engine)
        with lock:
            done += 1
            print(f"  [{done}/{len(truth)}] {name}{': ' + reply['error'] if 'error' in reply else ''}")
        return name, reply

    with ThreadPoolExecutor(4) as pool:
        replies = dict(pool.map(work, truth))
    rows, notes, clean = score(truth, replies, engine)
    with (args.folder / "report.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, ["file", "field", "expected", "read", "result", "flagged"])
        writer.writeheader()
        writer.writerows(rows)
    text = report(rows, notes, clean, replies, truth, engine, args.folder)
    (args.folder / "report.txt").write_text(text, encoding="utf-8")
    print("\n" + text)
    return rows


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    main()
