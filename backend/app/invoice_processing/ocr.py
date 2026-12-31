"""Reads every page of a document with PaddleOCR's PP-OCRv6 models, on this computer.

The models run in RapidOCR on ONNX Runtime, because PaddleOCR's own engine (paddlepaddle) has no build
for this Python version. This is the only OCR in the app; pipeline.py calls it for every document.
"""

import io
import logging
import math
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import mean, median

import numpy as np
import pymupdf
from PIL import Image, ImageFilter, ImageOps

from app.core.config import get_settings
from app.services.storage import PDF_LOCK, image_as_jpeg

RUNTIME = "PP-OCRv6 models on RapidOCR"
MAX_SIDE = 2000  # the OCR shrinks anything larger
MIN_PAGE_TEXT = 40  # characters; a PDF page with fewer has no text of its own
AGREEMENT = 0.8  # how much of the OCR's words a PDF's own text must contain to be trusted
# Labels at the left edge of a bill. "ill No" and "ub Total" mean that the edge is missing.
EDGE_LABELS = ("BILLNO", "INVOICENO", "INVOICEDATE", "CUSTOMER", "MOBILE", "DATETIME", "TERMINAL", "CASHIER", "SALESMAN",
               "PRODUCT", "DESCRIPTION", "PARTICULARS", "SUBTOTAL", "TOTAL", "GRANDTOTAL", "BILLDISCOUNT", "ITEMDISCOUNT",
               "ROUNDOFF", "PAYMENT", "TAXABLE", "QUANTITY")
CUT_LABELS = 3  # this many on one page; one or two could be ordinary misreadings
_OCR_LOCK = threading.Lock()  # one page at a time: it already uses every processor core


@dataclass(frozen=True)
class Line:
    text: str
    confidence: float
    box: np.ndarray  # the four corners, clockwise from the top left of the text


@dataclass
class Page:
    number: int
    lines: list[Line]
    picture: bytes  # upright, for reading the page with Claude Vision
    text: str = ""  # in printed rows, top to bottom
    is_blank: bool = False
    is_exact: bool = False  # text is the PDF's own, and the OCR agrees with it
    rotation: int = 0
    letters: int = field(init=False)
    confidence: float = field(init=False)  # average, by length of line
    clear: float = field(init=False)  # the share of the characters in confidently read lines

    def __post_init__(self):
        self.letters = sum(len(line.text) for line in self.lines)
        self.confidence = sum(x.confidence * len(x.text) for x in self.lines) / self.letters if self.letters else 0.0
        self.clear = _clear_letters(self.lines) / self.letters if self.letters else 0.0

    @property
    def is_readable(self) -> bool:
        settings = get_settings()
        return self.letters >= settings.ocr_min_characters and self.clear >= settings.ocr_quality_threshold

    @property
    def is_cut_off(self) -> bool:
        """Clear text, but the left edge is missing, so the extraction would be doubtful anyway."""
        return not self.is_exact and len({cut for x in self.lines if (cut := _cut_label(x.text))}) >= CUT_LABELS


def _cut_label(text: str) -> str | None:
    """The label that this line starts with, when its first one or two letters are missing."""
    start = re.sub(r"[^A-Z]", "", text.upper())
    if start.startswith(EDGE_LABELS):
        return None
    for label in EDGE_LABELS:
        for rest in (label[1:], label[2:]):
            if start == rest and len(rest) >= 4 or len(rest) >= 5 and start.startswith(rest):
                return label
    return None


def _clear_letters(lines: list[Line]) -> int:
    least = get_settings().ocr_min_confidence
    return sum(len(line.text) for line in lines if line.confidence >= least)


@lru_cache
def _engine():
    from rapidocr import RapidOCR  # imported on first use, because it takes seconds to load

    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    return RapidOCR(params={"Global.log_level": "warning"})


def read_pages(data: bytes, mime: str) -> list[Page]:
    """OCR of every page, whether or not a PDF has text of its own."""
    return [_read_page(n, picture, own_text) for n, (picture, own_text) in enumerate(_pictures(data, mime), 1)]


def read_page(data: bytes, number: int) -> Page:
    """OCR of one page of a PDF, so that a long file can be read bit by bit."""
    picture, own_text, _ = _picture(data, number - 1)
    return _read_page(number, picture, own_text)


def upright_picture(data: bytes, number: int, rotation: int = 0) -> bytes:
    """The picture of a page that was read earlier, for Claude Vision."""
    picture = _picture(data, number - 1)[0]
    return _jpeg(Image.open(io.BytesIO(picture)).convert("RGB").rotate(rotation, expand=True)) if rotation else picture


def _pictures(data: bytes, mime: str) -> Iterator[tuple[bytes, str]]:
    """The picture of each page, and the text the PDF itself holds for it."""
    if mime != "application/pdf":
        yield image_as_jpeg(data), ""
        return
    number, count = 0, 1
    while number < count:
        picture, text, count = _picture(data, number)
        yield picture, text
        number += 1


def _picture(data: bytes, number: int) -> tuple[bytes, str, int]:
    # Opened again for each page, so that other work is not locked out during the OCR.
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as pdf:
        page = pdf[number]
        text = page.get_text("text", sort=True).strip()
        zoom = min(3.0, MAX_SIDE / max(page.rect.width, page.rect.height, 1))
        picture = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpeg", jpg_quality=92)
        return picture, text, pdf.page_count


def _read_page(number: int, picture: bytes, own_text: str) -> Page:
    page = Page(number, _recognise(picture), picture)
    if not page.is_readable:
        page = _try_harder(page)
    page.text = _layout(page.lines) if page.lines else ""
    if page.lines and len(own_text) >= MIN_PAGE_TEXT and "\ufffd" not in own_text and _agrees(page.text, own_text):
        page.text, page.is_exact = own_text, True
    return page


def _try_harder(page: Page) -> Page:
    """Turns a page that was photographed sideways or upside down, then sharpens a faint one."""
    image = Image.open(io.BytesIO(page.picture)).convert("RGB")
    if not page.lines and np.asarray(image.convert("L").resize((200, 200))).std() < 3:
        page.is_blank = True
        return page
    best = page
    if page.clear < 0.6:  # text that is not upright is read as nonsense, with a low confidence
        long = [line.box for line in page.lines if len(line.text) > 4] or [line.box for line in page.lines]
        tall = sum(np.ptp(box[:, 1]) > np.ptp(box[:, 0]) for box in long) > len(long) / 2
        for angle in (90, 270) if tall else (180,):
            turned = _jpeg(image.rotate(angle, expand=True))
            best = max(best, Page(page.number, _recognise(turned), turned, rotation=angle), key=_quality)
    if not best.is_readable:
        grey = ImageOps.autocontrast(Image.open(io.BytesIO(best.picture)).convert("L"), cutoff=1)
        if max(grey.size) < MAX_SIDE:
            scale = min(2.0, MAX_SIDE / max(grey.size))
            grey = grey.resize((round(grey.width * scale), round(grey.height * scale)), Image.Resampling.LANCZOS)
        sharp = _jpeg(grey.filter(ImageFilter.UnsharpMask(2, 120, 3)).convert("RGB"))
        # The picture kept for Vision is the original one, not the sharpened one.
        best = max(best, Page(page.number, _recognise(sharp), best.picture, rotation=best.rotation), key=_quality)
    return best


def _quality(page: Page) -> tuple:
    return page.is_readable, page.clear * _clear_letters(page.lines)


def _jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return out.getvalue()


def _recognise(picture: bytes) -> list[Line]:
    with _OCR_LOCK:
        # Its own check for upside-down lines is off: it hides that the whole page is upside down.
        found = _engine()(picture, use_cls=False)
    if found.boxes is None or not found.txts:
        return []
    return [Line(text.strip(), float(score), np.asarray(box, float))
            for box, text, score in zip(found.boxes, found.txts, found.scores) if text.strip()]


def _agrees(ocr_text: str, own_text: str) -> bool:
    """Whether a PDF's own text is what is visible. Hidden or broken text layers are not trusted."""
    def words(text):
        return set(re.findall(r"[A-Z0-9]{3,}", text.upper()))

    seen, own = words(ocr_text), words(own_text)
    return bool(seen) and len(seen & own) >= AGREEMENT * len(seen) and len(seen & own) >= AGREEMENT * 0.75 * len(own)


def _layout(lines: list[Line]) -> str:
    """Puts the pieces back in printed rows, so that each amount stays beside its label."""
    # A tilted photo is straightened first, using the slope of its longer lines.
    longest = sorted(lines, key=lambda line: -len(line.text))[:max(3, len(lines) // 3)]
    angle = median(math.atan2(*(line.box[1] - line.box[0])[::-1]) for line in longest)
    cos, sin = math.cos(-angle), math.sin(-angle)
    pieces = []
    for line in lines:
        x = line.box[:, 0] * cos - line.box[:, 1] * sin
        y = line.box[:, 0] * sin + line.box[:, 1] * cos
        pieces.append((mean(y), min(x), max(x), max(y) - min(y), line.text))
    height = median(p[3] for p in pieces)
    rows = []
    for piece in sorted(pieces):
        if rows and piece[0] - mean(p[0] for p in rows[-1]) < 0.5 * height:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    return "\n".join("   ".join(p[4] for p in sorted(row, key=lambda p: p[1])) for row in rows)
