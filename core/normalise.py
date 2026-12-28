"""Small helpers that turn printed text into values we can compare."""

import re
from datetime import datetime
from decimal import Decimal

PLAIN_NUMBER = re.compile(r"\d+(\.\d+)?")
# 1,234.00 and the Indian style 1,23,456.00
NUMBER_WITH_COMMAS = re.compile(r"\d{1,3}(,\d{2,3})*,\d{3}(\.\d+)?")

# Day comes before month, as usual in India.
DATE_FORMATS = (
    "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y", "%d/%m/%y",
    "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d",
)


def parse_amount(text):
    """Turn "Rs. 1,23,900.00/-" into Decimal("123900.00"). Return None if unclear."""
    if text is None:
        return None
    cleaned = re.sub(r"(?i)rs\.?|inr|usd|₹|\$|/-|\s", "", str(text))
    if PLAIN_NUMBER.fullmatch(cleaned) or NUMBER_WITH_COMMAS.fullmatch(cleaned):
        return Decimal(cleaned.replace(",", ""))
    return None


def parse_percent(text):
    if text is None:
        return None
    return parse_amount(str(text).replace("%", ""))


def parse_date(text):
    """Return a date, or None if the format is not known."""
    if not text:
        return None
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(str(text).strip(), date_format).date()
        except ValueError:
            continue
    return None


def make_key(text):
    """Keep only letters and digits: "BIT 2026-077" becomes "BIT2026077"."""
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def name_key(text):
    """Make company names comparable: "A & B Private Limited" -> "AANDBPVTLTD"."""
    name = str(text or "").lower().replace("&", " and ")
    name = re.sub(r"\bprivate\b", "pvt", name)
    name = re.sub(r"\blimited\b", "ltd", name)
    return make_key(name)


def currency_code(text):
    """Return a currency code such as INR, or None if it is missing."""
    cleaned = str(text or "").strip().upper().rstrip(".")
    if cleaned in ("RS", "₹", "INR", "RUPEES"):
        return "INR"
    if cleaned in ("$", "US$", "USD"):
        return "USD"
    return cleaned or None


def format_amount(value, currency="INR"):
    """Show an amount for people. INR uses Indian commas: 1,23,900.00."""
    if value is None or value == "":
        return "unknown"
    text = f"{Decimal(str(value)):.2f}"
    if currency != "INR":
        return f"{currency or ''} {Decimal(text):,.2f}".strip()
    sign = "-" if text.startswith("-") else ""
    whole, decimals = text.lstrip("-").split(".")
    groups = [whole[-3:]]
    whole = whole[:-3]
    while whole:
        groups.insert(0, whole[-2:])
        whole = whole[:-2]
    return f"{sign}₹{','.join(groups)}.{decimals}"
