# InvoiceIQ

InvoiceIQ helps an Accounts Payable team check supplier invoices. You upload an invoice PDF. The app reads it, compares it with the vendor list, purchase orders (POs) and earlier invoices, and recommends **Approve**, **Manual Review** or **Reject/Block** with the reasons. It never pays an invoice.

## Set up (Windows, PowerShell)

Everything runs on your computer. No API key is needed, and no invoice data is sent to an external service.

### 1. Python packages

You need Python 3.13. Run these commands in this folder:

```
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Mac or Linux: use `python3.13 -m venv .venv` and `.venv/bin/python`.

### 2. Tesseract OCR (needed for scans)

`pip` installs `pytesseract`, but that is only the connection. The Tesseract program itself must be installed separately.

1. Download the 64-bit installer from the [UB Mannheim page](https://github.com/UB-Mannheim/tesseract/wiki) and run it.
2. Keep the suggested folder, normally `C:\Program Files\Tesseract-OCR`. If you choose another folder, use a new, empty one, because the uninstaller deletes the whole folder. English is included, and you need no other language.
3. Add the folder to PATH. Press the Windows key and search for **Edit environment variables for your account**. Select **Path**, **Edit**, **New**, paste the folder, and click **OK** in both windows.
4. Close PowerShell and VS Code, open them again, and check:

```
tesseract --version
```

You should see a version number.

The app looks for Tesseract in this order: the variable `TESSERACT_CMD`, then PATH, then `C:\Program Files\Tesseract-OCR`, then `Tesseract-OCR` in your own folder `AppData\Local\Programs`. So step 3 is optional with these folders. If you cannot change PATH, set the full path before you start the app:

```
$env:TESSERACT_CMD = "D:\Tools\Tesseract-OCR\tesseract.exe"
```

Mac: `brew install tesseract`. Debian or Ubuntu: `sudo apt-get install tesseract-ocr`.

Without Tesseract, digital PDFs still work. Scans go to Manual Review with a clear message.

The app starts Tesseract to see if it really works. The sidebar shows **OCR is ready** or **OCR is not available**. The upload pages show a warning only when OCR is not available. After an installation, click **Check again**. If the warning stays, restart the app, because a change of PATH reaches only programs that you start later.

## Run

```
.venv\Scripts\python -m streamlit run app.py
```

If the virtual environment is active, `streamlit run app.py` does the same. The app opens at http://localhost:8501.

### Processing several invoices at once

Open **Process a batch**, select up to 50 PDFs, and click **Process batch**. The page **Process invoice** for a single PDF works as before.

- The invoices are processed one after the other, in the order of the file list. Each result is saved before the next invoice starts. So the next invoice sees it in the duplicate check and in the PO balance.
- A progress bar and one box per invoice show the real stages.
- The table shows the result of every file. Select a row to see its fields, OCR confidence, checks, reasons and the full record.
- A file that cannot be used, such as a damaged PDF, gets the result **Not processed**. The others continue.
- Every file is counted once in the summary. A repeated upload of a waiting invoice counts under Manual Review, but it creates no new task.
- Stay on the page until the batch is finished. If you leave, the finished invoices are kept and the rest are not processed. You can upload the complete batch again, because invoices that are already saved are recognised as duplicates.

### Demo: batch processing

The folder `demo_batch/` has 10 files that show the important cases. It takes about 10 seconds.

1. Refresh the page, or open **History** click **Reset my demo data** and confirm. Without this, invoices from earlier runs are shown as duplicates. Do not refresh during the demo, because the results are lost.
2. Open **Process a batch**. Click **Upload**, open `demo_batch`, press Ctrl+A and click **Open**.
3. Check that the files are listed from 01 to 10. The order matters for files 01/02, 04/05 and 06/07.
4. Click **Process batch** and watch the progress. The summary must show **3 Approved, 4 Manual Review, 2 Reject/Block, 1 Not processed**.

| File | Result | What it shows |
|---|---|---|
| `01_clean_invoice` | Approve | The normal case |
| `02_same_invoice_again` | Reject/Block | Duplicate of an approved invoice in the same batch |
| `03_clean_scan` | Approve | Local OCR with confidence scores |
| `04_price_too_high` | Manual Review | More than 2% above the PO |
| `05_price_too_high_again` | Manual Review | Duplicate of a waiting invoice: a link to file 04, no second task |
| `06_part_invoice_fits` | Approve | Part of a PO |
| `07_part_invoice_over_balance` | Manual Review | Too high because file 06 already used a part of the PO |
| `08_blocked_vendor` | Reject/Block | Vendor with the status Blocked |
| `09_handwritten_bill` | Manual Review | OCR does not guess an unclear total |
| `10_damaged_file` | Not processed | One bad file does not stop the batch |

5. Click row 3 and open **Extracted fields** to show the OCR confidence. Click row 7 to show the PO balance in the reasons.
6. Open **Review queue**. It has 3 tasks: files 04, 07 and 09. File 08 is blocked, so it is only in **History**.
7. Open **Dashboard**. It shows 9 processing runs = 7 unique invoices + 2 duplicate attempts. The damaged file is not a run. Click **Manual Review** to see its 3 invoices, then click a row to open one.

### The dashboard

- **Processing runs** are all saved results. They are always the sum of three types: **unique invoices**, **duplicate attempts** (the same invoice was uploaded again) and **replaced runs** (a person corrected the fields, read the file again or resubmitted it, so a newer run counts).
- **Auto-approved:** invoices that passed every check without a person, divided by all invoices. Invoices that a person corrected or approved do not count here.
- **Waiting for review:** the number of open tasks and their total in INR. It is always the same as the number of rows in the review queue. Blocked invoices do not count here. "+ 1 unclear" means that one more invoice has an unknown amount or another currency.
- **What InvoiceIQ decided** is the decision of the rules. **Where the invoices are now** is the status after human reviews. Both add up to the unique invoices.
- **Click Approved, Manual Review or Reject/Block** to see the invoices behind the number. Click a row to open the complete result below the table. Click another decision to switch, or **Clear selection** to go back. The number and the list use the same data (`invoices_with` in `core/metrics.py`). Duplicate attempts are not in these lists. **History** shows them as "Duplicate attempt".
- **Why invoices were not approved automatically:** the number of invoices that each check stopped. One invoice can have several reasons, so the bars can add up to more than the number of invoices.
- The tabs at the bottom show the open tasks, all PO balances and the latest runs. Click a row to open it in the review queue or in the history.

### Tables

Click any cell of a row to open the invoice. Long names and reasons continue on the next line. **Main reason** shows the first reason, and "(+2 more)" means that the opened invoice shows two more. If the screen is too small for all columns, scroll the table to the right.

### Manual Review and Reject/Block

| Decision | Status | Where |
|---|---|---|
| Manual Review | Waiting for review, until a person approves or rejects it | **Review queue** and **History** |
| Reject/Block | Blocked by a rule. This is final, nobody has to act. | **History** only |

If a blocked invoice was read wrongly, open it in **History** and use **Correct it and check again**. The checks then run again with the corrected fields. Both runs stay in the history.

### Uploading the same invoice again

An invoice is identified by vendor + invoice number. Spaces, hyphens and other symbols do not matter. The same PDF file is also recognised when its number cannot be read.

| The earlier invoice | What happens |
|---|---|
| was approved | Reject/Block, with the number of the earlier run |
| waits in the review queue | A link to the existing task |
| was rejected by a person or blocked by a rule | The earlier result is shown. **Resubmit this invoice** checks it again, with a reason. |

A repeated upload never creates a second task. It stays in the history as a duplicate upload and does not count as an invoice.

To start again, open **History**, click **Reset my demo data** and then **Yes, delete my data**. **Cancel** changes nothing.

### Several visitors

Every visitor works alone. When somebody opens the app, they get their own empty database and upload folder. The duplicate check, PO balances, review queue, dashboard and history use only this data. **Reset my demo data** deletes only the visitor's own data.

A visitor is one browser session, not a person. There is no login.

| What happens | Result |
|---|---|
| The visitor opens another page from the menu of the app | The data stays |
| The connection is lost for a short time (up to about 2 minutes) | The data normally stays |
| The visitor refreshes or closes the page, or types an address by hand | The visitor starts again with empty data. The old data cannot be opened again. |
| The visitor opens a second tab or browser | It is a new visitor with separate data |
| The app restarts or goes to sleep | Everybody starts again |

Data of old sessions is deleted when a new visitor comes and the old session was not active for 24 hours (`KEEP_VISITOR_HOURS` in `core/config.py`). The owner of the app can still see the files on the server. So use sample invoices only.

## Update from an earlier version

1. Stop the app and make a copy of your complete project folder.
2. Copy the new files over the old ones. Keep your `storage` folder.
3. Delete the files that version 3 does not use: `tests/test_llm_reader.py`, `.env.example` and `.env`. If you made an API key only for this app, delete the key in your account too.
4. Install the new packages and remove the old ones:

```
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip uninstall -y anthropic python-dotenv
```

5. Install Tesseract (see above).

From version 3.6, every browser session starts with empty data. So the app does not open your old `storage/invoiceiq.db` any more. The file is not deleted.

The next two paragraphs apply only if you stop at version 3.4 or 3.5. At the first start of version 3.4, the app saves a copy of the database as `storage/invoiceiq-before-version-3.4.db`. Then it takes blocked invoices out of the review queue. They get the status "Blocked by a rule". No run is deleted.

If you come from version 1, the app also saves `storage/invoiceiq-before-version-2.db` and closes the duplicate tasks in the review queue.

## Test

```
.venv\Scripts\python -m pytest
```

This tests all 22 sample PDFs. The scans really run through Tesseract, so it takes a few minutes. If Tesseract is not installed, the tests that need it are skipped. Look for "skipped" in the last line.

## Scans and OCR confidence

A page is a scan if one of these is true:

- it has almost no text
- a picture covers more than half of the page, or lies over text
- the page has invisible text

Many scanners save a picture plus an invisible text layer. That text can be wrong, and nobody can see it. So the app ignores it and reads the picture. If one page of a PDF is a scan, all its pages are read with OCR.

The app makes a 300 dpi image of the page. Then it straightens the page: it turns a page that lies on its side or upside down, and it corrects a tilt between 2 and 10 degrees. Other pages are not changed. After that, Tesseract reads the words in two steps:

1. It reads the whole page.
2. The app paints over all words that were read, and Tesseract reads what is left.

The second step is needed because some Tesseract versions skip a clearly printed line. For example, version 5.5.0 did not read the line with the date of sample 06. The second step only adds lines that were skipped. It never replaces a word, so it cannot make an unclear value look clear. It makes a scan about 2 seconds slower.

Tesseract gives each word a confidence from 0 to 100. A field gets the score of its least certain word.

A scan goes to Manual Review if:

- the vendor, invoice number, date, PO number, currency, subtotal, tax, total or an item is below 70%
- OCR found two different values for the same field
- a value is not readable, or the amount is not a clear number
- there is no complete item row, because then the sums cannot confirm the amounts

The weak value is shown, but it is not used. All normal rules still apply to a scan. An unclear GSTIN gives only a warning, and the vendor is matched by name.

If the vendor name on a scan is not in the vendor list:

| OCR confidence of the name | Similar to a known vendor? | Result |
|---|---|---|
| below 90% | does not matter | Manual Review |
| 90% or more | yes, 0.85 or more | Manual Review |
| 90% or more | no | Reject/Block |

A vendor with the status Blocked always gives Reject/Block when its name can be read. In a digital PDF, an unknown vendor is always blocked. The settings are `VENDOR_BLOCK_CONFIDENCE` and `VENDOR_NAME_SIMILAR`. Together with the 70% limit (`OCR_MIN_CONFIDENCE`), they are in `core/config.py`.

## Packages

| Package | Why |
|---|---|
| `streamlit` | The screens. It also installs `altair`, which draws the two dashboard charts |
| `pandas` | Reads the CSVs and shows tables |
| `PyMuPDF` | Gets the text of digital PDFs and makes page images |
| `pytesseract` | Added in version 3. Starts Tesseract and returns its words |
| `pillow` | Added in version 3. Straightens the page image and hands it to pytesseract |
| `pytest` | Runs the tests |
| Tesseract (a program, not a Python package) | Added in version 3. The OCR itself |

Removed in version 3: `anthropic` (the Claude API), `pydantic` (described the answer of the API) and `python-dotenv` (loaded the API key).

## Put the app online (Streamlit Community Cloud, free)

The Cloud runs the app on its own Linux computer. Your PC and your Windows installation of Tesseract are not used.

1. Create a repository on GitHub, for example `invoiceiq`. Choose **Public**, so that the app is public too.
2. Upload the **contents** of this folder, not the folder itself. `app.py`, `requirements.txt` and `packages.txt` must be at the top level. Do not upload `.venv` and `storage`. Check that the folder `.streamlit` is there too.
3. Open [share.streamlit.io](https://share.streamlit.io), sign in with GitHub and click **Create app**. Choose that you already have an app.
4. Select the repository and the branch `main`. The main file is `app.py`.
5. Open **Advanced settings** and choose Python **3.13**. Leave the secrets empty. Save and deploy.
6. Wait a few minutes. `packages.txt` installs Tesseract (`tesseract-ocr`, with English and the data for page rotation). `requirements.txt` installs the Python packages.
7. Check that the sidebar shows **OCR is ready**. Then upload these samples from `invoices/`:

| File | Expected |
|---|---|
| `01_clean_digital` | Approve |
| `02_scan_smudged_amounts` | Manual Review |
| `06_clean_scan` | Approve |
| `22_handwritten_unclear_total` | Manual Review |

8. Open the link in a private browser window. If it asks you to sign in, click **Share** in the app and make it public.

Good to know:

- The app sleeps after 12 hours without visitors, and waking it takes some time. Open it before a demo.
- The Cloud uses Debian 11 with Tesseract 4.1.1. All tests also pass with this version. The Cloud itself was not tested yet.
- `storage/` is not permanent there. All data is deleted when the app restarts.
- **Uploaded invoices go to Streamlit's servers in the United States.** Use only the sample invoices there.

## How it works

```
PDF
 |  core/extract_text.py     digital PDF: text. Scan: page images
 |  core/extract_fields.py   chooses the reader; missing or unclear = empty
 |     digital: basic_reader.py
 |     scan:    straighten.py, ocr.py (Tesseract), then scan_reader.py
 |  core/rules.py            7 stages of plain Python rules
 |  core/database.py         SQLite: every run and all accepted invoices
 v
app.py                       result, review queue, dashboard, history
```

`core/pipeline.py` calls these parts in order. `core/batch.py` calls the pipeline once for each file.

| File | Job |
|---|---|
| `app.py` | All Streamlit screens. No business rules. |
| `look.py` | Cards, decision colours and charts |
| `.streamlit/config.toml` | Main colours and Streamlit settings |
| `assets/` | Logo and page icon |
| `core/metrics.py` | The numbers on the dashboard |
| `core/config.py` | Settings: tolerance, limits, OCR confidence, logging |
| `core/load_data.py` | Reads and checks the four CSVs |
| `core/extract_text.py` | Opens the PDF, finds out if it is a scan or has hidden text |
| `core/extract_fields.py` | Chooses the reader for a digital PDF or a scan |
| `core/basic_reader.py` | Finds the fields in the text of a digital PDF |
| `core/straighten.py` | Turns a scanned page upright and corrects a tilt |
| `core/ocr.py` | Runs Tesseract and returns rows of words with their confidence |
| `core/scan_reader.py` | Finds the fields of a scan and marks unclear ones |
| `packages.txt` | System programs for Streamlit Community Cloud |
| `core/normalise.py` | Compares amounts, dates and names in different formats |
| `core/duplicates.py` | Finds out if an invoice is already known |
| `core/matching.py` | Finds the vendor and the PO |
| `core/rules.py` | All checks and the final decision |
| `core/visitors.py` | Gives every visitor a separate folder and deletes old ones |
| `core/database.py` | Saves runs, history and human reviews |
| `core/pipeline.py` | Runs the stages and saves the result |
| `core/batch.py` | Processes several files one after the other |
| `data/` | The four reference CSVs |
| `invoices/` | 22 sample PDFs to upload by hand |
| `demo_batch/` | 10 files for the batch demo |
| `storage/` | Created by the app: one folder per visitor with database and uploaded PDFs, and one log file |
| `tests/` | Automated tests. Only this folder uses `expected_results.csv`. |

The business rules and the assumptions behind them are in `DECISIONS.md`.

## Known limits

- **Handwriting is not reliable.** Tesseract is made for printed text. It can be wrong with a high confidence, and it does not say that a text is written by hand. Such invoices normally go to Manual Review, because the sums cannot confirm them.
- **Poor scans go to Manual Review.** This is normal for strong noise, blur, shadows or a low resolution. The app does not try to repair such pages.
- **A quantity of one digit is often not read** on a scan. The sums can then not confirm the amounts, so the invoice goes to Manual Review.
- **A known vendor can be blocked by mistake** if a blurry scan shows only a part of its name clearly. Open it in **History** and correct the name.
- **Only known labels are found**, such as "Invoice No" and "PO Number". They are in `LABELS` in `core/basic_reader.py`. An invoice with other labels goes to Manual Review.
- **A misread invoice number with a high confidence can hide a duplicate.**
- **An unknown vendor on a scan is not always blocked automatically.** If its name is unclear or looks like a known vendor, the invoice goes to Manual Review. Nobody can approve it there until the vendor name matches the vendor list.
- No login, and the data lasts only as long as the browser session. Do not put real invoices in a public copy of the app.
- One invoice per PDF.
- Invoices with discounts or delivery charges go to Manual Review if the sums do not agree.
- On hosting with temporary disks, `storage/` can be deleted when the app restarts.
