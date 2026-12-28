"""The size of a JPG or PNG, from its first bytes."""

import pytest

from mizan import pictures
from tests.pdfs import fitz, make_pdf


def picture(kind: str) -> bytes:
    page = fitz.open(stream=make_pdf())[0]
    data: bytes = page.get_pixmap(dpi=100).tobytes(kind)
    return data


@pytest.mark.parametrize(("kind", "name"), [("png", "image/png"), ("jpeg", "image/jpeg")])
def test_size_and_kind(kind: str, name: str) -> None:
    data = picture(kind)
    expected = fitz.Pixmap(data)
    assert pictures.media_type(data) == name
    assert pictures.size(data) == (expected.width, expected.height)
    for kept in (3, 10, 30, len(data) // 2, len(data) - 20):
        assert pictures.size(data[:kept]) is None, kept


def test_a_preview_inside_a_photo_is_not_the_photo() -> None:
    small = fitz.open(stream=make_pdf())[0].get_pixmap(dpi=20).tobytes("jpeg")
    preview = b"Exif\0\0" + small
    whole = picture("jpeg")
    part = b"\xff\xe1" + (len(preview) + 2).to_bytes(2) + preview
    photo = whole[:2] + part + whole[2:]
    assert pictures.size(photo) == pictures.size(whole)
    assert pictures.size(photo[: len(part) + 500]) is None  # only the preview is complete


def test_anything_else_has_no_size() -> None:
    assert pictures.size(b"%PDF-1.7") is None
    assert pictures.media_type(b"GIF89a") is None
