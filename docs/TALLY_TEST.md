# Test the Tally import (about 20 minutes)

Do this once in a **test company** before importing into a real client's company.

**Version:** use TallyPrime 4.x or newer, including 7.x. Check it under F1 (Help) > About. If Tally asks for a file
format when importing, choose **XML (Data Interchange)**. No version has been tested yet. A free copy from
tallysolutions.com works in Educational Mode without a licence.

## 1. Make the sample files
In PowerShell:

    cd C:\Users\Smart_PC\Desktop\ca_product
    backend\.venv\Scripts\python scripts\make_tally_sample.py

This writes `1-masters.xml` (15 ledgers) and `2-vouchers.xml` (3 purchases, 1 sale) to `samples\tally`.

## 2. Make the test company
1. Start TallyPrime and choose **Educational Mode** (press T).
2. Create a company: name `InvoicePilot Test`, state **Maharashtra**, books beginning **1-Apr-2026**.
3. Enable GST (F11), state Maharashtra, GSTIN `27AABCS5678K1ZS` (a made-up number).

Educational Mode accepts vouchers only on a few days of a month, such as the 1st and 2nd. The sample
uses 1 and 2 December 2026. Real invoices with other dates need a licensed Tally.

## 3. Import the ledgers, then the vouchers
1. Alt+O (Import) > **Masters** > choose `1-masters.xml`. If asked about masters that already exist,
   choose **Ignore duplicates**, never "Modify" or "Combine opening balances".
2. Alt+O (Import) > **Transactions** > choose `2-vouchers.xml`.

Always import masters first. A voucher whose ledger is missing becomes an exception.

## 4. Check for errors
- [ ] The import summary shows **0 errors and 0 exceptions**, with 4 vouchers created.
- [ ] Alt+O (Import) > **Exceptions** is empty (TallyPrime 3.0 and later).
- [ ] `tally.imp`, if this version writes it, has no error lines. It is a text file, usually in the folder
      that holds `tally.exe`. To find and read it:

      Get-ChildItem "C:\Program Files\TallyPrime","C:\Users\Public\TallyPrime" -Recurse -Filter tally.imp -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName; Get-Content $_.FullName -Tail 40 }

## 5. Check the entries (Day Book, 1 to 2 December 2026)

| Voucher | Party amount | Other ledgers |
|---|---|---|
| Purchase, ref AB/101 | 3,280.00 Cr | Purchase @ 5% 2,000.35 Dr; Purchase @ 18% 1,000.00 Dr; Input CGST and Input SGST 140.01 Dr each; Round Off 0.37 **Cr** |
| Purchase, ref 101, Bengaluru Components | 11,912.00 Cr | Purchase @ 18% 10,000.00 Dr; Input IGST 1,800.00 Dr; TCS Receivable 11.80 Dr; Other Charges 100.00 Dr; Round Off 0.20 **Dr** |
| Purchase, ref 101, Raju Carpentry | 2,150.00 Cr | Purchase Exempt 2,150.00 Dr |
| Sales, S-1 | 5,901.00 Dr | Sales @ 18% 5,000.50 Cr; Output IGST 900.09 Cr; Round Off 0.41 Cr |

- [ ] The first party's name is exactly `M/s A & B "Super" <Traders>`.
- [ ] Open that party ledger: GSTIN `27AAAPL1234C1ZE`, state Maharashtra, registration type Regular.
- [ ] Outstandings > Payables shows bills AB/101, 101 and 101.
- [ ] The Trial Balance has no "Difference in opening balances".
- [ ] Input CGST ledger: type of duty is GST, tax type is Central Tax (shown as CGST in some versions).

## 6. Check for duplicates
- [ ] Import `2-vouchers.xml` again. The Day Book must still show **4** vouchers, not 8.
- [ ] Import `1-masters.xml` again with "Ignore duplicates". The list of ledgers must not grow.

If the vouchers double, stop and report it. Until it is fixed, never import the same file twice.

## 7. Then try a real client
1. Take a Tally backup.
2. In the app: Export > format **TallyPrime XML** > choose the client.
3. Step 1: type each party's ledger name exactly as it is in Tally, and say whether it is already there.
4. Step 2: download the new ledgers, if any, and import them under **Masters**.
5. Step 3: export the vouchers and import them under **Transactions**. Start with a few invoices.

## If something goes wrong
| Message | What to do |
|---|---|
| Ledger does not exist, or "Referenced master is missing" | The name differs from Tally. Correct it on the Export page or under Clients > Edit |
| Date is out of range | The date is outside the company's books, or Educational Mode does not allow that day |
| Nothing is imported | The "Tally company name" set on the client is not the company that is open |

Send the exact message, or a screenshot, with the Tally version. The best reference for a fix is one
correct purchase entered by hand in the same Tally and exported as XML.

## Known limits
- Credit notes, debit notes and reverse-charge invoices are left out and must be entered by hand.
- Vouchers carry amounts and ledgers only, not stock items.
- New purchase and sales ledgers are created without a GST rate or HSN. Set these in Tally if the client
  files GST returns from it.
- New parties with a GSTIN are created as "Regular". Change composition dealers by hand.
