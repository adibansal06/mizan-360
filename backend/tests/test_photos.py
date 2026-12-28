"""A photo of a document is a scan of one page. The file is kept as it was."""

from functools import lru_cache

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from mizan import documents, pdf, pictures
from mizan.pdf import UnreadablePdf
from tests.ai import make_ai, perfect
from tests.gold import pdf_bytes
from tests.pdfs import huge_png, photo
from tests.test_document_jobs import state
from tests.test_documents import URL, clerk, error_code, upload  # noqa: F401 - clerk is a fixture
from tests.test_ingest import add_upload, code_of, saved_pages
from tests.test_reading import work
from tests.test_scans import D04, assert_same_places

pytestmark = pytest.mark.usefixtures("users")


@lru_cache
def taken(kind: str = "jpeg", sideways: bool = False) -> bytes:
    return photo(pdf_bytes(D04), kind, sideways=sideways)


@pytest.mark.parametrize("kind", ["jpeg", "png"])
def test_a_photo_is_one_page_without_text(kind: str) -> None:
    assert pdf.count_pages(taken(kind)) == 1
    [page] = pdf.read_pages(taken(kind))
    assert page.text.strip() == "" and page.source == "file"


def test_a_photo_is_turned_as_the_phone_says() -> None:
    data = taken(sideways=True)
    page = pdf.read_scan(data, 1)
    assert page is not None
    assert_same_places(page)
    shown = pictures.size(pdf.page_image(data, 1, "jpeg"))
    assert shown is not None and shown[1] > shown[0]  # upright, for the screen and the AI


def test_a_photo_is_read_like_a_scan(queue: Engine) -> None:
    document = add_upload(queue, taken(sideways=True))
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, document) == ("needs_review", None)
    [page] = saved_pages(queue)
    assert page.text_source == "ocr" and "UB-7724" in page.text


def test_a_picture_that_unpacks_too_large_is_never_unpacked() -> None:
    small_file = huge_png()
    assert len(small_file) < 1024**2
    assert code_of(lambda: pdf.count_pages(small_file)) == "too_many_pixels"


def test_the_limit_on_pixels(monkeypatch: pytest.MonkeyPatch) -> None:
    allows = 8160 * 6144  # a phone's 50 megapixels
    assert allows <= pdf.MAX_PHOTO_PIXELS < 1.1 * allows


@pytest.mark.parametrize("kind", ["jpeg", "png"])
@pytest.mark.parametrize("kept", [0.001, 0.3, 0.9])
def test_a_photo_that_was_cut_off_is_damaged(kind: str, kept: float) -> None:
    cut = taken(kind)[: int(len(taken(kind)) * kept)]
    with pytest.raises(UnreadablePdf) as refused:
        pdf.count_pages(cut)
    assert refused.value.code == "damaged_file"


@pytest.mark.parametrize(("kind", "name"), [("jpeg", "image/jpeg"), ("png", "image/png")])
def test_the_original_photo_is_kept(
    clerk: TestClient,  # noqa: F811
    kind: str,
    name: str,
) -> None:
    response = upload(clerk, taken(kind), name="bill")
    assert response.status_code == 202
    document = response.json()["document"]
    assert document["page_count"] == 1
    file = clerk.get(f"{URL}/{document['id']}/file")
    assert (file.content, file.headers["content-type"]) == (taken(kind), name)


def test_the_picture_of_a_scanned_page_says_what_it_is(
    app: FastAPI,
    clerk: TestClient,  # noqa: F811
) -> None:
    document = upload(clerk, taken()).json()["document"]["id"]
    work(app.state.engine, make_ai(perfect(D04))[0])
    image = clerk.get(f"{URL}/{document}/pages/1/image")
    assert image.headers["content-type"] == "image/jpeg"
    assert image.content.startswith(b"\xff\xd8\xff")
    assert clerk.get(f"{URL}/{document}").json()["scanned_pages"] == [1]


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"\x00\xd8\xff" + taken()[3:], 415, "unsupported_file"),
        (b"GIF89a" + bytes(100), 415, "unsupported_file"),
        (huge_png(), 422, "too_many_pixels"),
        (b"\xff\xd8\xff\xe0" + b"0" * 100, 422, "damaged_file"),
    ],
    ids=["wrong first byte", "gif", "too many pixels", "only the start of a jpg"],
)
def test_refused_photos(
    clerk: TestClient,  # noqa: F811
    data: bytes,
    status: int,
    code: str,
) -> None:
    response = upload(clerk, data, name="photo.jpg")  # the name proves nothing
    assert (response.status_code, error_code(response)) == (status, code)


@pytest.mark.parametrize(
    ("name", "kind", "kept"),
    [
        ("bill.jpg", "image/jpeg", "bill.jpg"),
        ("bill.JPEG", "image/jpeg", "bill.JPEG"),
        ("bill.pdf", "image/jpeg", "bill.pdf.jpg"),  # or the download wouldn't open
        ("bill.png", None, "bill.png.pdf"),
        ("bill", "image/png", "bill"),
        ("", "image/png", "document.png"),
        (".jpg", "image/jpeg", "document.jpg"),
    ],
)
def test_the_name_fits_what_the_file_is(name: str, kind: str | None, kept: str) -> None:
    assert documents.label(name, kind) == kept
