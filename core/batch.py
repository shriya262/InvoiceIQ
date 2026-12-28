"""Process several invoices, one after the other, with the normal pipeline.

The order matters. Each invoice is saved before the next one starts, so the next one
sees it in the duplicate check and in the PO balance. That is why nothing runs in parallel.
"""

import logging

from core import pipeline
from core.extract_text import InvalidPdf

logger = logging.getLogger("invoiceiq.batch")


def process_batch(files, tables, on_start=None, on_stage=None, on_result=None):
    """Process a list of (file_name, file_bytes). Returns one result for each file.

    A result is {"file_name", "run_id", "error"}. Either run_id or error is None.
    The three functions are for the screen: on_start(position, file_name),
    on_stage(name, status, detail) and on_result(result).
    """
    results = []
    for position, (file_name, file_bytes) in enumerate(files, start=1):
        if on_start:
            on_start(position, file_name)
        result = {"file_name": file_name, "run_id": None, "error": None}
        try:
            result["run_id"] = pipeline.process_invoice(file_bytes, file_name, tables, on_stage)
        except InvalidPdf as error:
            result["error"] = str(error)
        except Exception:  # one bad invoice must not stop the others
            logger.exception("Processing failed for one file of the batch")
            result["error"] = ("Something went wrong, and this file was not saved. "
                               "See storage/invoiceiq.log for details.")
        results.append(result)
        if on_result:
            on_result(result)
    return results


def summarise(results, runs):
    """Count the results of a batch. `runs` maps each run_id to its saved run."""
    done = [runs[result["run_id"]] for result in results if result["run_id"] in runs]
    decisions = [run["decision"] for run in done]
    return {
        "Approved": decisions.count("Approve"),
        "Manual Review": decisions.count("Manual Review"),
        "Reject/Block": decisions.count("Reject/Block"),
        "Not processed": sum(result["error"] is not None for result in results),
        "duplicates": sum(bool(run["duplicate_state"]) for run in done),
    }
