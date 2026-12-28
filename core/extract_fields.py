"""Turn an invoice into structured fields, on this machine only.

A digital PDF already has text, so basic_reader.py reads it. A scan is only a picture,
so Tesseract OCR reads the words first and scan_reader.py finds the fields.
The readers never see the vendor list, the POs or the history, and they decide nothing.
"""

import logging

from core import basic_reader, ocr, scan_reader

logger = logging.getLogger("invoiceiq.extract")


class ExtractionError(Exception):
    """The invoice could not be read. The message is shown to the user."""


def extract_fields(pdf):
    """Return (fields, method). `pdf` is the result of extract_text.read_pdf."""
    if not pdf["is_scan"]:
        return basic_reader.read_fields(pdf["text"]), "PDF text"
    try:
        rows = ocr.read_rows(pdf["images"])
    except ocr.OcrError as error:
        raise ExtractionError(str(error)) from error
    if not rows:
        raise ExtractionError("OCR found no text on this scan.")
    fields = scan_reader.read_fields(rows)
    unclear = len({entry["field"] for entry in fields["uncertain_fields"]})
    logger.info("OCR confidence: %s", fields["confidence"])
    return fields, f"Tesseract OCR on this computer, {unclear} unclear field(s)"
