"""Turn a scanned page upright and remove a clear tilt, before OCR reads it.

Good pages are not touched, because every rotation makes the letters a little less sharp.
Only Pillow and Tesseract are used. The page is never cleaned or repainted.
"""

import logging
import re

import pytesseract
from PIL import Image, ImageOps

from core import config

logger = logging.getLogger("invoiceiq.straighten")

SMALL_SIDE = 1000  # pixels. The tilt is measured on a small copy, which is much faster.


def straighten(image):
    """Return the page upright and level. A page that is already fine comes back unchanged."""
    page = image
    tilt = find_tilt(page)
    if abs(tilt) >= config.MIN_TILT_DEGREES:
        page = page.rotate(tilt, Image.Resampling.BICUBIC, expand=True, fillcolor="white")
    turn = find_turn(page)
    if turn:
        page = page.rotate(-turn, expand=True)
    if page is not image:
        logger.info("Page straightened: tilt %.1f, turn %s degrees", tilt, turn)
    return page


def find_tilt(image):
    """Return the angle, in degrees, that makes the text lines level.

    Rows of level text change sharply between dark (text) and white (gap between lines).
    We try many angles and take the one with the sharpest changes.
    """
    small = image.convert("L")
    small.thumbnail((SMALL_SIDE, SMALL_SIDE))
    # Dark text becomes bright, and the grey paper becomes black.
    small = ImageOps.invert(ImageOps.autocontrast(small, cutoff=1))
    small = small.point(lambda value: value if value > 90 else 0).convert("F")

    limit = config.MAX_TILT_DEGREES
    # Smallest angles first: if two angles are equally good, for example on an empty page,
    # max() keeps the first one.
    angles = sorted(range(-limit, limit + 1), key=abs)
    best = max(angles, key=lambda angle: sharpness(small, angle))
    nearby = sorted((best + step / 5 for step in range(-4, 5)), key=abs)
    return max(nearby, key=lambda angle: sharpness(small, angle))


def sharpness(image, angle):
    turned = image.rotate(angle, Image.Resampling.BILINEAR)
    # Squeeze the page to one pixel per row: the average brightness of each row.
    column = turned.resize((1, turned.height), Image.Resampling.BOX)
    rows = [column.getpixel((0, y)) for y in range(column.height)]
    return sum((below - above) ** 2 for above, below in zip(rows, rows[1:]))


def find_turn(image):
    """Ask Tesseract if the page lies on its side or upside down. Returns 0, 90, 180 or 270."""
    try:
        answer = pytesseract.image_to_osd(image, config="--dpi 300",
                                          timeout=config.OCR_TIMEOUT_SECONDS)
    except (pytesseract.TesseractError, RuntimeError):
        return 0  # too little text to be sure, so we leave the page as it is
    turn = re.search(r"Rotate: (\d+)", answer)
    certainty = re.search(r"Orientation confidence: ([\d.]+)", answer)
    if not turn or not certainty or float(certainty.group(1)) < config.MIN_TURN_CONFIDENCE:
        return 0
    return int(turn.group(1))
