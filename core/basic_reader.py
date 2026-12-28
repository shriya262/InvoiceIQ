"""Read a digital invoice by looking for known labels.

It works only for PDFs with real text and simple layouts. scan_reader.py reads scans. It never guesses: a label it cannot find gives None.
"""

import re

LABELS = {
    "invoice_number": ("invoice no", "invoice number", "invoice #", "bill no", "challan no"),
    "invoice_date": ("date", "invoice date", "dated", "invoice dated", "bill date", "date of issue",
                     "issue date"),
    "po_number": ("po number", "po no", "your po ref", "buyer order no"),
    "currency": ("currency",),
}
AMOUNT = re.compile(r"\d[\d,]*\.\d{2}")
QUANTITY = re.compile(r"\d+")
TAX_LABEL = re.compile(r"(?i)^(CGST|SGST|IGST|GST|VAT)\b.*?(\d+(?:\.\d+)?)\s*%")
TAX_INCLUDED = re.compile(r"(?i)inclusive of (\d+(?:\.\d+)?)\s*%")


def read_fields(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    fields = {
        "document_type": find_document_type(lines),
        "vendor_name": lines[0] if lines else None,
        "vendor_gstin": None,
        "invoice_number": None,
        "invoice_date": None,
        "po_number": None,
        "currency": None,
        "line_items": [],
        "subtotal": None,
        "taxes": [],
        "tax_rate_percent": None,
        "tax_treatment": "unknown",
        "total": None,
        "amounts_handwritten": False,
        "uncertain_fields": [],
    }

    for position, line in enumerate(lines):
        next_line = lines[position + 1] if position + 1 < len(lines) else ""
        label = line.lower().rstrip(":. ")

        if line.upper().startswith("GSTIN") and fields["vendor_gstin"] is None:
            fields["vendor_gstin"] = line.split(":", 1)[-1].strip()

        if line.endswith(":"):
            for field, names in LABELS.items():
                if label in names and fields[field] is None:
                    fields[field] = next_line or None

        if AMOUNT.fullmatch(next_line):
            tax = TAX_LABEL.match(line)
            if label == "subtotal":
                fields["subtotal"] = next_line
            elif label.startswith("total"):
                fields["total"] = next_line
                included = TAX_INCLUDED.search(line)
                if included:
                    fields["tax_treatment"] = "included"
                    fields["tax_rate_percent"] = included.group(1)
            elif tax:
                fields["taxes"].append({"label": line, "amount": next_line})
                fields["tax_treatment"] = "separate"

        # An item row is: description, whole number, amount, amount
        row = lines[position:position + 4]
        if (len(row) == 4 and QUANTITY.fullmatch(row[1])
                and AMOUNT.fullmatch(row[2]) and AMOUNT.fullmatch(row[3])):
            fields["line_items"].append({
                "description": row[0], "quantity": row[1],
                "unit_price": row[2], "line_amount": row[3],
            })
    return fields


def find_document_type(lines):
    titles = [line.lower() for line in lines]
    if any("delivery challan" in title or "delivery note" in title for title in titles):
        return "delivery_note"
    if any(title in ("credit note", "tax credit note") for title in titles):
        return "credit_note"
    if any(title in ("invoice", "tax invoice") for title in titles):
        return "invoice"
    return "other"
