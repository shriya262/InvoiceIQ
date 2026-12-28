"""Open a PDF and get its text, or page images if it is a scan."""

import pymupdf

from core import config

MIN_TEXT_CHARACTERS = 30  # fewer than this on a page means the page is a scan
PICTURE_PAGE = 0.5  # a picture that covers more than this part of the page means a scan
INVISIBLE = 3  # the PDF code for text that is in the file but is not painted
MAX_IMAGE_SIDE = 6000  # pixels, so that a poster-size page cannot use all the memory


class InvalidPdf(Exception):
    """The uploaded file cannot be used."""


def open_pdf(file_bytes):
    """Check the file and open it. The caller must close it."""
    if len(file_bytes) > config.MAX_FILE_MB * 1024 * 1024:
        raise InvalidPdf(f"The file is larger than {config.MAX_FILE_MB} MB.")
    if b"%PDF" not in file_bytes[:1024]:
        raise InvalidPdf("This file is not a PDF.")
    try:
        document = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as error:
        raise InvalidPdf("The PDF is damaged and cannot be opened.") from error
    problem = None
    if document.needs_pass:
        problem = "The PDF is protected with a password."
    elif document.page_count == 0:
        problem = "The PDF has no pages."
    elif document.page_count > config.MAX_PAGES:
        problem = f"The PDF has more than {config.MAX_PAGES} pages."
    if problem:
        document.close()
        raise InvalidPdf(problem)
    return document


def read_pdf(file_bytes):
    """Return the text and, if any page is a scan, an image of every page."""
    with open_pdf(file_bytes) as document:
        page_texts = [page.get_text().strip() for page in document]
        is_scan = any(needs_ocr(page, text) for page, text in zip(document, page_texts))
        images = [ocr_image(page) for page in document] if is_scan else []
    return {
        "is_scan": is_scan,
        "pages": len(page_texts),
        "text": "\n\n".join(page_texts),
        "images": images,
    }


def needs_ocr(page, text):
    """True if the text inside the PDF is missing, or can differ from what a person sees.

    Many scanners save a picture of the page plus an invisible text layer. That text can be
    wrong, and nobody can see it. So we do not trust it, and OCR reads the visible page.
    """
    if len(text) < MIN_TEXT_CHARACTERS:
        return True
    if any(span["type"] == INVISIBLE or span["opacity"] == 0 for span in page.get_texttrace()):
        return True
    words = [pymupdf.Rect(word[:4]) for word in page.get_text("words")]
    for picture in page.get_image_info():
        area = pymupdf.Rect(picture["bbox"]) & page.rect
        if area.get_area() > PICTURE_PAGE * page.rect.get_area():
            return True
        if any(area.intersects(word) for word in words):  # it can cover the real text
            return True
    return False


def ocr_image(page):
    """A sharp grey image of the page for OCR. Very large pages get fewer dots per inch."""
    longest_side = max(page.rect.width, page.rect.height) / 72  # in inches
    dpi = min(config.OCR_DPI, int(MAX_IMAGE_SIDE / longest_side))
    return page.get_pixmap(dpi=max(dpi, 1), colorspace=pymupdf.csGRAY).tobytes("png")


def page_image(page, dpi):
    return page.get_pixmap(dpi=dpi).tobytes("jpeg", jpg_quality=90)


def preview_images(file_bytes, dpi=110):
    """Page images for the screen."""
    with open_pdf(file_bytes) as document:
        return [page_image(page, dpi) for page in document]
