"""Read the words on a scanned page with Tesseract.

Tesseract is a program that must be installed on this computer. pytesseract starts it
and gives us its answer. Everything stays on this machine.
"""

import io
import os
import shutil
from dataclasses import dataclass
from statistics import median

import pytesseract
from PIL import Image, ImageDraw

from core import config
from core.straighten import straighten

# The normal install folders on Windows. We look here if Tesseract is not on the PATH.
WINDOWS_FOLDERS = (r"C:\Program Files\Tesseract-OCR",
                   os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR"))
# A gap wider than this many text heights starts a new column.
COLUMN_GAP = 2.4
# The second reading step normally takes about 2 seconds.
SECOND_STEP_SECONDS = 20
# Let Tesseract use one processor core. With more, two scans at the same time can block
# each other and become very slow. One page alone takes the same time.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")


class OcrError(Exception):
    """OCR could not run. The message is shown to the user."""


@dataclass
class Word:
    text: str
    confidence: int  # Tesseract's own score, 0 to 100
    left: int
    right: int
    top: int = 0
    height: int = 0


def find_program():
    """Return the path of the Tesseract program, or None if it is not installed."""
    setting = (os.getenv("TESSERACT_CMD") or "").strip().strip('"')
    in_folders = [os.path.join(folder, "tesseract.exe") for folder in WINDOWS_FOLDERS]
    for program in (setting, "tesseract", *in_folders):
        path = shutil.which(program) if program else None
        if path:
            return path
    return None


def find_problem(program):
    """Start Tesseract to see if it really works. Returns None, or the problem as text."""
    if program is None:
        return "Tesseract OCR is not installed, or the app cannot find it."
    pytesseract.pytesseract.tesseract_cmd = program
    try:
        languages = pytesseract.get_languages()
    except (OSError, RuntimeError, pytesseract.TesseractError):
        return "Tesseract OCR is installed, but it does not start."
    return None if "eng" in languages else "Tesseract OCR has no English language data."


def read_rows(images):
    """Return the rows of all pages. A row is a list of cells, a cell is a list of words."""
    program = find_program()
    if program is None:
        raise OcrError("Tesseract OCR is not installed or not on the PATH. "
                       "It is needed to read scans. See README.md.")
    pytesseract.pytesseract.tesseract_cmd = program
    rows = []
    for image in images:
        rows += read_page(image)
    return rows


def read_page(image):
    """Read a page in two steps, because Tesseract sometimes skips a clearly printed line.

    1. Read the whole page.
    2. Paint over every word that was read, and read what is left.

    The second step can only add lines that nobody has read yet. It never replaces a word, so
    a value with a low confidence stays uncertain. If it takes too long, we go on without it:
    a value that is then missing goes to Manual Review.
    """
    page = straighten(Image.open(io.BytesIO(image)).convert("L"))
    lines = read_lines(page, config.OCR_TIMEOUT_SECONDS)
    try:
        rest = read_lines(paint_over(page, lines), SECOND_STEP_SECONDS)
    except OcrError:
        rest = []
    missed = [line for line in rest if is_text(line)]
    lines = sorted(lines + missed, key=lambda line: line[0].top) if missed else lines
    if not lines:
        return []
    column_gap = median(word.height for line in lines for word in line) * COLUMN_GAP
    return [split_into_cells(line, column_gap) for line in lines]


def read_lines(page, seconds):
    """Return the lines that Tesseract finds. A line is a list of words."""
    try:
        # --psm 6: read the page as one block, so that a table row stays on one line.
        data = pytesseract.image_to_data(
            page, lang="eng", config="--psm 6",
            output_type=pytesseract.Output.DICT, timeout=seconds)
    except pytesseract.TesseractError as error:
        raise OcrError(f"Tesseract OCR stopped with an error: {error.message}") from error
    except RuntimeError as error:  # pytesseract reports a timeout like this
        raise OcrError("Tesseract OCR took too long for this page.") from error

    lines = {}
    for i, text in enumerate(data["text"]):
        if text.strip():
            line = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            left, top = data["left"][i], data["top"][i]
            lines.setdefault(line, []).append(
                Word(text.strip(), int(data["conf"][i]), left, left + data["width"][i],
                     top, data["height"][i]))
    return list(lines.values())


def paint_over(page, lines):
    """A copy of the page where the words of these lines have the colour of the paper."""
    copy = page.copy()
    paper = median(page.resize((50, 50)).tobytes())
    draw = ImageDraw.Draw(copy)
    for word in (word for line in lines for word in line):
        draw.rectangle((word.left - 2, word.top - 2, word.right + 2, word.top + word.height + 2),
                       fill=int(paper))
    return copy


def is_text(line):
    """False for dirt and table borders, which Tesseract reads as single, uncertain signs.

    A line is kept or left out as a whole. So an unclear word in a real line is still seen.
    """
    return any(len(word.text) > 1 and word.confidence >= config.OCR_MIN_CONFIDENCE
               for word in line)


def split_into_cells(words, column_gap):
    cells = [[words[0]]]
    for previous, word in zip(words, words[1:]):
        if word.left - previous.right > column_gap:
            cells.append([])
        cells[-1].append(word)
    return cells
