"""All settings in one place."""

import logging
from decimal import Decimal
from pathlib import Path

PROJECT_FOLDER = Path(__file__).resolve().parent.parent

DATA_FOLDER = PROJECT_FOLDER / "data"
STORAGE_FOLDER = PROJECT_FOLDER / "storage"  # created when the app runs

# --- Business rules ---
# Used when a PO has no tolerance_percent value of its own.
DEFAULT_TOLERANCE_PERCENT = Decimal("2")
# Sums on the invoice may differ by this much because of rounding.
ROUNDING_LIMIT = Decimal("1.00")
# How similar two item descriptions must be: 0 = different, 1 = identical.
DESCRIPTION_MATCH = 0.85

# --- Upload limits ---
MAX_FILE_MB = 10
MAX_PAGES = 10
MAX_BATCH_FILES = 50

# --- Visitors ---
# The data of a visitor is deleted when the visitor was not active for this long.
KEEP_VISITOR_HOURS = 24

# --- OCR for scans ---
OCR_DPI = 300
OCR_TIMEOUT_SECONDS = 60  # per page
# Tesseract gives each word a confidence from 0 to 100. If a word of an important field is
# below this limit, the invoice goes to Manual Review.
OCR_MIN_CONFIDENCE = 70
# A scan is straightened only if it is tilted by at least this many degrees. Below that,
# Tesseract reads the original page better.
MIN_TILT_DEGREES = 2
MAX_TILT_DEGREES = 10  # a stronger tilt is not searched
# Tesseract's own score for "this page lies on its side". Below this, the page is not turned.
MIN_TURN_CONFIDENCE = 10
# A scan is blocked for an unknown vendor only if the vendor name was read at least this
# clearly, and the name is less similar than this to every known vendor (0 to 1).
VENDOR_BLOCK_CONFIDENCE = 90
VENDOR_NAME_SIMILAR = 0.85


def setup_logging():
    """Write log messages to the terminal and to storage/invoiceiq.log."""
    logger = logging.getLogger("invoiceiq")
    if logger.handlers:
        return
    STORAGE_FOLDER.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    for handler in (
        logging.StreamHandler(),
        logging.FileHandler(STORAGE_FOLDER / "invoiceiq.log", encoding="utf-8"),
    ):
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
