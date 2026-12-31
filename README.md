# InvoicePilot AI

Invoice automation for CA firms in India. **Current state: Phase 1 (invoice automation) is built;
not yet piloted or ready for live client data (see "Before real client data").**

Upload invoices for a client, let the system read them, check and correct the flagged fields beside
the original, approve, and export to Excel, CSV or Tally XML. Every step is recorded.

## Requirements (Windows)
- Python 3.11 or newer, Node.js 22.12 or newer, PostgreSQL 16 or newer

Commands are for **Command Prompt**, starting from the project folder.

## Set up (once)

    "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -c "CREATE DATABASE invoicepilot_db;"
    copy .env.example .env
    notepad .env
    python -m venv backend\.venv
    backend\.venv\Scripts\python -m pip install -r backend\requirements.txt
    cd frontend
    npm install

In `.env`, replace `password` with your PostgreSQL password. Special characters must be encoded
(`@` = `%40`, `#` = `%23`, `:` = `%3A`, `/` = `%2F`, `%` = `%25`).

## Create or update the tables (now, and after every update)

    backend\.venv\Scripts\alembic -c backend\alembic.ini upgrade head

## Run
Double-click `start.bat`. It opens two windows and then the site. Or start each part by hand:

Window 1, the backend:

    cd backend
    .venv\Scripts\python -m uvicorn main:app --port 8000

Window 2, the frontend:

    cd frontend
    npm run dev

Open http://localhost:5173 and register your firm. API docs: http://localhost:8000/docs

## Turn on AI reading
Put an Anthropic API key in `.env` as `ANTHROPIC_API_KEY` and restart the backend.

| | With a key (Claude) | Without a key (offline) |
|---|---|---|
| PDF with real text | Yes | Simple layouts only |
| Scanned PDF, JPG, PNG | Yes | Clear ones, simple layouts only |
| Line items, several invoices in one file | Yes | No |
| Where the document goes | Sent to Anthropic, which charges per use | Stays on the server |

Every document goes through these steps, in `backend/app/invoice_processing/pipeline.py`:

1. **OCR of every page, always first, on this computer.** It uses PaddleOCR's PP-OCRv6 models, run by RapidOCR
   because PaddleOCR's own engine has no build for Python 3.14. Sideways and upside-down pages are turned.
2. **Quality check.** The score (0 to 1) is the share of the text that was read with confidence, less 0.15 for each
   detail whose label was read but not its value. A detail that is not printed costs nothing, and
   neither does "GSTIN: Not provided" or an invalid GSTIN that the PDF's own text confirms (staff are still warned).
   A photo whose left edge is cut off ("ill No", "ub Total") counts as unclear, whatever its score.
3. **Score at or above `OCR_QUALITY_THRESHOLD` (0.9):** only the text goes to Claude, with the prompt in
   `ocr_prompt.md`. For a digital PDF this is the PDF's own text, once the OCR confirms that it is what is visible.
4. **Below it, or cut off:** Claude Vision reads the document in one call. When only some pages are unclear, only those are
   sent as pictures. Vision is also used when the text extraction is incomplete or not supported by the OCR text.
5. If Vision fails too, the document is marked as needing manual review.

Each reading is logged in the `audit_logs` table (`details -> processing`): OCR score, why Vision was used, and the
result, without anything from the bill. `GET /api/v1/dashboard` counts how often Vision was used (`ocr`).

Claude Haiku 5.5 does the reading, for well under one US cent a bill. When the app's checks find a problem
in its reading, staff correct it. To have a stronger model read such bills again (about 7 cents each), set
`ANTHROPIC_BACKUP_MODEL=claude-opus-5-6` in `.env`. The invoice's history shows which model was used.

The confidence shown beside a field is the reader's own estimate, not a measured accuracy.
To measure accuracy, see "Measure the accuracy".

## Turn on "Forgot password" emails
1. In the Google account that will send the emails, turn on 2-Step Verification.
2. Create an app password at https://myaccount.google.com/apppasswords
3. Put both in `.env`, as `EMAIL_ADDRESS` and `EMAIL_APP_PASSWORD`, and restart the backend.
4. Test it: `backend\.venv\Scripts\python scripts\test_email.py` sends an email to that same address.

The link in the email opens `APP_URL`. The default, http://localhost:5173, works only on this computer:
set it to the real address when others use the site. Without email, an administrator sets a new password
for a person on the Team page.

## Try it with sample invoices

    backend\.venv\Scripts\python scripts\make_samples.py

This writes made-up invoices to `samples\`, including a duplicate, a wrong total, a scan, a faded
photo, a two-page invoice with two GST rates, and a reverse-charge invoice.

## Measure the accuracy
1. Put 20 to 50 real invoices in a folder named `evaluation` (Git ignores it).
2. Create the answer sheet, then fill in `evaluation\truth.csv` with what each invoice prints.
   Empty means "not printed on the invoice"; `?` means "do not check".

       backend\.venv\Scripts\python scripts\evaluate.py evaluation --template

3. Run the test. It asks before sending anything to Anthropic, because that costs money.

       backend\.venv\Scripts\python scripts\evaluate.py evaluation

The report shows, for each field, how many were exactly right, left blank or wrong, and which
mistakes the app did not flag. Results are saved, so a second run is free until something changes.

## Roles
| | Staff | Manager | Administrator |
|---|---|---|---|
| Upload, correct, decide on duplicates, export | Yes | Yes | Yes |
| Approve, return, reject, reopen; manage clients; delete bills; see activity | | Yes | Yes |
| Manage the team; delete a client with all its data | | | Yes |

All staff can see all of the firm's clients.

## Many bills in one PDF
Upload it like any other file (up to 100 MB and 100 pages; JPG and PNG up to 20 MB). A PDF of more than one page goes
through these steps in the background, and carries on where it was after a restart:

1. OCR of every page. The text and the page number are kept, for blank pages too.
2. Pages are put together into bills (`invoice_processing/page_groups.py`). Bill number, seller, GSTIN, date, heading,
   buyer and "Page 1 of 2" are weighed together. The bill number alone never decides.
3. Each bill is read on its own by the steps above. If one bill fails, the others are not affected.

**Upload > Pages** shows the count of every page, and which page went to which bill:
- A page in no bill (blank, terms and conditions, unknown) waits there until staff place it or mark it "Not a bill".
- A bill marked "Check these pages" cannot be approved until staff confirm or correct its pages.
- Moving a page reads only the changed bills again. Bills that are approved or exported must be reopened first.

Two bills printed on the same page stay in one group; both are listed if Claude finds both.
Every automatic grouping, correction and confirmation is in the activity log.

## Rules worth knowing
- Amounts are checked to the paisa. Two sums must hold:
  - line items + taxable charges - discount = taxable value (a gap of up to 1 rupee is a warning)
  - taxable value + charges after tax + GST + cess + TCS + round off = grand total
- Nothing is changed to make a sum work. A round off that is not printed is suggested, never filled in.
- A round off above 1 rupee, a tax that does not match its rate, or CGST/SGST against IGST that does
  not match the states is an error. SEZ supplies and place of supply are taken into account.
- A bill of supply or an unregistered bill must not charge GST; if it does, that is an error.
- An invoice with errors can be approved only with a comment; the accepted errors are recorded.
- Possible duplicates (same client) must be confirmed or dismissed before approval.
- Approved and exported invoices are locked until a manager reopens them.
- Deleting is permanent: the uploaded file and everything read from it go. An approved or exported bill
  must be reopened first. Deleting a client removes all its bills, approved ones too, and needs its name typed.
- The activity log is kept, including who deleted what. Backups and files already exported are not touched.
- Exporting marks invoices as exported, so they are not exported twice by accident.
- Tally export works per client in three steps: match each supplier or customer to its exact Tally
  ledger, download a masters file with only the new parties, then export the vouchers. A party is
  remembered by GSTIN, or by name without one, so it is never created twice by the app.
- Purchase and sales are split by GST rate (`Purchase @ {rate}%`). Set other names on the client.
- Invoices that Tally cannot take (not adding up exactly, credit and debit notes, reverse charge) are
  listed and left out; the rest are exported.
- **The files follow Tally's documented format but have not been imported into a real TallyPrime yet.**
  Follow [docs/TALLY_TEST.md](docs/TALLY_TEST.md) first. Daily use: [docs/TALLY_GUIDE.md](docs/TALLY_GUIDE.md).

## GST and TDS work
On each purchase, the **Tax decision** card suggests input credit, reverse charge and TDS, with the reason and
the section. A manager or administrator confirms or changes it; a change needs a note. The **GST and TDS** page
shows one client's month: GSTR-3B and GSTR-1 workings, GSTR-2B match, reverse charge, TDS and an Excel file.

- Set "Must deduct TDS?" and "Turnover above 10 crore?" on each client first.
- The suggestions are fixed rules in `backend/app/services/tax_rules.py`, as understood in December 2026, mostly
  from secondary sources. A CA must check the rules before use, and again whenever the law changes.
- Only approved bills with confirmed tax count. A correction after that makes the decision out of date.
- Credit comes from GSTR-2B: limited to the smaller of the bill and GSTR-2B. Rows without a confirmed bill are held.
- The first rule that applies decides the credit: possible duplicate (hold), credit note (reverse), no GST (no credit),
  missing page (hold), open error (hold), section 17(5) (blocked), no buyer GSTIN (hold), then claim.
- When a bill prints no taxable total, the total is checked against the sum of its lines. The value stays blank for staff.
- Freight or another charge that the bill calls already included is not added again; a note says so.
- A code with an impossible length is ignored, and the words of the line decide the kind of payment.
- A possible duplicate is left out of the supplier's TDS total until someone chooses "Not a duplicate".
- Credit note amounts are negative in the Excel, CSV and working papers. Tally leaves them out, to be entered by hand.
- When a TDS limit is crossed, the crossing bill carries the earlier bills of that supplier too.
- Not covered: filing, credit held earlier and claimed later, payments (rule 37, 180 days), rules 42 and 43, IMS,
  amendments (B2BA, CDNRA), ISD, imports of goods, TDS on payments abroad, and TDS returns.
- **The GSTR-2B reader follows published samples. It has not been tried with a file from the live portal yet.**

## Tests

    backend\.venv\Scripts\python -m pytest

Tests use their own database (`invoicepilot_test`), never yours. In Git Bash, `sh scripts/test_all.sh`
runs the files at the same time. The Claude tests use a fake server, so they cost nothing.

## Before real client data
- Serve over HTTPS, set `COOKIE_SECURE=true` and `ALLOW_REGISTRATION=false`.
- Use a strong PostgreSQL password. Encrypt the disk that holds PostgreSQL and `storage\`.
- Back up PostgreSQL and `storage\` together.
- Agree with the firm how long records are kept before anything is deleted. Tax and company law require
  books and bills to be kept for years.
- Tell the firm that documents go to Anthropic when AI reading is on, and get its written consent.
- Run one backend process only: the document queue and sign-in limits assume it.

## Where things are
| Path | What it does |
|---|---|
| `backend/app/api/v1/` | Routes |
| `backend/app/invoice_processing/` | Reading (Claude and offline), validation, duplicate rules |
| `backend/app/services/` | Background worker, file storage, exports, audit log |
| `backend/app/db/tenant.py` | `firm_select()`: every query on firm data must start here |
| `frontend/src/pages/` | One file per screen |
| `storage/` | Uploaded files; never public, never committed |
