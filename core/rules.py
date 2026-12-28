"""The decision engine. Plain Python rules, no LLM.

Each stage function below looks at one topic and adds one or more checks.
A check has a status:
    pass     the check is fine
    info     a note, it does not change the decision
    skipped  the check could not run
    review   a person must look at it
    block    a hard rule is broken
The decision uses only these statuses (see `decide`).
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from core import config, duplicates, matching
from core.normalise import (
    currency_code, format_amount, make_key, parse_amount, parse_date, parse_percent,
)

APPROVE = "Approve"
REVIEW = "Manual Review"
REJECT = "Reject/Block"

REQUIRED_FIELDS = {
    "vendor_name": "vendor name",
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "currency": "currency",
    "total": "total",
}


@dataclass
class Case:
    """Everything we know about one invoice while the rules run."""

    fields: dict            # values read from the invoice, as text
    tables: dict            # vendors, purchase_orders, po_lines
    history: list           # accepted invoices
    earlier_runs: list = field(default_factory=list)  # see duplicates.find_earlier
    file_path: str | None = None
    resubmission_of: int | None = None  # the rejected run, if a person resubmits an invoice
    # Filled in by the stages:
    checks: list = field(default_factory=list)
    is_invoice: bool = False
    vendor: dict | None = None
    vendor_key: str | None = None
    invoice_key: str | None = None
    earlier: dict | None = None  # filled if this upload is a duplicate
    po: dict | None = None
    po_was_searched: bool = False
    candidates: list = field(default_factory=list)
    items: list = field(default_factory=list)
    amount_before_tax: Decimal | None = None
    tax_amount: Decimal | None = None
    total: Decimal | None = None

    def add(self, code, name, status, message, action=""):
        self.checks.append({
            "code": code, "name": name, "status": status,
            "message": message, "action": action,
        })

    def is_uncertain(self, *names):
        """True if the reader marked one of these fields as uncertain."""
        for entry in self.fields["uncertain_fields"]:
            # "line_items[0].quantity" counts as "line_items"
            if re.split(r"[.\[]", entry["field"])[0] in names:
                return True
        return False


# --- Stage 1 ---

def check_document(case):
    fields = case.fields
    if fields["document_type"] != "invoice":
        kind = fields["document_type"].replace("_", " ")
        case.add("NOT_AN_INVOICE", "Document type", "review",
                 f"This document is not an invoice (type: {kind}).",
                 "Ask the vendor for the invoice, or correct the document type.")
        return
    case.is_invoice = True
    case.add("DOCUMENT_TYPE", "Document type", "pass", "The document is an invoice.")

    uncertain = {entry["field"] for entry in fields["uncertain_fields"]}
    for entry in fields["uncertain_fields"]:
        values = entry["possible_values"]
        readings = f" Possible values: {', '.join(values)}." if values else ""
        case.add("UNCERTAIN_FIELD", "Unclear value", "review",
                 f"{entry['field']}: {entry['reason']}{readings}",
                 "Check the value on the document and correct it.")

    missing = [label for name, label in REQUIRED_FIELDS.items()
               if not fields[name] and name not in uncertain]
    if missing:
        case.add("MISSING_FIELD", "Required fields", "review",
                 f"Missing on the invoice: {', '.join(missing)}.",
                 "Find the missing value, or ask the vendor for a corrected invoice.")
    elif not uncertain:
        case.add("REQUIRED_FIELDS", "Required fields", "pass", "All required fields are present.")

    if fields["invoice_date"]:
        date = parse_date(fields["invoice_date"])
        if date is None:
            case.add("UNCLEAR_DATE", "Invoice date", "review",
                     f'The date "{fields["invoice_date"]}" is not clear.',
                     "Correct the invoice date.")
        elif fields["invoice_date"] != date.isoformat():
            case.add("DATE_FORMAT", "Invoice date", "info",
                     f'"{fields["invoice_date"]}" was read as {date.isoformat()} (day first).')


# --- Stage 2 ---

def check_vendor(case):
    if not case.is_invoice:
        return
    name, gstin = case.fields["vendor_name"], case.fields["vendor_gstin"]
    vendors = case.tables["vendors"]
    by_name = matching.find_vendor_by_name(name, vendors)
    by_gstin = matching.find_vendor_by_gstin(gstin, vendors)

    if not name:
        case.add("VENDOR_UNKNOWN", "Vendor", "skipped", "No vendor name, so no vendor check.")
        return
    if by_name is None and by_gstin is None:
        if case.is_uncertain("vendor_name"):
            case.add("VENDOR_UNCLEAR", "Vendor", "review",
                     f'"{name}" is not in the vendor list, but the name was hard to read.',
                     "Correct the vendor name.")
        elif doubt := vendor_name_doubt(case, name, vendors):
            case.add("VENDOR_UNCLEAR", "Vendor", "review",
                     f'"{name}" is not in the vendor list, but this can be an OCR mistake. {doubt}',
                     "Compare the vendor name with the document and correct it if needed.")
        else:
            case.add("VENDOR_NOT_FOUND", "Vendor", "block",
                     f'Vendor not found: "{name}" is not in the vendor list.',
                     "Do not pay. Ask procurement if this vendor must be onboarded.")
        return
    if by_name is None or (gstin and by_gstin is not by_name
                           and make_key(gstin) != make_key(by_name["gstin"])):
        case.add("VENDOR_MISMATCH", "Vendor", "review",
                 f'The vendor name "{name}" and GSTIN {gstin} do not belong together in the '
                 "vendor list.",
                 "Confirm who sent this invoice before you continue.")
        return

    case.vendor = by_name
    if by_name["status"] == "Blocked":
        case.add("VENDOR_BLOCKED", "Vendor", "block",
                 f"{by_name['vendor_name']} ({by_name['vendor_id']}) is blocked.",
                 "Do not pay. Ask procurement why this vendor is blocked.")
    elif by_name["status"] != "Approved":
        case.add("VENDOR_NOT_APPROVED", "Vendor", "block",
                 f"{by_name['vendor_name']} has the status {by_name['status']}.",
                 "Do not pay until the vendor is approved.")
    else:
        case.add("VENDOR_APPROVED", "Vendor", "pass",
                 f"{by_name['vendor_name']} ({by_name['vendor_id']}) is an approved vendor.")
    if name != by_name["vendor_name"]:
        case.add("VENDOR_ALIAS", "Vendor name", "info",
                 f'"{name}" was matched to {by_name["vendor_name"]}.')


def vendor_name_doubt(case, name, vendors):
    """Explain why an unknown name on a scan is not certain enough for a block, or None.

    Only the scan reader saves an OCR confidence. So digital PDFs and names that a person
    corrected never have a doubt.
    """
    confidence = case.fields.get("confidence", {}).get("vendor_name")
    if confidence is None:
        return None
    if confidence < config.VENDOR_BLOCK_CONFIDENCE:
        return (f"The OCR confidence is {confidence}%. "
                f"A block needs {config.VENDOR_BLOCK_CONFIDENCE}%.")
    similar = matching.find_similar_vendor_name(name, vendors)
    return f'It looks like the known vendor "{similar}".' if similar else None


# --- Stage 3 ---

def check_duplicate(case):
    number = case.fields["invoice_number"]
    vendor_key = duplicates.make_vendor_key(
        case.vendor["vendor_id"] if case.vendor else None, case.fields["vendor_name"])
    if vendor_key and make_key(number) and not case.is_uncertain("vendor_name", "invoice_number"):
        case.vendor_key, case.invoice_key = vendor_key, make_key(number)

    earlier = duplicates.find_earlier(
        case.vendor_key, case.invoice_key, case.file_path, case.history, case.earlier_runs)
    if earlier and earlier["state"] == duplicates.REJECTED and case.resubmission_of:
        case.add("RESUBMITTED", "Duplicate", "info",
                 f"Resubmitted by a person after the rejection in run {case.resubmission_of}.")
        earlier = None
    if earlier:
        case.earlier = earlier
        message, action = duplicates.describe(earlier)
        case.add({duplicates.APPROVED: "DUPLICATE", duplicates.WAITING: "ALREADY_IN_QUEUE",
                  duplicates.REJECTED: "REJECTED_BEFORE"}[earlier["state"]], "Duplicate",
                 "review" if earlier["state"] == duplicates.WAITING else "block", message, action)
        if number and earlier["invoice_number"] and earlier["invoice_number"] != number:
            case.add("NUMBER_FORMAT", "Invoice number", "info",
                     f'"{number}" is the same invoice as "{earlier["invoice_number"]}".')
    elif not case.is_invoice:
        return
    elif case.invoice_key is None:
        case.add("DUPLICATE_SKIPPED", "Duplicate", "skipped",
                 "The duplicate check needs a clear vendor name and invoice number.")
    else:
        case.add("NOT_DUPLICATE", "Duplicate", "pass",
                 "No other invoice has the same vendor and invoice number.")


# --- Stage 4 ---

def check_tax_and_totals(case):
    """Check the sums on the invoice and find the amount before tax."""
    if not case.is_invoice:
        return
    fields = case.fields
    limit = config.ROUNDING_LIMIT
    problems, confirmed = [], []
    currency = currency_code(fields["currency"])

    case.total = total = parse_amount(fields["total"])
    subtotal = parse_amount(fields["subtotal"])
    taxes = [parse_amount(tax["amount"]) for tax in fields["taxes"]]
    case.items = [read_item(item) for item in fields["line_items"]]

    for name, value in (("total", total), ("subtotal", subtotal)):
        if fields[name] and value is None:
            problems.append(f'the {name} "{fields[name]}" is not a clear amount')

    # 1. Tax: separate, included or none
    treatment = fields["tax_treatment"]
    rate = parse_percent(fields["tax_rate_percent"])
    if treatment == "separate":
        if taxes and None not in taxes:
            case.tax_amount = sum(taxes)
            if subtotal is not None:
                case.amount_before_tax = subtotal
            elif total is not None:
                case.amount_before_tax = total - case.tax_amount
        else:
            problems.append("a tax amount is missing or unclear")
    elif treatment == "included":
        if subtotal is not None and total is not None:
            case.amount_before_tax, case.tax_amount = subtotal, total - subtotal
        elif total is not None and rate is not None:
            before = (total / (1 + rate / 100)).quantize(Decimal("0.01"))
            case.amount_before_tax, case.tax_amount = before, total - before
            case.add("TAX_INCLUDED", "Tax", "info",
                     f"The total includes {rate}% tax. Amount before tax: "
                     f"{format_amount(before, currency)}.")
        else:
            problems.append("the total includes tax, but the tax rate or total is not clear")
    elif treatment == "none" and total is not None:
        case.amount_before_tax, case.tax_amount = total, Decimal("0")
    else:
        problems.append("the invoice does not show clearly how tax is handled")

    # 2. Subtotal + tax = total
    if None not in (subtotal, case.tax_amount, total) and treatment != "included":
        expected = subtotal + case.tax_amount
        if abs(expected - total) > limit:
            problems.append(f"subtotal + tax is {format_amount(expected, currency)}, "
                            f"but the total is {format_amount(total, currency)}")
        else:
            confirmed.append("subtotal + tax = total")

    # 3. Quantity x unit price = line amount
    for item in case.items:
        if None not in (item["quantity"], item["unit_price"], item["line_amount"]):
            expected = item["quantity"] * item["unit_price"]
            if abs(expected - item["line_amount"]) > limit:
                problems.append(f"{item['description']}: quantity x price is "
                                f"{format_amount(expected, currency)}, but the line shows "
                                f"{format_amount(item['line_amount'], currency)}")
            else:
                confirmed.append("quantity x price = line amount")

    # 4. Line amounts add up. Without a subtotal, prices already include the tax.
    line_amounts = [item["line_amount"] for item in case.items]
    prices_include_tax = treatment == "included" and subtotal is None
    target = total if prices_include_tax else case.amount_before_tax
    if line_amounts and None not in line_amounts and target is not None:
        if abs(sum(line_amounts) - target) > limit:
            problems.append(f"the lines add up to {format_amount(sum(line_amounts), currency)}, "
                            f"not {format_amount(target, currency)}")

    # For the comparison with the PO we need unit prices before tax.
    if prices_include_tax and rate is not None:
        for item in case.items:
            if item["unit_price"] is not None:
                item["unit_price"] = item["unit_price"] / (1 + rate / 100)

    # 5. Handwritten amounts need proof from the sums
    if fields["amounts_handwritten"] and not confirmed:
        case.add("HANDWRITTEN_AMOUNT", "Handwriting", "review",
                 "The amount is written by hand, and no calculation on the invoice confirms it.",
                 "Check the amount on the document and correct it if needed.")

    if problems:
        text = "; ".join(dict.fromkeys(problems))
        case.add("TOTALS", "Tax and totals", "review", text[0].upper() + text[1:] + ".",
                 "Check the amounts on the document, or ask the vendor for a corrected invoice.")
    elif case.amount_before_tax is not None and total is not None:
        case.add("TOTALS_OK", "Tax and totals", "pass",
                 f"Before tax {format_amount(case.amount_before_tax, currency)} + tax "
                 f"{format_amount(case.tax_amount, currency)} = total {format_amount(total, currency)}.")


def read_item(item):
    quantity = re.match(r"\s*([\d,]+(?:\.\d+)?)", item["quantity"] or "")
    return {
        "description": item["description"] or "",
        "quantity": parse_amount(quantity.group(1)) if quantity else None,
        "unit_price": parse_amount(item["unit_price"]),
        "line_amount": parse_amount(item["line_amount"]),
    }


# --- Stage 5 ---

def match_po(case):
    if not case.is_invoice:
        return
    if case.vendor is None:
        case.add("PO_SKIPPED", "Purchase order", "skipped",
                 "The PO check needs a known vendor.")
        return
    po_number = case.fields["po_number"]
    if po_number:
        po = matching.find_po_by_number(po_number, case.tables["purchase_orders"])
        if po is None:
            case.add("PO_NOT_FOUND", "Purchase order", "review",
                     f"No matching PO: {po_number} is not in the PO list.",
                     "Ask the vendor or the buyer for the correct PO number.")
            return
        if po["vendor_id"] != case.vendor["vendor_id"]:
            case.add("PO_OTHER_VENDOR", "Purchase order", "review",
                     f"{po['po_number']} belongs to vendor {po['vendor_id']}, but this invoice is "
                     f"from {case.vendor['vendor_id']}.",
                     "Ask the vendor or the buyer for the correct PO number.")
            return
        if po_number != po["po_number"]:
            case.add("PO_FORMAT", "PO number", "info",
                     f'"{po_number}" was matched to {po["po_number"]}.')
    elif case.is_uncertain("po_number"):
        case.add("PO_UNCLEAR", "Purchase order", "skipped", "The PO number is not readable.")
        return
    else:
        po = search_po(case)
        if po is None:
            return

    case.po = po
    if po["status"] != "Approved":
        # A PO we found by searching is not certain enough for a hard block.
        case.add("PO_NOT_APPROVED", "PO status", "review" if case.po_was_searched else "block",
                 f"{po['po_number']} has the status {po['status']}.",
                 "Do not pay until the PO is approved.")
    elif case.po_was_searched:
        case.add("PO_FOUND_BY_SEARCH", "Purchase order", "pass",
                 f"The invoice has no PO number. Only {po['po_number']} matches the vendor, items, "
                 "quantities, prices and amount.")
    else:
        case.add("PO_MATCHED", "Purchase order", "pass",
                 f"{po['po_number']} is approved and belongs to this vendor.")


def search_po(case):
    """No PO number: accept a PO only if exactly one matches strongly."""
    case.po_was_searched = True
    strong, weak = matching.find_candidate_pos(
        case.vendor["vendor_id"], case.items, case.amount_before_tax, case.tables
    )
    case.candidates = strong + weak
    if len(strong) == 1:
        return matching.find_po_by_number(strong[0]["po_number"], case.tables["purchase_orders"])
    if len(strong) > 1:
        numbers = ", ".join(candidate["po_number"] for candidate in strong)
        case.add("PO_AMBIGUOUS", "Purchase order", "review",
                 f"The invoice has no PO number, and {len(strong)} POs match equally: {numbers}.",
                 "Ask which PO is correct. Then enter its number and run the checks again.")
    elif weak:
        details = "; ".join(f"{c['po_number']} ({', '.join(c['conflicts'])})" for c in weak)
        case.add("PO_WEAK_MATCH", "Purchase order", "review",
                 f"The invoice has no PO number, and no PO matches fully. Closest: {details}.",
                 "Ask for the PO number. Then enter it and run the checks again.")
    else:
        case.add("NO_MATCHING_PO", "Purchase order", "review",
                 "No matching PO: the invoice has no PO number, and no PO of this vendor has "
                 "these items.",
                 "Ask the vendor or the buyer for the PO number.")
    return None


# --- Stage 6 ---

def check_amount_and_balance(case):
    """Compare the invoice, and all earlier invoices on the PO, with the PO."""
    if not case.is_invoice:
        return
    if case.earlier and case.earlier["state"] == duplicates.APPROVED:
        case.add("BALANCE_SKIPPED", "Amount and PO balance", "skipped",
                 "Not needed, because this invoice was already accepted.")
        return
    if case.po is None:
        case.add("BALANCE_SKIPPED", "Amount and PO balance", "skipped",
                 "The amount check needs one matching PO.")
        return

    po = case.po
    currency = currency_code(case.fields["currency"])
    if currency and currency != po["currency"]:
        case.add("CURRENCY_MISMATCH", "Currency", "review",
                 f"The invoice is in {currency}, but {po['po_number']} is in {po['currency']}.",
                 "Ask the vendor for an invoice in the PO currency.")
        return
    if currency:
        case.add("CURRENCY_OK", "Currency", "pass", f"Invoice and PO are both in {currency}.")

    limit = matching.tolerance_of(po)
    earlier = [record for record in case.history if record["po_number"] == po["po_number"]]
    check_po_lines(case, po, limit, earlier)
    check_tax_rate(case, po)

    if case.amount_before_tax is None:
        case.add("AMOUNT_UNKNOWN", "Amount and PO balance", "review",
                 "The amount before tax is not known, so it cannot be compared with the PO.",
                 "Correct the amounts and run the checks again.")
        return

    po_amount = Decimal(po["po_amount_before_tax"])
    earlier_amount = sum((Decimal(r["amount_before_tax"]) for r in earlier), Decimal("0"))
    new_total = earlier_amount + case.amount_before_tax
    variance = matching.variance_percent(new_total, po_amount)
    if earlier:
        amounts = (f"{format_amount(earlier_amount)} already invoiced + "
                   f"{format_amount(case.amount_before_tax)} now = {format_amount(new_total)}. ")
    else:
        amounts = f"Invoice {format_amount(case.amount_before_tax)}. "
    amounts += f"PO {format_amount(po_amount)}, all before tax. "

    if variance > limit:
        case.add("OVER_TOLERANCE", "Amount and PO balance", "review",
                 f"{amounts}Variance {variance:+.2f}%, above the {limit}% limit.",
                 "Ask the buyer if the PO was changed or if the extra amount was agreed.")
    elif variance < -limit:
        case.add("PART_INVOICE", "Amount and PO balance", "pass",
                 f"{amounts}This is a part of the PO. "
                 f"{format_amount(po_amount - new_total)} is left.")
    else:
        case.add("AMOUNT_OK", "Amount and PO balance", "pass",
                 f"{amounts}Variance {variance:+.2f}%, within the {limit}% limit.")


def check_po_lines(case, po, limit, earlier):
    po_lines = matching.lines_of_po(po["po_number"], case.tables["po_lines"])
    if not case.items:
        case.add("NO_LINES", "Line items", "info", "The invoice shows no line items to compare.")
        return
    problems = []
    for item, line in matching.pair_lines(case.items, po_lines):
        if line is None:
            problems.append(f'"{item["description"]}" is not on the PO')
            continue
        if item["unit_price"] is not None:
            po_price = Decimal(line["unit_price"])
            variance = matching.variance_percent(item["unit_price"], po_price)
            if abs(variance) > limit:
                problems.append(f"{line['description']}: unit price "
                                f"{format_amount(item['unit_price'])}, PO price "
                                f"{format_amount(po_price)} ({variance:+.2f}%)")
        if item["quantity"] is not None:
            quantity = item["quantity"]
            # The history has one quantity per invoice, so earlier quantities
            # can be added only when the PO has a single line.
            if len(po_lines) == 1:
                quantity += sum(Decimal(r["quantity"]) for r in earlier if r["quantity"])
            if quantity > Decimal(line["quantity"]):
                problems.append(f"{line['description']}: total quantity {quantity}, "
                                f"PO quantity {line['quantity']}")
    if problems:
        case.add("LINE_MISMATCH", "Line items", "review", "; ".join(problems) + ".",
                 "Ask the buyer to confirm these items.")
    else:
        case.add("LINES_OK", "Line items", "pass",
                 "Items, quantities and unit prices agree with the PO.")


def check_tax_rate(case, po):
    expected = parse_percent(po["tax_rate_percent"])
    if expected is None or case.tax_amount is None or not case.amount_before_tax:
        return
    actual = case.tax_amount / case.amount_before_tax * 100
    if abs(actual - expected) > Decimal("0.5"):
        case.add("TAX_RATE", "Tax rate", "review",
                 f"The tax on the invoice is {actual:.2f}%, but the PO expects {expected}%.",
                 "Confirm the correct tax rate.")


# --- Stage 7 ---

def decide(case):
    """The final decision. The strongest status wins."""
    statuses = [check["status"] for check in case.checks]
    if "block" in statuses:
        decision = REJECT
    elif "review" in statuses or "skipped" in statuses:
        decision = REVIEW
    else:
        decision = APPROVE

    important = sorted(
        (check for check in case.checks if check["status"] in ("block", "review")),
        key=lambda check: check["status"] != "block",
    )
    if case.earlier:  # for a duplicate upload, only the earlier invoice matters
        message, next_action = duplicates.describe(case.earlier)
        reasons = [message]
    elif decision == APPROVE:
        reasons = ["All checks passed."]
        next_action = "Ready for payment approval. InvoiceIQ does not pay anything."
    else:
        reasons = [check["message"] for check in important]
        next_action = important[0]["action"] if important else "Check this invoice by hand."
    return {"decision": decision, "reasons": reasons, "next_action": next_action}


# The order matters: later stages use results of earlier ones.
STAGES = [
    ("Check document and required fields", check_document),
    ("Look up vendor", check_vendor),
    ("Check for duplicates", check_duplicate),
    ("Check tax and totals", check_tax_and_totals),
    ("Match purchase order", match_po),
    ("Check amount and PO balance", check_amount_and_balance),
]
