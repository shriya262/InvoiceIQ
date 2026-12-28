"""The numbers on the dashboard. Plain Python, so the tests can check them."""

from collections import Counter
from decimal import Decimal


INVOICE, DUPLICATE, REPLACED = "Invoice", "Duplicate attempt", "Replaced run"
STATUSES = {
    "Approved automatically": "Approved automatically",
    "Approved after correction": "Approved by a person",
    "Approved by reviewer": "Approved by a person",
    "Rejected by reviewer": "Rejected by a person",
    "Blocked by a rule": "Blocked by a rule",
}
WAITING = "Waiting for review"


def record_types(runs):
    """Every run is exactly one of three types. Returns {run_id: type}.

    Invoice:            the latest state of one invoice
    Duplicate attempt:  the invoice was uploaded again
    Replaced run:       an older run of an invoice that was corrected, read again or resubmitted
    """
    replaced = {run["parent_run_id"] for run in runs}
    return {run["run_id"]: DUPLICATE if run["duplicate_state"]
            else REPLACED if run["run_id"] in replaced else INVOICE for run in runs}


def current_runs(runs):
    """Each invoice once: without replaced runs and without duplicate uploads."""
    types = record_types(runs)
    return [run for run in runs if types[run["run_id"]] == INVOICE]


def invoices_with(runs, decision):
    """The invoices behind one count in dashboard_numbers(runs)["decisions"]."""
    return [run for run in current_runs(runs) if run["decision"] == decision]


def status_of(run):
    """Where the invoice is now. This can differ from the first decision of the rules."""
    if run["queue"] == "open":
        return WAITING
    outcome = run["final_outcome"] or "Closed"
    return STATUSES.get(outcome, outcome.replace("Duplicate upload, see run", "Duplicate of run"))


def dashboard_numbers(runs):
    types = Counter(record_types(runs).values())
    current = current_runs(runs)
    statuses = Counter(status_of(run) for run in current)
    waiting = [run for run in current if status_of(run) == WAITING]
    amounts = [Decimal(run["total_amount"]) for run in waiting
               if run["total_amount"] and run["currency"] == "INR"]
    automatic = statuses["Approved automatically"]
    return {
        # runs = invoices + duplicates + replaced
        "runs": len(runs),
        "invoices": types[INVOICE],
        "duplicates": types[DUPLICATE],
        "replaced": types[REPLACED],
        # Both of these add up to the number of invoices.
        "decisions": Counter(run["decision"] for run in current),
        "statuses": statuses,
        "automatic": automatic,
        "automatic_percent": round(100 * automatic / len(current)) if current else None,
        "waiting": len(waiting),
        "waiting_amount": sum(amounts, Decimal("0")),
        # Invoices whose amount is unknown or in another currency are not in waiting_amount.
        "waiting_without_amount": len(waiting) - len(amounts),
    }


def exception_reasons(runs):
    """How many invoices each check stopped. Returns [(check name, invoices)]."""
    reasons = Counter()
    for run in current_runs(runs):
        reasons.update({check["name"] for check in run["checks"]
                        if check["status"] in ("review", "block")})
    return reasons.most_common()


def po_balances(accepted, purchase_orders):
    """One row for each PO with at least one accepted invoice."""
    invoices = {}
    for record in accepted:
        if record["po_number"]:
            invoices.setdefault(record["po_number"], []).append(
                Decimal(record["amount_before_tax"]))
    orders = purchase_orders.set_index("po_number")
    rows = []
    for po_number, amounts in sorted(invoices.items()):
        po_amount = Decimal(orders.loc[po_number, "po_amount_before_tax"])
        rows.append({"po_number": po_number, "invoices": len(amounts), "po_amount": po_amount,
                     "invoiced": sum(amounts), "left": po_amount - sum(amounts),
                     "used_percent": float(sum(amounts) / po_amount * 100)})
    return rows
