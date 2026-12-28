"""Run one invoice through all stages, from the PDF to the saved result."""

import hashlib
import logging
import time
from pathlib import Path

from core import database, duplicates, rules, visitors
from core.extract_fields import ExtractionError, extract_fields
from core.extract_text import read_pdf
from core.normalise import currency_code, parse_date

logger = logging.getLogger("invoiceiq.pipeline")

DECISION_STATUS = {rules.APPROVE: "pass", rules.REVIEW: "review", rules.REJECT: "block"}


class StageLog:
    """Runs each stage, measures its time and reports it to the screen."""

    def __init__(self, on_stage=None):
        self.entries = []
        self.on_stage = on_stage or (lambda name, status, detail: None)

    def run(self, name, work, describe):
        self.on_stage(name, "running", "")
        start = time.perf_counter()
        try:
            result = work()
        except Exception as error:
            self.finish(name, "failed", str(error), start)
            raise
        status, detail = describe(result)
        self.finish(name, status, detail, start)
        return result

    def finish(self, name, status, detail, start):
        milliseconds = round((time.perf_counter() - start) * 1000)
        self.entries.append(
            {"stage": name, "status": status, "detail": detail, "milliseconds": milliseconds})
        logger.info("%s: %s (%s ms)", name, status, milliseconds)
        self.on_stage(name, status, detail)


def process_invoice(file_bytes, file_name, tables, on_stage=None):
    """Process an uploaded PDF. Returns the run_id.

    Raises InvalidPdf if the file is not a usable PDF. In that case nothing is saved.
    """
    log = StageLog(on_stage)
    pdf = log.run(
        "Open PDF", lambda: read_pdf(file_bytes),
        lambda pdf: ("pass", f"{pdf['pages']} page(s), "
                     + ("scan" if pdf["is_scan"] else "digital text")),
    )
    file_path = store_file(file_bytes)
    try:
        fields, method = log.run("Read invoice fields", lambda: extract_fields(pdf),
                                 lambda result: ("pass", result[1]))
    except ExtractionError as error:
        logger.warning("Extraction failed: %s", error)
        return save_unread_invoice(file_name, file_path, str(error), log)
    return check_and_save(fields, method, file_name, file_path, tables, log)


def rerun_with_corrections(run_id, fields, note, tables, on_stage=None):
    """Check an invoice again with fields that a person corrected. Returns the new run_id."""
    with database.connect() as db:
        old = database.get_run(db, run_id)
        possible = old is not None and database.can_correct(db, old)
    if not possible:
        raise database.ReviewError("This run cannot be corrected any more.")
    return check_and_save(fields, "Corrected by reviewer", old["file_name"], old["file_path"],
                          tables, StageLog(on_stage), corrected_run=old, note=note)


def resubmit(run_id, reason, tables, on_stage=None):
    """Process an invoice again after a rejection. A person must ask for this and say why.

    run_id is the upload that was stopped because the invoice was rejected before.
    """
    if not reason.strip():
        raise database.ReviewError("Write the reason for the resubmission.")
    with database.connect() as db:
        upload = database.get_run(db, run_id)
    if upload is None or upload["duplicate_state"] != duplicates.REJECTED or not upload["fields"]:
        raise database.ReviewError("This run cannot be resubmitted.")
    return check_and_save(upload["fields"], upload["method"], upload["file_name"],
                          upload["file_path"], tables, StageLog(on_stage),
                          resubmission_of=upload["duplicate_of"], note=reason.strip())


def check_and_save(fields, method, file_name, file_path, tables, log,
                   corrected_run=None, resubmission_of=None, note=""):
    corrected_id = corrected_run["run_id"] if corrected_run else None
    # The database stays locked from reading the history until the result is saved.
    # So two uploads of the same invoice at the same moment cannot both create a task.
    with database.connect() as db:
        earlier_runs = database.get_earlier_runs(db, except_run_id=corrected_id)
        case = rules.Case(fields=fields, tables=tables, history=database.get_history(db),
                          earlier_runs=earlier_runs, file_path=file_path,
                          resubmission_of=resubmission_of)
        for name, stage in rules.STAGES:
            before = len(case.checks)
            log.run(name, lambda: stage(case), lambda _: summarise(case.checks[before:]))
        result = log.run("Decide", lambda: rules.decide(case),
                         lambda result: (DECISION_STATUS[result["decision"]], result["decision"]))

        # The same file could not be read before. This run replaces that task.
        unread = [run["run_id"] for run in earlier_runs if run["file_path"] == file_path
                  and run["queue"] == "open" and not run["was_read"]]
        replaced_id = corrected_id or resubmission_of or (unread[0] if unread else None)
        run = {
            "parent_run_id": replaced_id,
            "created_at": database.now(),
            "file_name": file_name,
            "file_path": file_path,
            "method": method,
            "fields": fields,
            "checks": case.checks,
            "candidates": case.candidates,
            "stage_log": log.entries,
            "resubmission_note": note if resubmission_of else None,
            **result,
            **invoice_values(case),
        }
        if case.earlier:
            # After a correction, the old task stays open: the new number can be a typing mistake.
            run["parent_run_id"] = unread[0] if unread and not corrected_id else None
            run_id = save_duplicate(db, run, case.earlier)
        else:
            # Close the old task first. Only one open task per invoice is allowed.
            if corrected_id:
                database.close_run(db, corrected_id, "Corrected", note)
            run_id = save_result(db, run, "Approved after correction" if corrected_id
                                 else "Approved automatically")
            if corrected_id:
                database.close_run(db, corrected_id, f"Corrected, see run {run_id}", note)
        for old_id in unread:
            if old_id != corrected_id:
                database.close_run(db, old_id, f"Read again, see run {run_id}", None)
    logger.info("Run %s finished: %s%s", run_id, result["decision"],
                " (duplicate upload)" if case.earlier else "")
    return run_id


def save_result(db, run, approved_text=None):
    """Only Manual Review becomes a task. Approve and Reject/Block are finished."""
    approved = run["decision"] == rules.APPROVE
    run["queue"] = "open" if run["decision"] == rules.REVIEW else "closed"
    run["final_outcome"] = {rules.APPROVE: approved_text,
                            rules.REJECT: duplicates.BLOCKED_BY_RULE}.get(run["decision"])
    run_id = database.save_run(db, run)
    if approved:
        database.accept_invoice(db, {**run, "run_id": run_id}, rules.APPROVE)
    return run_id


def save_duplicate(db, run, earlier):
    """Keep a duplicate upload for the audit history. It never becomes a task."""
    run["queue"] = "closed"
    run["final_outcome"] = database.duplicate_outcome(earlier["run_id"])
    run["duplicate_state"] = earlier["state"]
    run["duplicate_of"] = earlier["run_id"]
    return database.save_run(db, run)


def save_unread_invoice(file_name, file_path, problem, log):
    """The invoice could not be read, so a person must handle it."""
    message = f"The invoice could not be read. {problem}"
    action = "Solve the problem and upload the file again, or enter the fields by hand."
    with database.connect() as db:
        # Without fields, only the file itself can show that this is a duplicate.
        earlier = duplicates.find_earlier(None, None, file_path, [], database.get_earlier_runs(db),
                                          was_read=False)
        check = {"code": "NOT_READ", "name": "Read invoice", "status": "review",
                 "message": message, "action": action}
        run = {
            "created_at": database.now(), "file_name": file_name, "file_path": file_path,
            "method": "Not read", "fields": None, "checks": [check], "candidates": [],
            "stage_log": log.entries, "decision": rules.REVIEW, "reasons": [message],
            "next_action": action,
        }
        if not earlier:
            return save_result(db, run)
        message, run["next_action"] = duplicates.describe(earlier)
        run["reasons"] = [message]
        if earlier["state"] != duplicates.WAITING:
            run["decision"] = rules.REJECT
        return save_duplicate(db, run, earlier)


def invoice_values(case):
    """The values that are saved in their own columns."""
    quantities = [item["quantity"] for item in case.items]
    date = parse_date(case.fields["invoice_date"])

    def text(value):
        return None if value is None else str(value)

    return {
        "vendor_id": case.vendor["vendor_id"] if case.vendor else None,
        "invoice_number": case.fields["invoice_number"],
        "po_number": case.po["po_number"] if case.po else None,
        "quantity": text(sum(quantities)) if quantities and None not in quantities else None,
        "amount_before_tax": text(case.amount_before_tax),
        "tax_amount": text(case.tax_amount),
        "total_amount": text(case.total),
        "currency": currency_code(case.fields["currency"]),
        "invoice_date": date.isoformat() if date else None,
        "vendor_key": case.vendor_key,
        "invoice_key": case.invoice_key,
    }


def summarise(checks):
    """Status and text for the live view: the worst check of the stage."""
    for status in ("block", "review", "skipped", "pass", "info"):
        for check in checks:
            if check["status"] == status:
                return status, check["message"]
    return "skipped", "Not needed"


def store_file(file_bytes):
    """Save the PDF under a safe name. The same file is stored only once."""
    name = hashlib.sha256(file_bytes).hexdigest()[:20] + ".pdf"
    path = visitors.folder() / "uploads" / name
    path.write_bytes(file_bytes)
    return str(Path("uploads") / name)


def read_stored_file(file_path):
    path = visitors.folder() / file_path.replace("\\", "/")
    return path.read_bytes() if path.exists() else None
