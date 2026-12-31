"""Uploaded files: checking, saving and page previews. Files are never served publicly."""

import io
import threading
import uuid
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from app.core.config import get_settings

# PyMuPDF is not thread-safe, so every use in this app must hold this lock.
PDF_LOCK = threading.Lock()
Image.MAX_IMAGE_PIXELS = 60_000_000  # refuse decompression bombs

EXTENSIONS = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}


class BadFile(ValueError):
    """The message is safe to show to the user."""


def inspect_file(data: bytes) -> tuple[str, int]:
    """Return (mime type, page count) from the content, never from the name."""
    if not data:
        raise BadFile("The file is empty")
    if data[:1024].lstrip().startswith(b"%PDF-"):
        try:
            with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as pdf:
                locked, pages = pdf.needs_pass, 0 if pdf.needs_pass else pdf.page_count
        except Exception as exc:
            raise BadFile("The PDF is damaged and cannot be opened") from exc
        if locked:
            raise BadFile("The PDF is password protected. Remove the password and upload again")
        if not pages:
            raise BadFile("The PDF has no pages")
        limit = get_settings().max_pages
        if pages > limit:
            raise BadFile(f"The PDF has {pages} pages; the limit is {limit}")
        return "application/pdf", pages
    mime = ("image/jpeg" if data.startswith(b"\xff\xd8\xff")
            else "image/png" if data.startswith(b"\x89PNG\r\n\x1a\n") else None)
    if mime is None:
        raise BadFile("Only PDF, JPG and PNG files are accepted")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
    except Exception as exc:
        raise BadFile("The image is damaged or too large to open") from exc
    return mime, 1


def path_for(storage_key: str) -> Path:
    root = get_settings().storage_dir.resolve()
    path = (root / storage_key).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Storage key is outside the storage folder")
    return path


def save(firm_id: uuid.UUID, mime: str, data: bytes) -> str:
    key = f"{firm_id}/{uuid.uuid4()}{EXTENSIONS[mime]}"
    path = path_for(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key


def _upright(data: bytes) -> Image.Image:
    """RGB image, turned upright because phone photos carry a rotation flag."""
    with Image.open(io.BytesIO(data)) as image:
        upright = ImageOps.exif_transpose(image)
        if upright.mode in ("RGBA", "LA", "P"):  # put transparent images on white
            upright = upright.convert("RGBA")
            page = Image.new("RGBA", upright.size, "white")
            page.alpha_composite(upright)
            upright = page
        return upright.convert("RGB")


def _jpeg(image: Image.Image, max_side: int) -> bytes:
    image.thumbnail((max_side, max_side))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def image_as_jpeg(data: bytes, max_side: int = 2400) -> bytes:
    return _jpeg(_upright(data), max_side)


def image_parts(data: bytes, max_side: int = 2400) -> list[bytes]:
    """Long till rolls become overlapping parts, so that small print is not shrunk away."""
    image = _upright(data)
    width, height = image.size
    if height <= max_side or height < 2.5 * width:
        return [_jpeg(image, max_side)]
    part = max(2 * width, height // 6)
    step = part - part // 8
    tops = range(0, max(height - part // 8, 1), step)
    return [_jpeg(image.crop((0, top, width, min(top + part, height))), max_side) for top in tops]


def pick_pages(data: bytes, numbers: list[int]) -> bytes:
    """A PDF of only these pages (from 1). The original file is never changed."""
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as pdf, pymupdf.open() as part:
        for number in numbers:
            part.insert_pdf(pdf, from_page=number - 1, to_page=number - 1)
        return part.tobytes(garbage=3, deflate=True)


def render_page(data: bytes, mime: str, page: int, max_side: int = 2400) -> tuple[bytes, str]:
    if mime != "application/pdf":
        return image_as_jpeg(data, max_side), "image/jpeg"
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as pdf:
        # Cap the size so an oversized page cannot exhaust memory.
        rect = pdf[page].rect
        zoom = min(2.0, max_side / max(rect.width, rect.height, 1))
        return pdf[page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"), "image/png"


def pdf_text(data: bytes) -> str:
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as pdf:
        return "\n".join(page.get_text("text", sort=True) for page in pdf)
