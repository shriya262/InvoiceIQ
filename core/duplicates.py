"""Find out if we already know an invoice.

An invoice is identified by vendor + invoice number. Spaces, hyphens and other
symbols in the number do not matter. The same PDF file, byte for byte, is also
the same invoice, even if its number could not be read.
"""

from core.normalise import make_key, name_key

# What happened to the earlier invoice
APPROVED = "approved"
WAITING = "waiting"
REJECTED = "rejected"

REJECTED_BY_REVIEWER = "Rejected by reviewer"
BLOCKED_BY_RULE = "Blocked by a rule"  # Reject/Block is final, so it needs no review task


def make_vendor_key(vendor_id, vendor_name):
    """The vendor ID. For a vendor that is not in the list, the printed name."""
    if vendor_id:
        return vendor_id
    return f"NAME:{name_key(vendor_name)}" if name_key(vendor_name) else None


def state_of(run):
    if run["queue"] == "open":
        return WAITING
    outcome = run["final_outcome"] or ""
    if outcome.startswith("Approved"):
        return APPROVED
    return REJECTED if outcome in (REJECTED_BY_REVIEWER, BLOCKED_BY_RULE) else None


def find_earlier(vendor_key, invoice_key, file_path, history, runs, was_read=True):
    """Return what we know about an earlier copy of this invoice, or None.

    history: accepted invoices, from invoice_history.csv and from this app
    runs:    earlier runs, without duplicate uploads and without replaced runs
    """
    def same(run):
        if file_path and run["file_path"] == file_path:
            # An invoice that could not be read before may be uploaded again.
            return not (was_read and run["queue"] == "open" and not run["was_read"])
        return bool(vendor_key and invoice_key
                    and (run["vendor_key"], run["invoice_key"]) == (vendor_key, invoice_key))

    if vendor_key and invoice_key:
        for record in history:
            if (record["vendor_id"], make_key(record["invoice_number"])) == (vendor_key, invoice_key):
                return {"state": APPROVED, "run_id": record["run_id"],
                        "record_id": record["history_id"], "when": record["processed_at"],
                        "invoice_number": record["invoice_number"], "note": None}

    matches = [run for run in runs if same(run)]
    for state in (APPROVED, WAITING, REJECTED):
        found = [run for run in matches if state_of(run) == state]
        if found:
            run = max(found, key=lambda item: item["run_id"])
            return {"state": state, "run_id": run["run_id"], "record_id": None,
                    "when": run["reviewed_at"] or run["created_at"],
                    "invoice_number": run["invoice_number"], "note": run["reviewer_note"],
                    "blocked": run["final_outcome"] == BLOCKED_BY_RULE}
    return None


def describe(earlier):
    """Return the message and the next step for the user."""
    run = f"run {earlier['run_id']}"
    if earlier["state"] == APPROVED:
        where = run if earlier["run_id"] else (
            f"history record {earlier['record_id']} on {earlier['when']}")
        return (f"Duplicate invoice detected. This invoice was already approved in {where}.",
                "Do not pay again. No review task was created.")
    if earlier["state"] == WAITING:
        return (f"This invoice is already awaiting review in {run}.",
                f"Open {run} and finish the review there. No new task was created.")
    note = f' Reason: "{earlier["note"]}"' if earlier["note"] else ""
    if earlier.get("blocked"):
        return (f"This invoice was already blocked by a rule in {run} on {earlier['when']}.",
                "If the cause is solved, resubmit the invoice and give a reason. "
                "No review task was created.")
    return (f"This invoice was already rejected in {run} on {earlier['when']}.{note}",
            "If the problem is solved, resubmit the invoice and give a reason. "
            "No review task was created.")
