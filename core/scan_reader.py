"""Find the invoice fields in the words that OCR read from a scan.

The rows come from ocr.py. This file never guesses. If a value has a low OCR confidence,
is missing, or was found twice with different values, the field stays empty and is added
to "uncertain_fields". The rules in rules.py send such an invoice to Manual Review.
"""

import re
from dataclasses import replace

from core import config
from core.basic_reader import AMOUNT, LABELS, QUANTITY, find_document_type
from core.normalise import make_key, parse_amount

LABEL_NAMES = {name: field for field, names in LABELS.items() for name in names}
SUBTOTAL = re.compile(r"sub[ -]?total")
TOTAL = re.compile(r"(grand )?total( amount| due| payable)?( ?\(.*\)| inclusive of .*)?")
TAX = re.compile(r"(cgst|sgst|igst|utgst|gst|vat)[ @(]*\d+(\.\d+)? ?%\)?")
TAX_INCLUDED = re.compile(r"inclusive of (\d+(?:\.\d+)?) ?%|(?:gst|vat) ?(\d+(?:\.\d+)?) ?% incl")
ADDRESS = re.compile(r"(?i),|^\d|^gstin")  # not a company name
BILL_TITLES = ("bill", "cash bill", "credit bill", "cash / credit bill", "cash/credit bill")
GLUED = re.compile(r"([A-Za-z.#]+:)(\S+)")  # "Date:06" is a label and a value without a space
PO_WORDS = re.compile(r"\bp\.?o\.?\b|\bpurchase order\b|\border no\b")

NAMES = {
    "vendor_name": "vendor name", "vendor_gstin": "GSTIN", "invoice_number": "invoice number",
    "invoice_date": "invoice date", "po_number": "PO number", "currency": "currency",
    "subtotal": "subtotal", "total": "total",
}


def join(words):
    return " ".join(word.text for word in words)


def lowest(words):
    """A value is only as reliable as its worst word."""
    return min(word.confidence for word in words)


def read_fields(rows):
    cells = [cell for row in rows for cell in row]
    fields = {
        "document_type": document_type(cells),
        "vendor_name": None, "vendor_gstin": None, "invoice_number": None,
        "invoice_date": None, "po_number": None, "currency": None,
        "line_items": [], "subtotal": None, "taxes": [], "tax_rate_percent": None,
        "tax_treatment": "unknown", "total": None,
        "amounts_handwritten": False,  # Tesseract cannot tell us this
        "uncertain_fields": [],
        "confidence": {},  # field -> lowest OCR confidence, for the screen
        "warnings": [],    # notes for the screen that do not change the decision
    }
    found = {name: [] for name in NAMES}  # field -> every value we found for it
    taxes = []
    for row in rows:
        for field, label, value in labelled_values(row):
            if field == "tax":
                taxes.append((label, value))
            else:
                found[field].append(value)

    read_vendor(fields, cells)
    for field in ("invoice_number", "invoice_date", "po_number", "currency"):
        read_value(fields, field, found[field])
    for field in ("subtotal", "total"):
        read_value(fields, field, found[field], is_amount=True)
    read_taxes(fields, taxes, cells)
    read_items(fields, rows)
    check_missing(fields, cells)
    return fields


def mark_uncertain(fields, field, reason):
    fields["uncertain_fields"].append({"field": field, "reason": reason, "possible_values": []})


# --- Labels ---

def field_of_label(text):
    """Return the field that a label such as "Invoice No.:" belongs to, or None."""
    label = text.lower().rstrip(":. ")
    if label in LABEL_NAMES:
        return LABEL_NAMES[label]
    for field, pattern in (("subtotal", SUBTOTAL), ("total", TOTAL), ("tax", TAX)):
        if pattern.fullmatch(label):
            return field
    return None


def split_label(cell):
    """Split a cell into (field, label, words after the label). The field can be None."""
    cell = [part for word in cell for part in split_glued(word)]
    for length in range(len(cell), 0, -1):
        label, rest = join(cell[:length]), cell[length:]
        field = field_of_label(label)
        # "Bill No. K-1" and "Total 500.00" are label + value. "Date of supply" is not.
        if field and (not rest or label[-1] in ":." or rest[0].text[0].isdigit()):
            return field, label, rest
    return None, None, cell


def split_glued(word):
    match = GLUED.fullmatch(word.text)
    return [replace(word, text=text) for text in match.groups()] if match else [word]


def labelled_values(row):
    """Return (field, label, value words) for each label in the row.

    The value is everything between this label and the next one, so unexpected text next
    to a value is not hidden.
    """
    result = []
    for cell in row:
        field, label, rest = split_label(cell)
        if field:
            result.append((field, label, list(rest)))
        elif result:
            result[-1][2].extend(rest)
    return result


# --- Fields ---

def document_type(cells):
    titles = [join(cell) for cell in cells]
    kind = find_document_type(titles)
    if kind == "other" and any(title.lower() in BILL_TITLES for title in titles):
        return "invoice"
    return kind


def read_vendor(fields, cells):
    """The vendor is the first text that is not the title. Its GSTIN is the first GSTIN."""
    names = [cell for cell in cells if document_type([cell]) == "other"]
    if names and ADDRESS.search(join(names[0])):
        # The name was not read, so the next line came first. That is not an unknown vendor.
        mark_uncertain(fields, "vendor_name",
                       f'OCR found "{join(names[0])}" where the vendor name should be.')
    elif names:
        read_value(fields, "vendor_name", [names[0]])
    for cell in cells:
        value = re.sub(r"(?i)^GSTIN[ :.]*", "", join(cell))
        if value and value != join(cell):
            fields["confidence"]["vendor_gstin"] = lowest(cell[1:] or cell)
            if fields["confidence"]["vendor_gstin"] >= config.OCR_MIN_CONFIDENCE:
                fields["vendor_gstin"] = value
            else:
                # The vendor is matched by name, so this alone needs no review.
                fields["warnings"].append(
                    f'The GSTIN was read as "{value}" with only '
                    f'{fields["confidence"]["vendor_gstin"]}% confidence. It was not used. '
                    "The vendor is matched by name.")
            return


def read_value(fields, field, values, is_amount=False):
    """Save the value if it is clear. `values` has the words of every place it was found."""
    if not values:
        return
    readable = [words for words in values if words]
    name = NAMES[field]
    if not readable:
        mark_uncertain(fields, field, f"The label is there, but OCR could not read the {name}.")
        return
    texts = list(dict.fromkeys(join(words) for words in readable))
    confidence = min(lowest(words) for words in readable)
    fields["confidence"][field] = confidence
    if len({make_key(text) for text in texts}) > 1:
        mark_uncertain(fields, field, f"OCR found different values: {'; '.join(texts)}.")
    elif confidence < config.OCR_MIN_CONFIDENCE:
        mark_uncertain(fields, field, low_confidence(texts[0], confidence))
    elif is_amount and clear_amount(texts[0]) is None:
        mark_uncertain(fields, field, f'OCR read "{texts[0]}", which is not a clear amount.')
    else:
        fields[field] = texts[0]


def low_confidence(text, confidence):
    return (f'OCR read "{text}" with {confidence}% confidence. '
            f"The limit is {config.OCR_MIN_CONFIDENCE}%.")


def clear_amount(text):
    """Return the amount, or None. "1 1,300/-" is not clear, because a digit can be missing."""
    number = re.sub(r"(?i)^(rs\.?|inr|₹) ?| ?/-$", "", text)
    return None if " " in number else parse_amount(number)


def read_taxes(fields, taxes, cells):
    for label, words in taxes:
        text = join(words)
        amount = None
        if not words:
            mark_uncertain(fields, "taxes", f"OCR could not read the amount of {label}.")
        else:
            confidence = lowest(words)
            fields["confidence"]["taxes"] = min(
                confidence, fields["confidence"].get("taxes", 100))
            if confidence < config.OCR_MIN_CONFIDENCE:
                mark_uncertain(fields, "taxes", f"{label}: {low_confidence(text, confidence)}")
            elif clear_amount(text) is None:
                mark_uncertain(fields, "taxes",
                               f'{label}: OCR read "{text}", which is not a clear amount.')
            else:
                amount = text
        fields["taxes"].append({"label": label, "amount": amount})
    if taxes:
        fields["tax_treatment"] = "separate"
        return
    for cell in cells:
        included = TAX_INCLUDED.search(join(cell).lower())
        if included:
            fields["tax_treatment"] = "included"
            fields["tax_rate_percent"] = included.group(1) or included.group(2)
            fields["confidence"]["taxes"] = lowest(cell)
            if lowest(cell) < config.OCR_MIN_CONFIDENCE:
                mark_uncertain(fields, "taxes", low_confidence(join(cell), lowest(cell)))
            return


def read_items(fields, rows):
    """An item row ends with: description, whole number, amount, amount."""
    for row in rows:
        if len(row) < 4:
            continue
        cells = row[-4:]
        texts = [join(cell) for cell in cells]
        if not (QUANTITY.fullmatch(texts[1]) and AMOUNT.fullmatch(texts[2])
                and AMOUNT.fullmatch(texts[3])):
            continue
        item = dict(zip(("description", "quantity", "unit_price", "line_amount"), texts))
        for part, cell in zip(item, cells):
            confidence = lowest(cell)
            fields["confidence"]["line_items"] = min(
                confidence, fields["confidence"].get("line_items", 100))
            if confidence < config.OCR_MIN_CONFIDENCE:
                mark_uncertain(fields, "line_items", f"{part.replace('_', ' ')}: "
                               + low_confidence(item[part], confidence))
                item[part] = None
        fields["line_items"].append(item)


def check_missing(fields, cells):
    """On a scan, "not found" can also mean "not readable". So a person must look.

    With item rows, the rules can always compare quantity x price, the lines and the total.
    So the sums must confirm the amounts before a scan can be approved.
    """
    if not fields["line_items"]:
        mark_uncertain(fields, "line_items", "OCR found no complete item row (item, quantity, "
                       "price, amount), so the sums cannot confirm the amounts.")
    uncertain = {entry["field"] for entry in fields["uncertain_fields"]}
    if (fields["subtotal"] is None and fields["tax_treatment"] == "separate"
            and "subtotal" not in uncertain):
        mark_uncertain(fields, "subtotal", "OCR did not find the subtotal.")
    if (fields["po_number"] is None and "po_number" not in uncertain
            and any(PO_WORDS.search(join(cell).lower()) for cell in cells)):
        mark_uncertain(fields, "po_number",
                       "The scan mentions a PO, but OCR could not find its number.")
