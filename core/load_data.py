"""Read the four reference CSV files."""

import pandas as pd

from core import config

FILES = {
    "vendors": (
        "vendor_master.csv",
        ["vendor_id", "vendor_name", "aliases", "status", "gstin"],
    ),
    "purchase_orders": (
        "purchase_orders.csv",
        ["po_number", "vendor_id", "currency", "po_amount_before_tax",
         "tax_rate_percent", "status", "tolerance_percent"],
    ),
    "po_lines": (
        "po_line_items.csv",
        ["po_number", "line_number", "description", "quantity", "unit_price"],
    ),
    "history": (
        "invoice_history.csv",
        ["history_id", "vendor_id", "invoice_number", "invoice_date", "po_number",
         "quantity", "amount_before_tax", "tax_amount", "total_amount", "currency",
         "outcome", "processed_at"],
    ),
}


class DataError(Exception):
    """A reference CSV is missing or has a problem."""


def load_table(file_name, required_columns):
    """Read one CSV. Every value stays text, so IDs and amounts do not change."""
    path = config.DATA_FOLDER / file_name
    if not path.exists():
        raise DataError(f"The file data/{file_name} is missing.")
    table = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    missing = [column for column in required_columns if column not in table.columns]
    if missing:
        raise DataError(f"data/{file_name} has no column: {', '.join(missing)}.")
    return table


def load_all_tables():
    """Return the four tables in a dictionary and check that the keys are valid."""
    tables = {name: load_table(*details) for name, details in FILES.items()}

    vendors, orders, lines = tables["vendors"], tables["purchase_orders"], tables["po_lines"]
    if vendors["vendor_id"].duplicated().any():
        raise DataError("vendor_master.csv has the same vendor_id twice.")
    if orders["po_number"].duplicated().any():
        raise DataError("purchase_orders.csv has the same po_number twice.")
    if not orders["vendor_id"].isin(vendors["vendor_id"]).all():
        raise DataError("purchase_orders.csv has a vendor_id that is not in vendor_master.csv.")
    if not lines["po_number"].isin(orders["po_number"]).all():
        raise DataError("po_line_items.csv has a po_number that is not in purchase_orders.csv.")
    return tables
