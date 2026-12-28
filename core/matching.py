"""Find the vendor and the purchase order that belong to an invoice."""

from decimal import Decimal
from difflib import SequenceMatcher

from core import config
from core.normalise import make_key, name_key, parse_amount


# --- Vendor ---

def find_vendor_by_name(name, vendors):
    """Match the display name or an alias exactly, after normalising both."""
    wanted = name_key(name)
    if not wanted:
        return None
    for vendor in vendors.to_dict("records"):
        known_names = [vendor["vendor_name"], *vendor["aliases"].split(";")]
        if wanted in [name_key(known) for known in known_names if known.strip()]:
            return vendor
    return None


def find_vendor_by_gstin(gstin, vendors):
    wanted = make_key(gstin)
    if not wanted:
        return None
    for vendor in vendors.to_dict("records"):
        if make_key(vendor["gstin"]) == wanted:
            return vendor
    return None


def find_similar_vendor_name(name, vendors):
    """Return the known name that looks most like this one, or None if none is close.

    This never selects a vendor. It only shows that a name on a scan can be a reading mistake.
    """
    known_names = [known.strip() for vendor in vendors.to_dict("records")
                   for known in [vendor["vendor_name"], *vendor["aliases"].split(";")]
                   if known.strip()]

    def similarity(known):
        return SequenceMatcher(None, name_key(name), name_key(known)).ratio()

    best = max(known_names, key=similarity, default=None)
    return best if best and similarity(best) >= config.VENDOR_NAME_SIMILAR else None


# --- Purchase order ---

def find_po_by_number(po_number, purchase_orders):
    """Exact lookup. Spaces and dashes do not matter: "PO 1016" = "PO-1016"."""
    wanted = make_key(po_number)
    for po in purchase_orders.to_dict("records"):
        if make_key(po["po_number"]) == wanted:
            return po
    return None


def lines_of_po(po_number, po_lines):
    return po_lines[po_lines["po_number"] == po_number].to_dict("records")


def tolerance_of(po):
    value = parse_amount(po["tolerance_percent"])
    return config.DEFAULT_TOLERANCE_PERCENT if value is None else value


def variance_percent(value, reference):
    """How far `value` is from `reference`, in percent. The result keeps its sign."""
    if reference == 0:
        return Decimal("0") if value == 0 else Decimal("100")
    return (value - reference) / reference * 100


def similarity(first, second):
    """Compare two descriptions: 0 = different, 1 = identical."""
    first = " ".join(str(first or "").lower().split())
    second = " ".join(str(second or "").lower().split())
    return SequenceMatcher(None, first, second).ratio()


def pair_lines(items, po_lines):
    """Pair each invoice item with the most similar PO line, or with None."""
    free = list(po_lines)
    pairs = []
    for item in items:
        best = max(free, key=lambda line: similarity(item["description"], line["description"]),
                   default=None)
        if best and similarity(item["description"], best["description"]) >= config.DESCRIPTION_MATCH:
            free.remove(best)
            pairs.append((item, best))
        else:
            pairs.append((item, None))
    return pairs


def find_candidate_pos(vendor_id, items, amount_before_tax, tables):
    """Used when the invoice shows no PO number.

    Look at every PO of this vendor. Return (strong, weak):
    - strong: all items are on the PO, and every known quantity, unit price and
      the amount before tax agree with it.
    - weak: all items are on the PO, but something does not agree.
    """
    strong, weak = [], []
    if not items:
        return strong, weak
    orders = tables["purchase_orders"]
    for po in orders[orders["vendor_id"] == vendor_id].to_dict("records"):
        pairs = pair_lines(items, lines_of_po(po["po_number"], tables["po_lines"]))
        if any(line is None for _, line in pairs):
            continue
        conflicts = find_conflicts(pairs, amount_before_tax, po)
        candidate = {
            "po_number": po["po_number"],
            "description": "; ".join(line["description"] for _, line in pairs),
            "amount_before_tax": po["po_amount_before_tax"],
            "ship_to": po.get("ship_to", ""),
            "conflicts": conflicts,
        }
        (weak if conflicts else strong).append(candidate)
    return strong, weak


def find_conflicts(pairs, amount_before_tax, po):
    limit = tolerance_of(po)
    conflicts = []
    for item, line in pairs:
        if item["quantity"] is None and item["unit_price"] is None:
            conflicts.append("no quantity or unit price to compare")
        if item["quantity"] is not None and item["quantity"] != Decimal(line["quantity"]):
            conflicts.append(f"quantity {item['quantity']} is not {line['quantity']}")
        if item["unit_price"] is not None:
            variance = variance_percent(item["unit_price"], Decimal(line["unit_price"]))
            if abs(variance) > limit:
                conflicts.append(f"unit price differs by {variance:+.2f}%")
    if amount_before_tax is None:
        conflicts.append("amount before tax is unknown")
    else:
        variance = variance_percent(amount_before_tax, Decimal(po["po_amount_before_tax"]))
        if abs(variance) > limit:
            conflicts.append(f"amount differs by {variance:+.2f}%")
    return conflicts
