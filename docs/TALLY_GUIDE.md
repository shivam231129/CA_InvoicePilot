# How to send bills from InvoicePilot AI to TallyPrime

The app does not connect to Tally directly. It makes two XML files, and you import them into Tally:

1. **Ledgers file** (`tally-1-masters-...xml`): new suppliers and customers.
2. **Vouchers file** (`tally-2-vouchers-...xml`): the purchase and sales entries.

> **Before you use this on a real client:** these files have not been tested in a real TallyPrime yet.
> Do the test in [TALLY_TEST.md](TALLY_TEST.md) first. It uses sample files and a test company.

## The short version

1. Approve the bills in the app.
2. Back up the client's Tally company.
3. **Export** > **TallyPrime XML** > choose the client.
4. Match each supplier and customer to a Tally ledger.
5. Download the new ledgers. Import them in Tally under **Masters**.
6. Export the vouchers. Import them in Tally under **Transactions**.
7. Check the Day Book against the app.

## Part A. Set up each client (once)

Done by a manager or administrator.

1. Open **Clients** and click **Edit** beside the client.
2. Open **Tally ledger names**.
3. In **Tally company name**, type the company's name exactly as it is in Tally. This helps stop an
   import into the wrong company.
4. Compare the other names with the client's Tally. Leave a box blank if the name shown is already right.
5. Click **Save client**.

| Used for | Name the app uses if you leave it blank |
|---|---|
| Purchases with GST | `Purchase @ 5%`, `Purchase @ 18%` and so on |
| Purchases without GST | `Purchase Exempt` |
| Sales with GST | `Sales @ 5%`, `Sales @ 18%` and so on |
| Sales without GST | `Sales Exempt` |
| GST on purchases | `Input CGST`, `Input SGST`, `Input IGST`, `Input Cess` |
| GST on sales | `Output CGST`, `Output SGST`, `Output IGST`, `Output Cess` |
| TCS | `TCS Receivable` (purchases), `TCS Payable` (sales) |
| Charges after tax | `Other Charges` |
| Round off | `Round Off` |

**One ledger for all GST rates?** Type its name without `{rate}`, for example `Purchase Account`.

## Part B. Send bills to Tally (each time)

### 1. Get the bills ready
- Correct everything marked in red, then approve the bills. Only approved bills are sent.
- **Back up the Tally company.**

### 2. Choose the bills
1. Open **Export**.
2. Format: **TallyPrime XML**. Then choose one client.
3. Set **Invoice date from** and **to**. The first time, choose a short period with only a few bills.
4. Read the yellow box, if there is one. It lists the bills left out and the reason for each.

### 3. Match suppliers and customers (Step 1 on the screen)
For each name:
1. Type the **exact ledger name in Tally**.
2. Under **Is it in Tally now?** choose **Yes, already there** or **No, create it**.
3. Click **Save ledger names**. The app remembers them for next time.

If you see "Looks like the party that uses...", check first. It may be the same supplier under a
slightly different name.

### 4. Create the missing ledgers (Step 2 on the screen)
1. Tick **Also create the purchase, sales, tax and round off ledgers** only for a new Tally company.
2. Click **Download new ledgers**. If the button is grey, there is nothing to create.
3. In Tally, open the client's company and press **Alt+O** > **Masters**.
4. If Tally asks for the file format, choose **XML (Data Interchange)**. Then choose the ledgers file.
5. For ledgers that already exist, choose **Ignore duplicates**. Never choose "Modify" or "Combine
   opening balances".

### 5. Send the vouchers (Step 3 on the screen)
1. In the app, click **Step 3. Export vouchers**. The bills are now marked as exported.
2. In Tally, press **Alt+O** > **Transactions** and choose the vouchers file.

Always import the ledgers before the vouchers.

### 6. Check in Tally
- [ ] The import message shows 0 errors, and the same number of vouchers as the app.
- [ ] **Alt+O** > **Exceptions** is empty (TallyPrime 3.0 and later).
- [ ] In the Day Book, the dates, suppliers and totals of a few bills match the app.
- [ ] The GST on those bills is in the right ledgers.

## What you must still do by hand in Tally

| Item | What to do |
|---|---|
| **TDS** | The voucher does not include TDS, even when the app suggests it. See the app's **GST and TDS** page and make the TDS entry in Tally |
| **Blocked or held GST credit** | The voucher still puts the GST in the Input GST ledgers. Correct it in Tally, for example for car or restaurant bills |
| **Credit notes and debit notes** | Not sent. Enter them by hand |
| **Reverse charge bills** | Not sent. Enter them by hand |
| **Stock items** | Not sent. Only ledgers and amounts are sent |
| **GST rate and HSN on new ledgers** | Set them in Tally if the client's GST returns are made from Tally |
| **Composition dealers** | New suppliers with a GSTIN are created as "Regular". Change these by hand |

## If something goes wrong

| Problem | What to do |
|---|---|
| "Ledger does not exist" or "Referenced master is missing" | The name differs from Tally. Correct it in the app, export again and import again |
| "Date is out of range" | The date is outside the company's books. In Educational Mode, only the 1st, 2nd and 31st are accepted |
| Nothing is imported | Check that the company open in Tally has the same name as **Tally company name** in the app |
| The Export button is grey | No voucher is ready, or a supplier or customer still needs a ledger |
| A bill is missing from Export | It is not approved, is outside the dates, or was already exported. An Excel or CSV export also counts. Tick **Include invoices already exported** |
| The ledgers file was lost before import | In step 1 on the screen, change those names back to **No, create it**, save, and download again |
| "It does not add up" | Reopen the bill, correct the amounts, approve it and export again |
| "The GST rate is not clear" | Reopen the bill, fill in **Tax by rate**, approve it and export again |
| A bill was wrong and is already in Tally | Correct it in both places. Do not rely on a second import to replace the first entry |

If the same vouchers appear twice in Tally, stop. Restore the backup and report it before importing again.

When you report a problem, send the exact message or a screenshot, and the Tally version (**F1** > **About**).
