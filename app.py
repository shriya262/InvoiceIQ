"""InvoiceIQ screens. Start with: streamlit run app.py"""

import logging

import pandas as pd
import streamlit as st

import look
from core import batch, config, database, duplicates, metrics, ocr, pipeline, visitors
from core.extract_text import InvalidPdf, preview_images
from core.load_data import DataError, load_all_tables
from core.normalise import format_amount, parse_amount

config.setup_logging()
logger = logging.getLogger("invoiceiq.app")
ASSETS = config.PROJECT_FOLDER / "assets"
st.set_page_config(page_title="InvoiceIQ", page_icon=ASSETS / "icon.svg", layout="wide",
                   initial_sidebar_state=230)  # the sidebar width in pixels
look.apply_style()

STATUS_ICONS = {
    "pass": ":green[:material/check_circle:]",
    "info": ":blue[:material/info:]",
    "skipped": ":gray[:material/remove_circle_outline:]",
    "review": ":orange[:material/warning:]",
    "block": ":red[:material/block:]",
    "failed": ":red[:material/error:]",
}
DOCUMENT_TYPES = ["invoice", "credit_note", "delivery_note", "other"]
FIELD_NAMES = {
    "vendor_name": "Vendor", "vendor_gstin": "Vendor GSTIN",
    "invoice_number": "Invoice number", "invoice_date": "Invoice date",
    "po_number": "PO number", "currency": "Currency", "subtotal": "Subtotal",
    "total": "Total", "taxes": "Tax", "line_items": "Line items",
}
# The smallest widths in pixels. The most important columns come first in every table.
TABLE_WIDTHS = {"Run": 50, "No.": 45, "Decision": 110, "Status": 130, "Vendor": 150,
                "Invoice": 110, "Total": 105, "PO": 85, "Main reason": 300, "File": 172,
                "Time": 150, "Record": 125}
HISTORY_COLUMNS = ["Run", "Decision", "Status", "Record", "Vendor", "Invoice", "Total", "PO",
                   "File", "Time"]
ACCEPTED_COLUMNS = {
    "history_id": "Record", "vendor_id": "Vendor ID", "invoice_number": "Invoice",
    "invoice_date": "Invoice date", "po_number": "PO", "quantity": "Quantity",
    "amount_before_tax": "Before tax", "tax_amount": "Tax", "total_amount": "Total",
    "currency": "Currency", "outcome": "Outcome", "processed_at": "Accepted at", "run_id": "Run",
}
CLICK = ":material/touch_app: **Click a row to open the invoice.**"
TAX_TREATMENTS = {
    "separate": "Tax has its own amount",
    "included": "Total includes tax",
    "none": "No tax applies",
    "unknown": "Not clear",
}


# --- Shared parts ---

def safe(text):
    """Show text from documents as plain text, not as Markdown."""
    text = str(text)
    for character in "\\`*_[]$<>~:#|":
        text = text.replace(character, "\\" + character)
    return text


def show_decision(run):
    """The top card of a result: decision, reasons, next step and the main values."""
    fields = run["fields"] or {}
    with look.card("decision"):
        with st.container(horizontal=True, vertical_alignment="center"):
            look.decision_badge(run["decision"])
            st.markdown(safe(metrics.status_of(run)), width="content")
            st.caption(f"Run {run['run_id']} · {safe(run['file_name'])}", width="content")
        st.markdown("\n".join(f"- {safe(reason)}" for reason in run["reasons"]))
        st.markdown(f"**Next step:** {safe(run['next_action'])}")
        values = {
            "Vendor": fields.get("vendor_name") or "unknown",
            "Invoice": run["invoice_number"] or "unknown",
            "Total": format_amount(run["total_amount"], run["currency"]),
            "PO": run["po_number"] or "none",
        }
        for column, (label, value) in zip(st.columns([3, 2, 2, 2]), values.items()):
            column.caption(label)
            column.markdown(f"**{safe(value)}**")
    if run["reviewer_note"]:
        st.info(f"Reviewer note ({run['reviewed_at']}): {safe(run['reviewer_note'])}")


def show_run(run):
    """The complete result of one run."""
    show_decision(run)
    show_ocr_note(run)
    show_duplicate_actions(run)
    left, right = st.columns([3, 2])
    with left, look.card("details"):
        checks_tab, fields_tab, record_tab, log_tab = st.tabs(
            ["Checks", "Extracted fields", "Full record", "Run log"])
        with checks_tab:
            for check in run["checks"]:
                st.markdown(f"{STATUS_ICONS[check['status']]} **{check['name']}**  \n"
                            f"{safe(check['message'])}")
            if run["candidates"]:
                st.markdown("**POs that could match**")
                st.dataframe(pd.DataFrame([
                    {"PO": c["po_number"], "Items": c["description"],
                     "Before tax": format_amount(c["amount_before_tax"]),
                     "Ship to": c["ship_to"],
                     "Differences": ", ".join(c["conflicts"]) or "none"}
                    for c in run["candidates"]
                ]), hide_index=True)
        with fields_tab:
            show_fields(run)
        with record_tab:
            show_record(run)
        with log_tab:
            st.caption(f"Started {run['created_at']} · Read with: {run['method']}")
            st.dataframe(pd.DataFrame(run["stage_log"]).rename(columns={
                "stage": "Stage", "status": "Status", "detail": "Result", "milliseconds": "ms",
            }), hide_index=True)
    with right, look.card("document"):
        show_document(run)


def show_ocr_note(run):
    """Tell the user that OCR read this document, and which values it did not use."""
    fields = run["fields"] or {}
    if "confidence" not in fields:
        return
    confidence = {FIELD_NAMES[name]: value for name, value in fields["confidence"].items()}
    low = [f"{name} {value}%" for name, value in confidence.items()
           if value < config.OCR_MIN_CONFIDENCE]
    lines = ["**This is a scan, read by OCR.** OCR can be wrong even with a high confidence. "
             "Compare the fields with the document."]
    if low:
        lines.append(f"Below the {config.OCR_MIN_CONFIDENCE}% limit: {safe(', '.join(low))}.")
    lines += [safe(warning) for warning in fields["warnings"]]
    st.warning("\n\n".join(lines), icon=":material/document_scanner:")


def show_record(run):
    """Everything that the database knows about this run, one value per line."""
    def money(name):
        return format_amount(run[name], run["currency"])

    values = {
        "Run": run["run_id"], "File": run["file_name"], "Decision": run["decision"],
        "Status": metrics.status_of(run), "Vendor ID": run["vendor_id"],
        "Vendor on the invoice": (run["fields"] or {}).get("vendor_name"),
        "Invoice number": run["invoice_number"], "Invoice date": run["invoice_date"],
        "Matched PO": run["po_number"], "Total quantity": run["quantity"],
        "Amount before tax": money("amount_before_tax"), "Tax": money("tax_amount"),
        "Total": money("total_amount"), "Currency": run["currency"],
        "Processed at": run["created_at"], "Read with": run["method"],
        "Duplicate of run": run["duplicate_of"], "Replaces run": run["parent_run_id"],
        "Reason for resubmission": run["resubmission_note"],
        "Reviewed at": run["reviewed_at"], "Reviewer note": run["reviewer_note"],
    }
    st.table(pd.DataFrame([(name, "–" if value in (None, "") else str(value))
                           for name, value in values.items()],
                          columns=["Value", "Content"]).set_index("Value"))


def show_duplicate_actions(run):
    """For a duplicate upload: a link to the first run, and resubmission after a rejection."""
    if run["resubmission_note"]:
        st.info(f"Resubmitted after the rejection in run {run['parent_run_id']}. "
                f"Reason: {safe(run['resubmission_note'])}")
    if not run["duplicate_state"]:
        return
    original = run["duplicate_of"]
    if original:
        with database.connect() as db:
            is_open = database.get_run(db, original)["queue"] == "open"
        st.page_link(queue if is_open else history, label=f"Open run {original}",
                     icon=":material/open_in_new:", query_params={"run": str(original)})
    if run["duplicate_state"] == duplicates.REJECTED and run["fields"]:
        with st.form(f"resubmit_{run['run_id']}"):
            st.markdown("**Resubmit this invoice**")
            reason = st.text_input("Why should this invoice be checked again?")
            submitted = st.form_submit_button("Resubmit")
        if submitted:
            new_id = run_with_live_view(lambda on_stage: pipeline.resubmit(
                run["run_id"], reason, tables, on_stage))
            if new_id:
                st.success(f"The invoice was checked again in run {new_id}.")
                st.page_link(history, label=f"Open run {new_id}",
                             icon=":material/open_in_new:", query_params={"run": str(new_id)})


def linked_run(runs):
    """The run from a link such as /queue?run=8."""
    wanted = st.query_params.get("run")
    return next((run for run in runs if str(run["run_id"]) == wanted), None)


def show_fields(run):
    fields = run["fields"]
    if fields is None:
        st.write("No fields were read from this document.")
        return
    uncertain = {entry["field"] for entry in fields["uncertain_fields"]}
    confidence = fields.get("confidence", {})  # only scans have this
    rows = []
    for name, label in FIELD_NAMES.items():
        if name in ("taxes", "line_items"):
            continue
        value = fields[name] or ("unclear" if name in uncertain or name in confidence else "not found")
        rows.append({"Field": label, "Value on the invoice": value,
                     "Note": "uncertain" if name in uncertain else ""})
    for tax in fields["taxes"]:
        rows.append({"Field": tax["label"], "Value on the invoice": tax["amount"] or "not found",
                     "Note": ""})
    rows.append({"Field": "Tax", "Value on the invoice": TAX_TREATMENTS[fields["tax_treatment"]],
                 "Note": ""})
    rows.append({"Field": "Matched PO", "Value on the invoice": run["po_number"] or "none",
                 "Note": "from the PO list, not from the invoice"})
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    if confidence:
        show_confidence(confidence)
    if fields["line_items"]:
        st.dataframe(pd.DataFrame(fields["line_items"]).rename(columns={
            "description": "Item", "quantity": "Quantity", "unit_price": "Unit price",
            "line_amount": "Amount"}), hide_index=True)


def show_confidence(confidence):
    limit = config.OCR_MIN_CONFIDENCE
    st.markdown("**OCR confidence**")
    st.caption(f"The score of the least certain word in each field. Limit: {limit}%. "
               "It is the opinion of Tesseract, not a proof that the value is correct.")
    st.dataframe(pd.DataFrame([
        {"Field": label, "Confidence": confidence.get(name),
         "Result": "not read" if name not in confidence
         else "clear" if confidence[name] >= limit else "too low, not used"}
        for name, label in FIELD_NAMES.items()
    ]), hide_index=True, column_config={
        "Confidence": st.column_config.NumberColumn(format="%d%%")})


def show_document(run):
    file_bytes = pipeline.read_stored_file(run["file_path"])
    if file_bytes is None:
        st.caption("The PDF file is not available any more.")
        return
    for image in preview_images(file_bytes):
        st.image(image, width="stretch")


def run_with_live_view(work):
    """Show each stage when it really starts and ends. `work` gets the callback."""
    with st.status("Starting", expanded=True) as box:
        def on_stage(name, status, detail):
            if status == "running":
                box.update(label=f"{name}...")
            else:
                box.markdown(f"{STATUS_ICONS[status]} **{name}**: {safe(detail)}")
        try:
            run_id = work(on_stage)
        except (InvalidPdf, database.ReviewError) as error:
            box.update(label="Stopped", state="error")
            st.error(str(error))
            return None
        except Exception:
            logger.exception("Processing failed")
            box.update(label="Stopped", state="error")
            st.error("Something went wrong, and nothing was saved. "
                     "See storage/invoiceiq.log for details.")
            return None
        box.update(label="Finished", state="complete", expanded=True)
    return run_id


def run_values(run):
    """The values of one run for all tables."""
    fields = run["fields"] or {}
    printed_po = fields.get("po_number")
    return {
        "Run": run["run_id"],
        "Decision": run["decision"],
        "Status": metrics.status_of(run),
        "Vendor": fields.get("vendor_name") or "unknown",
        "Invoice": run["invoice_number"] or "unknown",
        "Total": format_amount(run["total_amount"], run["currency"]),
        "PO": run["po_number"] or (f"{printed_po} (not matched)" if printed_po else "none"),
        "Main reason": main_reason(run["reasons"]),
        "File": run["file_name"],
        "Time": run["created_at"],
        "Record": run.get("record"),  # see add_record_types
    }


def main_reason(reasons):
    """The first reason. The opened result shows all of them."""
    more = f" (+{len(reasons) - 1} more)" if len(reasons) > 1 else ""
    return reasons[0] + more if reasons else ""


def runs_table(runs, columns):
    return pd.DataFrame([run_values(run) for run in runs], columns=columns)


def pick_run(runs, key, columns):
    """A table where the user clicks a row. Returns the run of this row, or None."""
    row = look.show_table(runs_table(runs, columns), key, TABLE_WIDTHS)
    return None if row is None else runs[row]


@st.cache_data(ttl=30, show_spinner=False)
def ocr_problem(program):
    """Check at most every 30 seconds, so that a new installation is noticed without a restart."""
    return ocr.find_problem(program)


def warn_without_ocr():
    problem = ocr_problem(ocr.find_program())
    if problem:
        st.warning(f"{problem} Digital PDFs work, but scans go to Manual Review. "
                   "README.md explains the installation.")
        if st.button("Check again", icon=":material/refresh:"):
            ocr_problem.clear()
            st.rerun()


# --- Page: upload ---

def upload_page():
    st.title("Process an invoice")
    st.caption("Upload one PDF. InvoiceIQ reads it, checks it and recommends a decision.")
    warn_without_ocr()
    with look.card("upload"):
        file = st.file_uploader("Invoice PDF, one file", type="pdf")
        clicked = st.button("Process invoice", type="primary", disabled=file is None)
    if clicked:
        st.session_state.pop("last_run", None)
        run_id = run_with_live_view(lambda on_stage: pipeline.process_invoice(
            file.getvalue(), file.name, tables, on_stage))
        if run_id:
            st.session_state["last_run"] = run_id
    if "last_run" in st.session_state:
        with database.connect() as db:
            run = database.get_run(db, st.session_state["last_run"])
        if run:
            show_run(run)
            link_to_next_step(run)


def link_to_next_step(run):
    """A waiting invoice is handled in the queue. A blocked one can be corrected in History."""
    link = {"query_params": {"run": str(run["run_id"])}}
    if run["queue"] == "open":
        st.page_link(queue, label="Open this task in the review queue",
                     icon=":material/rule:", **link)
    elif run["final_outcome"] == duplicates.BLOCKED_BY_RULE:
        st.page_link(history, label="Is a field wrong? Correct it in History",
                     icon=":material/edit:", **link)


# --- Page: batch ---

def batch_page():
    st.title("Process a batch")
    warn_without_ocr()
    st.caption("The invoices are processed one after the other, in the order of the list. "
               "Each one can change the duplicate check and the PO balance for the next one.")
    with look.card("upload"):
        files = st.file_uploader("Invoice PDFs, several files", type="pdf",
                                 accept_multiple_files=True)
        too_many = len(files) > config.MAX_BATCH_FILES
        if too_many:
            st.error(f"A batch can have up to {config.MAX_BATCH_FILES} files.")
        clicked = st.button("Process batch", type="primary", disabled=not files or too_many)
    if clicked:
        # The results are saved in the session one by one. If the page is closed or changed
        # during the work, the finished invoices are still shown.
        st.session_state["batch"] = {"total": len(files), "results": []}
        look.close_row("batch")
        run_batch_with_live_view(files, st.session_state["batch"]["results"])
    if "batch" in st.session_state:
        show_batch(**st.session_state["batch"])


def run_batch_with_live_view(files, results):
    """Show the progress of the batch, and the stages of each invoice when they happen."""
    bar = st.progress(0.0, text="Starting")
    box = None

    def on_start(position, file_name):
        nonlocal box
        bar.progress((position - 1) / len(files),
                     text=f"Invoice {position} of {len(files)}: {safe(file_name)}")
        box = st.status(f"{position}. {safe(file_name)}", expanded=True)

    def on_stage(name, status, detail):
        if status != "running":
            box.markdown(f"{STATUS_ICONS[status]} **{name}**: {safe(detail)}")

    def on_result(result):
        results.append(result)
        title = f"{len(results)}. {safe(result['file_name'])}"
        if result["error"]:
            box.markdown(f"{STATUS_ICONS['failed']} {safe(result['error'])}")
            box.update(label=f"{title}: Not processed", state="error", expanded=False)
        else:
            with database.connect() as db:
                decision = database.get_run(db, result["run_id"])["decision"]
            box.update(label=f"{title}: {decision}", state="complete", expanded=False)
        bar.progress(len(results) / len(files), text=f"{len(results)} of {len(files)} finished")

    batch.process_batch([(file.name, file.getvalue()) for file in files], tables,
                        on_start, on_stage, on_result)


def show_batch(total, results):
    with database.connect() as db:
        runs = {result["run_id"]: database.get_run(db, result["run_id"])
                for result in results if result["run_id"]}
    counts = batch.summarise(results, runs)
    st.subheader("Batch results")
    if len(results) < total:
        st.warning(f"The batch was interrupted. {len(results)} of {total} invoices are finished. "
                   "Upload the missing files again.")
    icons = {label: icon for label, *_, icon in look.DECISIONS.values()}
    icons["Not processed"] = ":material/error:"
    for column, (name, icon) in zip(st.columns(len(icons)), icons.items()):
        look.number_card(column, name, counts[name], icon)
    if counts["duplicates"]:
        st.caption(f"{counts['duplicates']} of these files are duplicate uploads. They created no "
                   "new review task and did not change a PO balance.")
    if not results:
        return
    st.caption(f"{CLICK} The result opens below the table.")
    row = look.show_table(batch_table(results, runs), "batch", {**TABLE_WIDTHS, "File": 205})
    if row is None:
        return
    result = results[row]
    if result["error"]:
        st.error(f"{safe(result['file_name'])}: {safe(result['error'])}")
        return
    run = runs[result["run_id"]]
    show_run(run)
    link_to_next_step(run)


def batch_table(results, runs):
    rows = []
    for position, result in enumerate(results, start=1):
        run = runs.get(result["run_id"])
        values = run_values(run) if run else {
            "Decision": "Not processed", "Status": "Not saved", "Vendor": "", "Invoice": "",
            "Total": "", "PO": "", "Main reason": result["error"]}
        rows.append({**values, "No.": position, "File": result["file_name"]})
    return pd.DataFrame(rows, columns=["No.", "File", "Decision", "Vendor", "Invoice", "Total",
                                       "Main reason", "PO", "Status"])


def show_saved_message():
    """The result of a review. It is shown once, after the page was loaded again."""
    if message := st.session_state.pop("queue_message", None):
        st.success(message)


# --- Page: review queue ---

def queue_page():
    st.title("Review queue")
    st.caption("Manual Review invoices that wait for a person. Blocked invoices are in History.")
    show_saved_message()
    with database.connect() as db:
        runs = database.list_runs(db, only_open=True)
    if not runs:
        st.write("No invoices are waiting.")
        return
    st.caption(f"{CLICK} The result and your review open below the table.")
    run = pick_run(runs, "queue", ["Run", "Decision", "Vendor", "Invoice", "Total", "PO",
                                   "Main reason", "File", "Status", "Time"]) or linked_run(runs)
    if run is None:
        return
    show_run(run)
    with look.card("review"):
        st.subheader("Your review")
        correct_tab, decide_tab = st.tabs(
            ["Correct fields and check again", "Make the final decision"])
        with correct_tab:
            correction_form(run)
        with decide_tab:
            decision_form(run)


def correction_form(run):
    fields = run["fields"] or {}
    st.caption("Enter the values exactly as they are on the document. Leave a field empty if the "
               "value is not there. The PO number may come from the buyer.")
    with st.form(f"correct_{run['run_id']}"):
        kind = st.selectbox("Document type", DOCUMENT_TYPES,
                            index=DOCUMENT_TYPES.index(fields.get("document_type", "invoice")),
                            format_func=lambda value: value.replace("_", " "))
        first, second = st.columns(2)

        def text_input(column, label, name):
            return column.text_input(label, value=fields.get(name) or "").strip() or None

        vendor_name = text_input(first, "Vendor name", "vendor_name")
        vendor_gstin = text_input(second, "Vendor GSTIN", "vendor_gstin")
        invoice_number = text_input(first, "Invoice number", "invoice_number")
        invoice_date = text_input(second, "Invoice date (day first)", "invoice_date")
        po_number = text_input(first, "PO number", "po_number")
        currency = text_input(second, "Currency", "currency")

        items = st.data_editor(
            pd.DataFrame(fields.get("line_items") or [],
                         columns=["description", "quantity", "unit_price", "line_amount"], dtype=str),
            num_rows="dynamic", hide_index=True,
            column_config={"description": "Item", "quantity": "Quantity",
                           "unit_price": "Unit price", "line_amount": "Amount"})

        treatments = list(TAX_TREATMENTS)
        treatment = st.selectbox("Tax", treatments,
                                 index=treatments.index(fields.get("tax_treatment", "separate")),
                                 format_func=TAX_TREATMENTS.get)
        subtotal = text_input(first, "Subtotal (before tax)", "subtotal")
        total = text_input(second, "Total", "total")
        tax_amounts = total_of_taxes(fields.get("taxes") or [])
        tax_amount = first.text_input("Total tax amount", value=tax_amounts).strip() or None
        tax_rate = text_input(second, "Total tax rate in %", "tax_rate_percent")

        note = st.text_input("What did you change, and why?")
        confirmed = st.checkbox("I compared every field with the document.")
        submitted = st.form_submit_button("Save and check again", type="primary")

    if not submitted:
        return
    if not note.strip() or not confirmed:
        st.error("Write a note and confirm that you compared the fields.")
        return
    corrected = {
        "document_type": kind, "vendor_name": vendor_name, "vendor_gstin": vendor_gstin,
        "invoice_number": invoice_number, "invoice_date": invoice_date, "po_number": po_number,
        "currency": currency, "line_items": clean_items(items), "subtotal": subtotal,
        "taxes": [{"label": "Tax", "amount": tax_amount}] if tax_amount else [],
        "tax_rate_percent": tax_rate, "tax_treatment": treatment, "total": total,
        # A person has read the document, so nothing is uncertain any more.
        "amounts_handwritten": False, "uncertain_fields": [],
    }
    new_id = run_with_live_view(lambda on_stage: pipeline.rerun_with_corrections(
        run["run_id"], corrected, note.strip(), tables, on_stage))
    if new_id:
        with database.connect() as db:
            new = database.get_run(db, new_id)
        if new["duplicate_state"]:
            st.error(f"{new['reasons'][0]} Run {run['run_id']} was not changed. Check the invoice "
                     "number. If it is really the same invoice, no correction is needed.")
            return
        st.session_state["queue_message"] = (
            f"Run {new_id} is saved. New decision: {new['decision']}.")
        look.close_row("queue")
        st.rerun()


def total_of_taxes(taxes):
    """Add the printed tax lines for the form. Empty if any amount is not clear."""
    amounts = [parse_amount(tax["amount"]) for tax in taxes]
    return str(sum(amounts)) if amounts and None not in amounts else ""


def clean_items(table):
    items = []
    for row in table.to_dict("records"):
        item = {name: None if pd.isna(value) or not str(value).strip() else str(value).strip()
                for name, value in row.items()}
        if any(item.values()):
            items.append(item)
    return items


def decision_form(run):
    if run["po_number"] is None:
        st.caption("No PO is matched. If you approve now, no PO balance is reduced. To use a PO, "
                   "enter its number under \"Correct fields\" first.")
    note = st.text_input("Reason for your decision", key=f"note_{run['run_id']}")
    first, second, _ = st.columns([1, 1, 4])
    approve = first.button("Approve", type="primary", key=f"approve_{run['run_id']}")
    reject = second.button("Reject", key=f"reject_{run['run_id']}")
    if approve or reject:
        try:
            database.review_run(run["run_id"], approve, note)
        except database.ReviewError as error:
            st.error(str(error))
            return
        st.session_state["queue_message"] = (
            f"Run {run['run_id']} was {'approved' if approve else 'rejected'}.")
        look.close_row("queue")
        st.rerun()


# --- Page: dashboard ---

def dashboard_page():
    st.title("Dashboard")
    with database.connect() as db:
        runs = database.list_runs(db)
        accepted = database.get_history(db)
    numbers = metrics.dashboard_numbers(runs)
    balances = metrics.po_balances(accepted, tables["purchase_orders"])
    parts = [f"{numbers['invoices']} unique invoices",
             f"{numbers['duplicates']} duplicate attempts"]
    if numbers["replaced"]:
        parts.append(f"{numbers['replaced']} replaced runs (corrected, read again or resubmitted)")
    st.caption(f"{numbers['runs']} processing runs = {' + '.join(parts)}. "
               "The decisions, statuses and reasons below count unique invoices.")
    show_numbers(numbers)

    with look.card("decisions"):
        st.markdown("##### What InvoiceIQ decided")
        if runs:
            show_decisions(runs, numbers["decisions"])
        else:
            st.write("No runs yet. Upload an invoice to start.")

    left, right = st.columns(2)
    with left, look.card("statuses", height="stretch"):
        st.markdown("##### Where the invoices are now")
        if runs:
            show_statuses(numbers["statuses"])
        else:
            st.write("No runs yet.")
    with right, look.card("reasons", height="stretch"):
        st.markdown("##### Why invoices were not approved automatically")
        reasons = metrics.exception_reasons(runs)
        if reasons:
            st.caption("Invoices per check. One invoice can have several reasons.")
            look.reasons_chart(reasons[:8])
        else:
            st.write("No exceptions yet.")

    with look.card("lists"):
        waiting_tab, balance_tab, runs_tab = st.tabs(
            [f"Waiting for review ({numbers['waiting']})", "PO balances", "Latest runs"])
        with waiting_tab:
            waiting = [run for run in runs if run["queue"] == "open"]
            if waiting:
                st.caption(f"{CLICK} It opens in the review queue.")
                go_to(queue, pick_run(waiting, "waiting", ["Run", "Vendor", "Invoice", "Total",
                                                           "PO", "Main reason"]))
            else:
                st.write("No invoices are waiting.")
        with balance_tab:
            st.caption("POs with at least one accepted invoice. Amounts are before tax.")
            st.dataframe(balance_table(balances), hide_index=True, column_config={
                "Used": st.column_config.ProgressColumn(
                    format="%d%%", min_value=0, max_value=100)})
        with runs_tab:
            if runs:
                st.caption(f"{CLICK} It opens in the history.")
                go_to(history, pick_run(add_record_types(runs)[:10], "latest", HISTORY_COLUMNS))
            else:
                st.write("No runs yet.")


def show_decisions(runs, counts):
    """The three decisions as buttons. A click shows the invoices behind the number."""
    look.decision_chart(counts)
    selected = st.session_state.get("dashboard_decision")
    clicked = look.decision_buttons(counts, selected)
    if clicked:  # a second click on the same button closes the list
        select_decision(None if clicked == selected else clicked)
    if not selected:
        st.caption(":material/touch_app: Click a decision to see its invoices.")
        return

    title, clear = st.columns([3, 1], vertical_alignment="center")
    noun = "unique invoice" if counts[selected] == 1 else "unique invoices"
    title.markdown(f"###### {look.DECISIONS[selected][0]}: {counts[selected]} {noun}")
    if clear.button("Clear selection", icon=":material/close:", width="stretch"):
        select_decision(None)
    invoices = metrics.invoices_with(runs, selected)
    if not invoices:
        st.write("No invoices have this decision.")
        return
    st.caption(f"{CLICK} The result opens below the table. "
               "Duplicate attempts are not in this list. They are in History.")
    run = pick_run(invoices, "decision", ["Run", "Vendor", "Invoice", "Total", "PO", "Status",
                                          "Main reason"])
    if run:
        show_run(run)
        link_to_next_step(run)


def select_decision(decision):
    st.session_state["dashboard_decision"] = decision
    look.close_row("decision")  # the clicked row of the old list
    st.rerun()


def go_to(page, run):
    """Open a run on another page, after a click on its row."""
    if run:
        st.switch_page(page, query_params={"run": str(run["run_id"])})


def show_numbers(numbers):
    percent = numbers["automatic_percent"]
    amount = format_amount(numbers["waiting_amount"], "INR").split(".")[0]
    note = f"{amount} in total"
    if numbers["waiting_without_amount"]:  # unknown, or not in INR
        note = f"{amount} + {numbers['waiting_without_amount']} unclear"
    columns = st.columns(4)
    look.number_card(columns[0], "Unique invoices", numbers["invoices"],
                     ":material/receipt_long:", f"{numbers['runs']} processing runs")
    look.number_card(columns[1], "Auto-approved",
                     "–" if percent is None else f"{percent}%", ":material/check_circle:",
                     f"{numbers['automatic']} of {numbers['invoices']} invoices")
    look.number_card(columns[2], "Waiting for review", numbers["waiting"],
                     ":material/pending_actions:", safe(note))
    look.number_card(columns[3], "Duplicate attempts", numbers["duplicates"],
                     ":material/content_copy:", "No new review task")


def show_statuses(statuses):
    for status, count in statuses.most_common():
        name, number = st.columns([5, 1])
        name.markdown(safe(status))
        number.markdown(f"**{count}**")


def balance_table(balances):
    return pd.DataFrame([{
        "PO": row["po_number"], "Used": row["used_percent"], "Invoices": row["invoices"],
        "PO amount": format_amount(row["po_amount"]), "Invoiced": format_amount(row["invoiced"]),
        "Left": format_amount(row["left"]),
    } for row in balances])


# --- Page: history ---

def history_page():
    st.title("History")
    st.caption("Every processing run and every accepted invoice.")
    show_saved_message()
    with database.connect() as db:
        runs = database.list_runs(db)
        accepted = database.get_history(db)
        accepted = [{k: v for k, v in record.items() if k != "invoice_key"} for record in accepted]
    runs_tab, accepted_tab = st.tabs(["All runs", "Accepted invoices"])
    with runs_tab:
        if runs:
            show_history(runs)
        else:
            st.write("No runs yet.")
    with accepted_tab:
        st.caption("Used for the duplicate check and the PO balances. Records that start with H "
                   "come from invoice_history.csv.")
        st.dataframe(pd.DataFrame(accepted).rename(columns=ACCEPTED_COLUMNS), hide_index=True)

    st.divider()
    reset_demo_data(len(runs))


def reset_demo_data(run_count):
    """Delete the data of this visitor, but only after a second click."""
    if st.button("Reset my demo data", icon=":material/delete:"):
        st.session_state["confirm_reset"] = True
    if not st.session_state.get("confirm_reset"):
        return
    with look.card("reset"):
        st.warning(f"**Delete your demo data?** This deletes your {run_count} runs, all your "
                   "reviews and your uploaded PDFs. You cannot undo this. Other visitors are not "
                   "affected. The history starts again from invoice_history.csv.")
        with st.container(horizontal=True):
            confirmed = st.button("Yes, delete my data", type="primary")
            cancelled = st.button("Cancel")
    if confirmed:
        database.reset(tables["history"])
        st.session_state.clear()
        st.session_state["visitor_id"] = visitor_id
        st.rerun()
    if cancelled:
        st.session_state["confirm_reset"] = False
        st.rerun()


def add_record_types(runs):
    types = metrics.record_types(runs)
    return [{**run, "record": types[run["run_id"]]} for run in runs]


def show_history(runs):
    runs = add_record_types(runs)
    first, second = st.columns(2)
    decision = first.selectbox("Decision", ["All", *look.DECISIONS])
    kind = second.selectbox("Record", ["All", metrics.INVOICE, metrics.DUPLICATE,
                                       metrics.REPLACED])
    shown = [run for run in runs if decision in ("All", run["decision"])
             and kind in ("All", run["record"])]
    st.caption(f"{len(shown)} of {len(runs)} runs. {CLICK} The result opens below the table.")
    if not shown:
        return
    run = pick_run(shown, f"history_{decision.split('/')[0]}_{kind}",
                   HISTORY_COLUMNS) or linked_run(runs)
    if run is None:
        return
    show_run(run)
    with database.connect() as db:
        can_correct = run["queue"] == "closed" and database.can_correct(db, run)
    if can_correct:
        with look.card("correct"), st.expander("Is a field wrong? Correct it and check again"):
            correction_form(run)
    elif run["queue"] == "open":
        link_to_next_step(run)


# --- Start ---

try:
    tables = load_all_tables()
except DataError as error:
    st.error(f"The reference data cannot be loaded. {error}")
    st.stop()
# Every browser session is a separate visitor with separate data.
if "visitor_id" not in st.session_state:
    visitors.delete_old()
    st.session_state["visitor_id"] = visitors.new_id()
visitor_id = st.session_state["visitor_id"]
visitors.enter(visitor_id)
database.set_up(tables["history"])

queue = st.Page(queue_page, title="Review queue", icon=":material/rule:", url_path="queue")
history = st.Page(history_page, title="History", icon=":material/history:", url_path="history")
page = st.navigation([
    st.Page(upload_page, title="Process invoice", icon=":material/upload_file:", default=True),
    st.Page(batch_page, title="Process a batch", icon=":material/library_add:", url_path="batch"),
    queue,
    st.Page(dashboard_page, title="Dashboard", icon=":material/dashboard:", url_path="dashboard"),
    history,
])
st.logo(ASSETS / "logo.svg", size="large", icon_image=ASSETS / "icon.svg")
with st.sidebar:
    st.caption("InvoiceIQ gives recommendations. It does not pay invoices.")
    if ocr_problem(ocr.find_program()):
        st.caption(":orange[:material/warning:] **OCR is not available.** Scans go to Manual "
                   "Review. Digital PDFs work.")
    else:
        st.caption(":green[:material/check_circle:] **OCR is ready.** Tesseract reads scans on "
                   "this computer.")
    st.caption("No external AI service is used.")
    st.caption("Your demo data is separate from other visitors. It is lost when you refresh "
               "or close this page.")
page.run()
