"""Opens PDFs and photos, always in a separate process with a time limit.

Files come from strangers, and PyMuPDF is C code: a hostile file can crash it, hang it or use up
the memory. It also stops every other Python thread while it works, and isn't safe to use from
several threads, so running it inside the API would hold up other requests.

The process gets the file on standard input and none of our settings or secrets.

A page without text of its own is a scan. Tesseract, which PyMuPDF has built in, reads its picture
(OCR). That text can be wrong, so it only ever serves to check what the AI read (ADR-005). A page
that gives no text that way may have been scanned sideways, so it is also tried turned.
"""

import base64
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from mizan import pictures

MAX_PAGES = 20
DPI = 150
MAX_PIXELS = 5_000_000  # A4 at 150 DPI is 2.2 million; a page can claim to be 5 metres wide
MAX_PHOTO_PIXELS = 51_000_000  # a phone's 50 megapixels. It needs 470 MB (28 Dec)
MAX_TEXT = 1_000_000  # characters in one document; a small file can unpack to gigabytes
MAX_WORDS = 100_000  # a full page of small print has about 1,000
# For the separate process (Linux only). Normal files need about 155 MB, and the server has 1.8 GB
# to share between the API, the worker and Postgres.
MAX_MEMORY = 512 * 1024**2
OPEN_SECONDS = 30
RENDER_SECONDS = 10
OCR_DPI = 300
MAX_OCR_PIXELS = 9_000_000  # A4 at 300 DPI is 8.7 million
# For one page, with every turn that is tried. One try takes 1 to 2 seconds; on a page full of noise
# it can take a minute.
OCR_SECONDS = 30
TESSDATA = Path(__file__).with_name("tessdata")
JPEG_QUALITY = 85  # for pictures of scans: as a PNG, a page with noise has about 5 MB


MIN_LETTERS = 50  # on one page. A scanner app's stamp has fewer; a real document has hundreds


def has_usable_text(pages: Sequence[str]) -> bool:
    """False for scans, and for fonts that don't turn into letters."""
    for page in pages:
        characters = "".join(page.split())
        readable = sum(c.isalnum() for c in characters)
        if readable >= MIN_LETTERS and readable * 2 >= len(characters):
            return True
    return False


# Words of four letters or more that business documents print.
_COMMON_WORDS = frozenset(
    """
    account address amount authorised bank batch billed buyer cgst charges code contact currency
    customer date delivery description discount dispatch document email freight from goods gstin
    igst india invoice item items limited material note number office order ordered original page
    payable payment phone place plot price private product purchase quantity rate receipt received
    reference rejected accepted remarks sector sgst ship signature state subtotal supplier supply
    taxable terms that this total unit value vehicle vendor warehouse with your
    """.split()
)
# Different ones on a page. D01-D20 have 15 or more on every page, 21 or more as a tilted or grey
# scan, and none when the page is turned. A page of noise had 4 (28 Dec).
MIN_COMMON_WORDS = 8


def _common_words(text: str) -> int:
    return len(_COMMON_WORDS.intersection(re.findall(r"[a-z]+", text.lower())))


def reads_like_a_document(text: str) -> bool:
    """OCR also makes letters of a turned page or of noise, hundreds of them. They aren't words."""
    return _common_words(text) >= MIN_COMMON_WORDS


def _is_clear(text: str) -> bool:
    """What OCR saw on a page, whichever way it was turned."""
    return has_usable_text([text]) and reads_like_a_document(text)


class OcrFailed(Exception):
    """Reading a scanned page took too long, or crashed."""


class UnreadablePdf(Exception):
    """The file can't be used. The code is `password_protected`, `too_many_pages`,
    `too_many_pixels` or `damaged_file`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PageText:
    text: str  # in reading order, with the cells of a table row on one line
    # (x0, y0, x1, y1, word) in the order of the file, which keeps a wrapped cell together. The
    # positions are parts of the width and height of the page as it is shown, from the top left.
    words: list[tuple[float, float, float, float, str]]
    source: Literal["file", "ocr"] = "file"
    # Degrees clockwise that Mizan turned the page to read it. The words' positions, and the
    # picture made with the same number, are those of the turned page.
    turned: int = 0


@dataclass(frozen=True)
class Line:
    """A printed line, with what its look says about it. Only for documents with their own text."""

    page_no: int
    paragraph: int  # lines of one paragraph share it
    text: str
    size: float
    bold: bool
    top: float  # parts of the height of the page
    bottom: float


def count_pages(data: bytes) -> int:
    """Also checks that every page can be opened."""
    pages: int = _run(data, "count", OPEN_SECONDS)
    return pages


def read_pages(data: bytes) -> list[PageText]:
    pages = _run(data, "texts", OPEN_SECONDS)
    return [PageText(page["text"], [tuple(word) for word in page["words"]]) for page in pages]


def read_lines(data: bytes) -> list[Line]:
    return [Line(**line) for line in _run(data, "lines", OPEN_SECONDS)]


def read_scan(data: bytes, page_no: int) -> PageText | None:
    """The text that OCR sees on one page, turned if that is needed. None: too unclear to read.

    If time or memory runs out during the turns, what was seen until then counts: an unclear page
    is unclear, and trying it again wouldn't help.
    """
    _, said = _start(data, "ocr", OCR_SECONDS, str(page_no))
    answers = [json.loads(line) for line in said.split(b"\n")[:-1]]  # the last may be cut off
    tries = [answer["result"] for answer in answers if "result" in answer]
    if not tries:  # the file was opened before, so this is about the OCR
        raise OcrFailed
    best = max(tries, key=lambda page: (_is_clear(page["text"]), _common_words(page["text"])))
    if not _is_clear(best["text"]):
        return None
    words = [tuple(word) for word in best["words"]]
    return PageText(best["text"], words, source="ocr", turned=best["turned"])


def page_image(
    data: bytes, page_no: int, kind: Literal["png", "jpeg"] = "png", turned: int = 0
) -> bytes:
    """One page at a time, so that 20 large pictures are never in memory together. `turned`: as in
    PageText."""
    return base64.b64decode(_run(data, "image", RENDER_SECONDS, str(page_no), kind, str(turned)))


def _run(data: bytes, action: str, seconds: int, *args: str) -> Any:
    code, said = _start(data, action, seconds, *args)
    if code != 0:  # it took too long, crashed, or was killed for using too much memory
        raise UnreadablePdf("damaged_file")
    answer = json.loads(said)
    if "error" in answer:
        raise UnreadablePdf(answer["error"])
    return answer["result"]


def _start(data: bytes, action: str, seconds: int, *args: str) -> tuple[int | None, bytes]:
    """How the process ended (None: it took too long) and what it said until then."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [sys.executable, "-m", "mizan.pdf", action, *args],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # its messages can quote the document
            timeout=seconds,
            env={name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ},
        )
    except subprocess.TimeoutExpired as exc:
        return None, exc.output or b""
    if done.returncode == 1:  # an exception outside _answers(): our fault, not the file's
        raise RuntimeError("The PDF reader could not run")
    return done.returncode, done.stdout


# ---- Inside the separate process ----


def _open(pymupdf: Any, data: bytes) -> Any:
    if kind := pictures.media_type(data):
        return _open_photo(pymupdf, data, kind)
    document = pymupdf.open(stream=data, filetype="pdf")
    if document.needs_pass:
        raise UnreadablePdf("password_protected")
    if document.page_count > MAX_PAGES:
        raise UnreadablePdf("too_many_pages")
    # PyMuPDF repairs a file that was cut off and opens it with content missing. A complete file
    # ends with this marker; other faults it repairs are common and harmless.
    cut_off = document.is_repaired and b"%%EOF" not in data.rstrip(b"\0\t\n\r ")[-1024:]
    if document.page_count == 0 or cut_off:
        raise UnreadablePdf("damaged_file")
    return document


def _open_photo(pymupdf: Any, data: bytes, kind: pictures.MediaType) -> Any:
    """A document of one page, turned as the phone noted in the file (EXIF)."""
    size = pictures.size(data)  # before anything is unpacked
    if size is None:
        raise UnreadablePdf("damaged_file")
    if size[0] * size[1] > MAX_PHOTO_PIXELS:
        raise UnreadablePdf("too_many_pixels")
    return pymupdf.open(stream=data, filetype=kind.removeprefix("image/"))


def _dpi(page: Any, wanted: int, most_pixels: int) -> float:
    inches = (page.rect.width / 72) * (page.rect.height / 72)
    return min(wanted, math.sqrt(most_pixels / inches) * 0.99)  # 0.99: sizes are rounded up


def _redrawn(pymupdf: Any, document: Any, page_no: int, turned: int) -> Any:
    """The page as it is shown, turned further, on a new page that has no note to turn it. With
    such a note, PyMuPDF puts the words in the order of the page as it lies in the file."""
    if document.is_pdf:
        alone = pymupdf.open()
        alone.insert_pdf(document, from_page=page_no - 1, to_page=page_no - 1)
    else:  # a photo, which has one page
        alone = pymupdf.open("pdf", document.convert_to_pdf())
    alone[0].set_rotation((alone[0].rotation + turned) % 360)
    return pymupdf.open("pdf", alone.convert_to_pdf())[0]


def _image(pymupdf: Any, page: Any, kind: str) -> str:
    dpi = _dpi(page, DPI, MAX_PIXELS)
    picture = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
    return base64.b64encode(picture.tobytes(kind, jpg_quality=JPEG_QUALITY)).decode()


def _ocr(pymupdf: Any, page: Any) -> dict[str, Any]:
    dpi = max(1, int(_dpi(page, OCR_DPI, MAX_OCR_PIXELS)))
    seen = page.get_textpage_ocr(language="eng", dpi=dpi, full=True, tessdata=str(TESSDATA))
    text = _clean(page.get_text("text", textpage=seen, sort=True))
    words = _words(pymupdf, page, seen)
    if len(text) > MAX_TEXT or len(words) > MAX_WORDS:
        raise UnreadablePdf("damaged_file")
    return {"text": text, "words": words}


def _tries(pymupdf: Any, document: Any, page_no: int) -> Iterator[dict[str, Any]]:
    """As it is shown, and only if that is unclear, turned each other way."""
    page = document[page_no - 1]
    if page.rotation:
        page = _redrawn(pymupdf, document, page_no, 0)
    seen = _ocr(pymupdf, page)
    yield {**seen, "turned": 0}
    if _is_clear(seen["text"]):
        return
    for turned in (90, 180, 270):
        yield {**_ocr(pymupdf, _redrawn(pymupdf, document, page_no, turned)), "turned": turned}


def _clean(text: str) -> str:
    """Postgres can't store NUL, nor half of a character pair."""
    return text.replace("\0", "").encode("utf-8", "replace").decode()


def _words(
    pymupdf: Any, page: Any, seen: Any = None
) -> list[tuple[float, float, float, float, str]]:
    """`seen`: what OCR saw. Otherwise the page's own text."""
    words = []
    for x0, y0, x1, y1, word, *_ in page.get_text("words", textpage=seen):
        shown = pymupdf.Rect(x0, y0, x1, y1) * page.rotation_matrix
        across, down = page.rect.width, page.rect.height
        box = (shown.x0 / across, shown.y0 / down, shown.x1 / across, shown.y1 / down)
        a, b, c, d = (round(part, 5) for part in box)
        words.append((a, b, c, d, _clean(word)))
    return words


def _texts(pymupdf: Any, document: Any) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    letters = words = 0
    for page in document:
        text = _clean(page.get_text("text", sort=True))
        letters += len(text)
        if letters > MAX_TEXT:
            raise UnreadablePdf("damaged_file")
        pages.append({"text": text, "words": _words(pymupdf, page)})
        words += len(pages[-1]["words"])
        if words > MAX_WORDS:
            raise UnreadablePdf("damaged_file")
    return pages


_BOLD = 16  # PyMuPDF's flag


def _lines(document: Any) -> list[dict[str, Any]]:
    """From top to bottom, whatever the order in the file."""
    found: list[dict[str, Any]] = []
    letters = 0
    for page_no, page in enumerate(document, start=1):
        blocks = page.get_text("dict", sort=True)["blocks"]
        for paragraph, block in enumerate(blocks):
            for line in block.get("lines", ()):
                text = " ".join(_clean("".join(span["text"] for span in line["spans"])).split())
                letters += len(text)
                if letters > MAX_TEXT:
                    raise UnreadablePdf("damaged_file")
                if not text:
                    continue
                widest = max(line["spans"], key=lambda span: len(span["text"]))
                found.append(
                    {
                        "page_no": page_no,
                        "paragraph": paragraph,
                        "text": text,
                        "size": round(widest["size"], 1),
                        "bold": bool(widest["flags"] & _BOLD) or "Bold" in widest["font"],
                        "top": round(line["bbox"][1] / page.rect.height, 5),
                        "bottom": round(line["bbox"][3] / page.rect.height, 5),
                    }
                )
    return found


def _answers(pymupdf: Any, data: bytes, action: str, args: list[str]) -> Iterator[dict[str, Any]]:
    """One, except for `ocr`: one for each try, so that a later one that hangs loses nothing."""
    try:
        document = _open(pymupdf, data)
        if action == "image":
            page_no, turned = int(args[0]), int(args[2])
            page = document[page_no - 1]
            if turned:
                page = _redrawn(pymupdf, document, page_no, turned)
            yield {"result": _image(pymupdf, page, args[1])}
        elif action == "ocr":
            for seen in _tries(pymupdf, document, int(args[0])):
                yield {"result": seen}
        elif action == "lines":
            yield {"result": _lines(document)}
        else:
            if action == "count" and pictures.media_type(data):
                _image(pymupdf, document[0], "jpeg")  # can it be unpacked at all?
            texts = _texts(pymupdf, document)  # opens every page
            yield {"result": texts if action == "texts" else len(texts)}
    except UnreadablePdf as exc:
        yield {"error": exc.code}
    except Exception:  # PyMuPDF raises many kinds
        yield {"error": "damaged_file"}


def _limit_memory() -> None:
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))


def _main() -> None:
    _limit_memory()
    import pymupdf

    try:
        for answer in _answers(pymupdf, sys.stdin.buffer.read(), sys.argv[1], sys.argv[2:]):
            sys.stdout.write(json.dumps(answer) + "\n")
            sys.stdout.flush()
    except MemoryError:  # the file's fault. Python's own exit code, 1, would mean ours
        raise SystemExit(3) from None


if __name__ == "__main__":
    _main()
