# InvoiceIQ: design decisions

Change this file when a rule changes.

## Decided by Nagendra

**D1. Structure.** `app.py` for the screens, `core/` for processing, `data/` and `invoices/` for input, `tests/` for expected results.

**D2. No PO number, but exactly one strong match: Approve.** Vendor, item description, and available quantity and unit price must match. A weak match or a conflict goes to Manual Review. Two or more strong matches also go to Manual Review.

**D3. Tolerance is 2%, before tax.** Above 2% goes to Manual Review.

**D4. `expected_results.csv` is only for tests.** The app works without it.

**D5. The reader only reads.** Missing or unclear values stay empty. They are never filled from the PO. Python rules decide.

**D6. Unknown and blocked vendors are separate checks** with their own messages. Both give Reject/Block.

**D7. Uploading the same invoice again.** Identity is vendor + invoice number without spaces and symbols. Approved before: Reject/Block. Waiting for review: link to the existing task. Rejected by a person or blocked by a rule before: show the earlier result, and a person must resubmit it with a reason. None of these creates a new task. Every attempt stays in the history, but does not count as an invoice. Only one open task per invoice can exist.

**D8. Everything runs locally** (version 3). PyMuPDF reads digital PDFs and Tesseract reads scans. No external AI service and no API key.

**D9. OCR confidence limit is 70%.** If the vendor, invoice number, date, PO number, currency, subtotal, tax, total or an item is below it, the value is not used and the invoice goes to Manual Review.

**D10. An unclear GSTIN on a scan gives a warning only.** It is not used, and the vendor is matched by name.

**D11. An unknown vendor on a scan is blocked only if its name is certain** (version 3.1). A name with low OCR confidence, or a name that looks like a known vendor, goes to Manual Review. A similar vendor is only a hint and is never selected automatically. Blocked vendors, digital PDFs and names corrected by a person follow D6 without a change.

**D12. A batch is processed one invoice at a time** (version 3.2), with the same pipeline as a single upload. Nothing runs in parallel, so the duplicate check and the PO balance are always up to date. One failed file does not stop the batch.

**D13. Look: navy sidebar, white cards and charts** (version 3.3). Chosen from three designs.

**D14. Only Manual Review creates a task** (version 3.4). Reject/Block is a final result of the rules. It is in the history with the status "Blocked by a rule", but not in the review queue and not in "Waiting for review". Before version 3.4, blocked invoices also waited in the queue.

**D15. Tesseract stays the only OCR engine** (version 3.5). A second engine was tested and not added, to keep the app simple. Scans are straightened first. They are not cleaned in any other way, because noise removal, contrast and black-and-white conversion made clean scans worse in a test.

**D16. Text that a person cannot see is not trusted** (version 3.5). If a page has invisible text, or a picture that covers text or more than half of the page, OCR reads the visible page. A scan needs clear OCR values as before, so hidden text can no longer cause an approval.

**D17. Every visitor has separate data** (version 3.6). One browser session is one visitor with its own SQLite file and upload folder. There is no login and no external database. A page refresh starts a new, empty session.

**D18. The decision counts on the dashboard open a list of their invoices** (version 3.7). The counts and the lists use the same data: unique invoices, without duplicate attempts and replaced runs. The metrics did not change.

**D19. "Reset my demo data" asks for a confirmation** (version 3.7). It still deletes only the data of the current visitor.

## Assumptions, not confirmed by Nagendra

**A1. Part invoices use a running total.** Earlier accepted invoices + this invoice are compared with the PO amount. More than 2% over the PO goes to Manual Review. Less than the PO passes as a part invoice. The formula in D3 alone would send case 13 to Manual Review, but the answer key expects Approve.

**A2. Unit prices use the same 2% limit**, up and down. This finds a wrong price even when the invoice covers only a part of the PO.

**A3. "Strong match" means:** description at least 85% similar, same quantity, unit price and amount before tax within the tolerance.

**A4. The tolerance comes from `tolerance_percent` of the PO.** If it is empty, `DEFAULT_TOLERANCE_PERCENT` in `core/config.py` is used.

**A5. Only accepted invoices count for the PO balance**: automatic approvals and approvals by a reviewer.

**A6. Invoice numbers are compared without spaces and symbols.** `BIT 2026 077` equals `BIT-2026-077` (case 19).

**A7. An invoice that uses the PO of another vendor goes to Manual Review**, because it can be a typing mistake (case 12).

**A8. A handwritten amount needs proof** from another calculation on the invoice. Without it, the invoice goes to Manual Review (case 22). Tesseract cannot tell that a text is handwritten, so every scan needs a complete item row. The sums can then confirm the amounts.

**A9. The tax rate must agree with `tax_rate_percent` of the PO**, within 0.5 points. If not, Manual Review.

**A10. A reviewer cannot approve a Reject/Block result.** They can correct a wrong field in the history and run the checks again.

**A11. Dates are read day first.** `01/12/2026` is 1 December 2026.

**A12. The same PDF file, byte for byte, is the same invoice**, even if the number is missing or unreadable. If an invoice could not be read, the same file may be uploaded again. The new run then replaces the old task.

**A13. A vendor that is not in the vendor list is identified by its printed name** for the duplicate check.

**A14. If a correction gives the number of an invoice that we already know, the task stays open**, because the new number can be a typing mistake.

**A15. On a scan, "PO" without a readable PO number means unclear, not missing.** So the search for a matching PO (D2) does not run, and the invoice goes to Manual Review.

**A16. On a scan, a document with the title "Bill", "Cash bill" or "Cash / credit bill" is an invoice.**

**A17. If an address or a GSTIN is found where the vendor name should be, the name counts as unreadable**, not as an unknown vendor.

**A18. "Certain" in D11 means:** OCR confidence of at least 90%, and less than 0.85 similarity to every name and alias in the vendor list. A damaged test scan showed "peccan" instead of "Deccan" with 89% confidence, so the 70% limit alone was not enough.

**A19. A batch has at most 50 files.** The setting is `MAX_BATCH_FILES` in `core/config.py`.

**A20. The batch summary counts files, the dashboard counts invoices.** So a duplicate upload is in the batch summary, but not in the decision counts of the dashboard.

**A21. Limits for straightening:** a tilt is corrected from 2 to 10 degrees, and a page is turned only if Tesseract's score for the direction is at least 10. A smaller tilt is left alone, because correcting 0.85 degrees made the clean sample scan (case 6) worse.

**A22. Visitor data is deleted after 24 hours without activity**, when the next visitor opens the app. The visitor id is random and is not in the address of the page. So a copied link never shows the data of another visitor, but a refresh cannot bring the old data back.

**A23. A scan is read in two steps.** The second step reads only what the first step skipped (version 3.7). A found line is added only if it has a word of two or more characters with at least 70% confidence. If the second step takes longer than 20 seconds, the app goes on without it. Missing values then lead to Manual Review.

**A24. "Dated", "Invoice dated", "Bill date" and "Issue date" also mean the invoice date.** "Due date", "PO date" and "Date of supply" do not.
