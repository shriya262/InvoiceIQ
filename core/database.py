"""SQLite storage: accepted invoices and every processing run."""

import json
import logging
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from core import duplicates, visitors
from core.normalise import make_key

logger = logging.getLogger("invoiceiq.database")

SCHEMA_VERSION = "3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS invoice_history (
    history_id TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    invoice_key TEXT NOT NULL,
    invoice_date TEXT,
    po_number TEXT,
    quantity TEXT,
    amount_before_tax TEXT NOT NULL,
    tax_amount TEXT,
    total_amount TEXT,
    currency TEXT,
    outcome TEXT,
    processed_at TEXT,
    run_id INTEGER,
    UNIQUE (vendor_id, invoice_key)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_run_id INTEGER,
    created_at TEXT NOT NULL,
    file_name TEXT NOT NULL,
    file_path TEXT NOT NULL,
    method TEXT,
    fields TEXT,
    checks TEXT NOT NULL,
    candidates TEXT NOT NULL,
    stage_log TEXT NOT NULL,
    decision TEXT NOT NULL,
    reasons TEXT NOT NULL,
    next_action TEXT,
    vendor_id TEXT,
    invoice_number TEXT,
    po_number TEXT,
    quantity TEXT,
    amount_before_tax TEXT,
    tax_amount TEXT,
    total_amount TEXT,
    currency TEXT,
    invoice_date TEXT,
    queue TEXT NOT NULL,          -- 'open' = waiting for a person, 'closed' = finished
    final_outcome TEXT,
    reviewer_note TEXT,
    reviewed_at TEXT,
    vendor_key TEXT,
    invoice_key TEXT,
    duplicate_state TEXT,         -- only for duplicate uploads: approved, waiting or rejected
    duplicate_of INTEGER,         -- the run that this upload repeats
    resubmission_note TEXT
);
CREATE TABLE IF NOT EXISTS app_info (name TEXT PRIMARY KEY, value TEXT);
"""
# Columns that databases from version 1 do not have
NEW_RUN_COLUMNS = {"vendor_key": "TEXT", "invoice_key": "TEXT", "duplicate_state": "TEXT",
                   "duplicate_of": "INTEGER", "resubmission_note": "TEXT"}
# The database itself refuses a second open task for the same invoice.
ONE_TASK_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS one_open_task_per_invoice ON runs (vendor_key, invoice_key)
WHERE queue = 'open' AND vendor_key IS NOT NULL AND invoice_key IS NOT NULL
"""
JSON_COLUMNS = ("fields", "checks", "candidates", "stage_log", "reasons")
HISTORY_COLUMNS = ("history_id", "vendor_id", "invoice_number", "invoice_date", "po_number",
                   "quantity", "amount_before_tax", "tax_amount", "total_amount", "currency",
                   "outcome", "processed_at")


class ReviewError(Exception):
    """A reviewer action is not possible. The message is shown to the user."""


def database_path():
    return visitors.folder() / "invoiceiq.db"


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def connect():
    """Open the database and lock it for writing.

    The lock means that two invoices can never use the same PO balance at the
    same moment. If anything fails, no half-finished change is saved.
    """
    connection = sqlite3.connect(database_path(), timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def set_up(history_table):
    """Create the tables. The first time, copy invoice_history.csv into SQLite."""
    (visitors.folder() / "uploads").mkdir(exist_ok=True)
    connection = sqlite3.connect(database_path())
    connection.executescript(SCHEMA)
    connection.close()
    upgrade()
    with connect() as db:
        if db.execute("SELECT 1 FROM app_info WHERE name = 'history_loaded'").fetchone():
            return
        load_csv_history(db, history_table)
        db.execute("INSERT INTO app_info VALUES ('history_loaded', ?)", (now(),))


def upgrade():
    """Bring an older database up to date. A copy is saved first, and nothing is deleted."""
    with connect() as db:
        row = db.execute("SELECT value FROM app_info WHERE name = 'schema_version'").fetchone()
        if row and row["value"] == SCHEMA_VERSION:
            return
        is_version_1 = row is None
        if db.execute("SELECT 1 FROM runs").fetchone():
            next_version = "2" if is_version_1 else "3.4"
            backup = database_path().with_name(f"invoiceiq-before-version-{next_version}.db")
            if not backup.exists():
                shutil.copyfile(database_path(), backup)
        existing = {column["name"] for column in db.execute("PRAGMA table_info(runs)")}
        for name, kind in NEW_RUN_COLUMNS.items():
            if name not in existing:
                db.execute(f"ALTER TABLE runs ADD COLUMN {name} {kind}")
        if is_version_1:
            close_duplicate_tasks(db)
        db.execute(ONE_TASK_INDEX)
        close_blocked_tasks(db)
        db.execute("INSERT OR REPLACE INTO app_info VALUES ('schema_version', ?)",
                   (SCHEMA_VERSION,))


def close_duplicate_tasks(db):
    """Version 1 made a new task for every repeated upload. Keep one task per invoice.

    Nothing is deleted. The extra runs stay in the history as duplicate uploads.
    """
    runs = [run for run in reversed(list_runs(db))]
    for run in runs:
        fields = run["fields"] or {}
        run["vendor_key"] = duplicates.make_vendor_key(run["vendor_id"], fields.get("vendor_name"))
        run["invoice_key"] = make_key(run["invoice_number"]) or None
        db.execute("UPDATE runs SET vendor_key = ?, invoice_key = ? WHERE run_id = ?",
                   (run["vendor_key"], run["invoice_key"], run["run_id"]))

    accepted = {(record["vendor_id"], record["invoice_key"]): record for record in get_history(db)}
    accepted_runs = {record["run_id"] for record in accepted.values()}
    replaced = {run["parent_run_id"] for run in runs}
    # If a person already corrected one of the copies, keep that one. Otherwise keep the first.
    runs.sort(key=lambda run: (run["queue"] != "open", run["parent_run_id"] is None, run["run_id"]))
    kept = {}
    for run in runs:
        if run["run_id"] in replaced or run["run_id"] in accepted_runs:
            continue
        codes = {check["code"] for check in run["checks"]}
        is_open = run["queue"] == "open"
        if not is_open and not codes & {"DUPLICATE", "ALREADY_IN_QUEUE"}:
            continue  # a normal finished run
        key = (run["vendor_key"], run["invoice_key"]) if (
            run["vendor_key"] and run["invoice_key"]) else ("file", run["file_path"])
        if key in accepted:
            state, original = duplicates.APPROVED, accepted[key]["run_id"]
        elif key in kept:
            state, original = duplicates.WAITING, kept[key]
        else:
            if is_open:
                kept[key] = run["run_id"]
            continue
        # A closed run keeps the outcome that the reviewer gave it.
        db.execute(
            "UPDATE runs SET duplicate_state = ?, duplicate_of = ?, queue = 'closed', "
            "final_outcome = COALESCE(final_outcome, ?) WHERE run_id = ?",
            (state, original, duplicate_outcome(original), run["run_id"]))
        logger.info("Run %s was marked as a duplicate upload", run["run_id"])


def close_blocked_tasks(db):
    """Before version 3.4, blocked invoices also waited in the review queue."""
    db.execute("UPDATE runs SET queue = 'closed', final_outcome = ? "
               "WHERE queue = 'open' AND decision = 'Reject/Block'", (duplicates.BLOCKED_BY_RULE,))


def duplicate_outcome(run_id):
    return f"Duplicate upload, see run {run_id}" if run_id else "Duplicate upload"


def load_csv_history(db, history_table):
    for row in history_table.to_dict("records"):
        if row["outcome"] == "Approve":  # only accepted invoices use up a PO
            insert(db, "invoice_history",
                   {**{name: row[name] for name in HISTORY_COLUMNS},
                    "invoice_key": make_key(row["invoice_number"])})


def reset(history_table):
    """Delete all runs of this visitor and start again with invoice_history.csv."""
    with connect() as db:
        db.execute("DELETE FROM runs")
        db.execute("DELETE FROM invoice_history")
        load_csv_history(db, history_table)
    for file in (visitors.folder() / "uploads").glob("*.pdf"):
        file.unlink(missing_ok=True)


def insert(db, table, values):
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    return db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                      tuple(values.values())).lastrowid


# --- Reading ---

def get_history(db):
    return [dict(row) for row in db.execute("SELECT * FROM invoice_history ORDER BY processed_at")]


def get_earlier_runs(db, except_run_id=None):
    """Runs to compare a new upload with. Each invoice appears once, in its latest state."""
    rows = db.execute(
        "SELECT run_id, vendor_key, invoice_key, invoice_number, file_path, queue, final_outcome, "
        "reviewer_note, reviewed_at, created_at, "
        "(fields IS NOT NULL AND fields != 'null') AS was_read FROM runs "
        "WHERE duplicate_state IS NULL AND run_id IS NOT ? AND run_id NOT IN "
        "(SELECT parent_run_id FROM runs WHERE parent_run_id IS NOT NULL)",
        (except_run_id,),
    )
    return [dict(row) for row in rows]


def unpack(row):
    run = dict(row)
    for column in JSON_COLUMNS:
        run[column] = json.loads(run[column]) if run[column] else None
    return run


def get_run(db, run_id):
    row = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return unpack(row) if row else None


def can_correct(db, run):
    """A person can correct a waiting invoice, and a blocked one that was not replaced yet."""
    if run["queue"] == "open":
        return True
    return (run["final_outcome"] == duplicates.BLOCKED_BY_RULE and run["fields"] is not None
            and not db.execute("SELECT 1 FROM runs WHERE parent_run_id = ?",
                               (run["run_id"],)).fetchone())


def list_runs(db, only_open=False):
    where = "WHERE queue = 'open'" if only_open else ""
    return [unpack(row) for row in db.execute(f"SELECT * FROM runs {where} ORDER BY run_id DESC")]


# --- Writing ---

def save_run(db, values):
    packed = {name: json.dumps(value, ensure_ascii=False, default=str)
              if name in JSON_COLUMNS else value for name, value in values.items()}
    return insert(db, "runs", packed)


def accept_invoice(db, run, outcome):
    """Add an accepted invoice to the history. It now counts for duplicates and PO balance."""
    if not (run["vendor_id"] and make_key(run["invoice_number"]) and run["amount_before_tax"]):
        raise ReviewError(
            "The vendor, invoice number or amount before tax is not known. "
            "Correct the fields and run the checks again first."
        )
    try:
        insert(db, "invoice_history", {
            "history_id": f"R{run['run_id']:04d}",
            "vendor_id": run["vendor_id"],
            "invoice_number": run["invoice_number"],
            "invoice_key": make_key(run["invoice_number"]),
            "invoice_date": run["invoice_date"],
            "po_number": run["po_number"],
            "quantity": run["quantity"],
            "amount_before_tax": run["amount_before_tax"],
            "tax_amount": run["tax_amount"],
            "total_amount": run["total_amount"],
            "currency": run["currency"],
            "outcome": outcome,
            "processed_at": now(),
            "run_id": run["run_id"],
        })
    except sqlite3.IntegrityError as error:
        raise ReviewError("This invoice was already accepted in another run.") from error


def close_run(db, run_id, outcome, note):
    db.execute(
        "UPDATE runs SET queue = 'closed', final_outcome = ?, reviewer_note = ?, reviewed_at = ? "
        "WHERE run_id = ?", (outcome, note, now(), run_id))


def review_run(run_id, approve, note):
    """Save the decision of the human reviewer."""
    if not note.strip():
        raise ReviewError("Write a short note that explains your decision.")
    with connect() as db:
        run = get_run(db, run_id)
        if run is None or run["queue"] != "open":
            raise ReviewError("This run is not in the queue any more.")
        if approve:
            if run["decision"] != "Manual Review":
                raise ReviewError("A blocked invoice cannot be approved here. Fix the cause, "
                                  "then run the checks again.")
            accept_invoice(db, run, "Approved by reviewer")
        close_run(db, run_id, "Approved by reviewer" if approve
                  else duplicates.REJECTED_BY_REVIEWER,
                  note.strip())
