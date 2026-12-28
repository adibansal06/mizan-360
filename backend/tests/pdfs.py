"""Small PDFs made on the spot, so tests don't depend on dataset files."""

from collections.abc import Sequence
from typing import Any

import pymupdf

fitz: Any = pymupdf  # it has no type information

INVOICE_TEXT = "Tax invoice INV-1 from Example Traders for 100 bolts at 5.00 each, total 500.00"


def make_pdf(pages: Sequence[str] = (INVOICE_TEXT,), **save_options: Any) -> bytes:
    """One page per text. An empty text makes a page with a drawing but no words, like a scan."""
    pdf = fitz.open()
    for text in pages:
        page = pdf.new_page()
        page.draw_rect((50, 50, 300, 300), fill=(0.5, 0.5, 0.5))
        if text:
            page.insert_text((72, 400), text, fontsize=8)
    data: bytes = pdf.tobytes(**save_options)
    return data


def locked_pdf(user_password: str = "") -> bytes:
    """Without a user password the file opens normally, but its owner restricted editing."""
    return make_pdf(
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        **({"user_pw": user_password} if user_password else {}),
    )


def huge_page_pdf() -> bytes:
    """One page of 200 x 200 inches: 900 million pixels at 150 DPI."""
    pdf = fitz.open()
    pdf.new_page(width=14400, height=14400).insert_text((72, 72), INVOICE_TEXT)
    data: bytes = pdf.tobytes()
    return data


def unpacks_to_something_huge() -> bytes:
    """Well under 1 MB on disk, but one page of 20 million letters."""
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), INVOICE_TEXT)
    [content] = page.get_contents()
    letters = b"(" + b"A" * 100 + b") Tj\n"
    drawing = pdf.xref_stream(content)
    pdf.update_stream(content, drawing.replace(b"ET", letters * 200_000 + b"ET"), compress=True)
    data: bytes = pdf.tobytes()
    return data


def scanned(data: bytes, *, turned: int = 0, dpi: int = 200) -> bytes:
    """The same pages as pictures only, as a scanner makes them. `turned`: put in sideways."""
    scan = fitz.open()
    for page in fitz.open(stream=data):
        zoom = fitz.Matrix(dpi / 72, dpi / 72).prerotate(turned)
        picture = page.get_pixmap(matrix=zoom, alpha=False)
        size = picture.width * 72 / dpi, picture.height * 72 / dpi
        scan.new_page(width=size[0], height=size[1]).insert_image(
            (0, 0, *size), stream=picture.tobytes("jpeg", jpg_quality=80)
        )
    result: bytes = scan.tobytes()
    return result


def joined(*files: bytes) -> bytes:
    """One PDF with the pages of all of them."""
    whole = fitz.open()
    for data in files:
        whole.insert_pdf(fitz.open(stream=data))
    result: bytes = whole.tobytes()
    return result
