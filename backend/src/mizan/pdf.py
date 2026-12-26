"""Opens PDFs, always in a separate process with a time limit.

Files come from strangers, and PyMuPDF is C code: a hostile file can crash it, hang it or use up
the memory. It also stops every other Python thread while it works, and isn't safe to use from
several threads, so running it inside the API would hold up other requests.

The process gets the file on standard input and none of our settings or secrets.
"""

import base64
import json
import math
import os
import subprocess
import sys
from typing import Any

MAX_PAGES = 20
DPI = 150
MAX_PIXELS = 5_000_000  # A4 at 150 DPI is 2.2 million; a page can claim to be 5 metres wide
MAX_TEXT = 1_000_000  # characters in one document; a small file can unpack to gigabytes
MAX_MEMORY = 1024**3  # for the separate process (Linux only)
OPEN_SECONDS = 30
RENDER_SECONDS = 10


class UnreadablePdf(Exception):
    """The file can't be used. The code is `password_protected`, `too_many_pages` or
    `damaged_file`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def count_pages(data: bytes) -> int:
    """Also checks that every page can be opened."""
    pages: int = _run(data, "count", OPEN_SECONDS)
    return pages


def page_texts(data: bytes) -> list[str]:
    texts: list[str] = _run(data, "texts", OPEN_SECONDS)
    return texts


def page_image(data: bytes, page_no: int) -> bytes:
    """A PNG. One page at a time, so that 20 large pictures are never in memory together."""
    return base64.b64decode(_run(data, "image", RENDER_SECONDS, str(page_no)))


def _run(data: bytes, action: str, seconds: int, *args: str) -> Any:
    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [sys.executable, "-m", "mizan.pdf", action, *args],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,  # its messages can quote the document
            timeout=seconds,
            env={name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ},
        )
    except subprocess.TimeoutExpired:
        raise UnreadablePdf("damaged_file") from None
    if done.returncode == 1:  # an exception outside _answer(): our fault, not the file's
        raise RuntimeError("The PDF reader could not run")
    if done.returncode != 0:  # it crashed, or was killed for using too much memory
        raise UnreadablePdf("damaged_file")
    answer = json.loads(done.stdout)
    if "error" in answer:
        raise UnreadablePdf(answer["error"])
    return answer["result"]


# ---- Inside the separate process ----


def _open(pymupdf: Any, data: bytes) -> Any:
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


def _image(pymupdf: Any, page: Any) -> str:
    inches = (page.rect.width / 72) * (page.rect.height / 72)
    dpi = min(DPI, math.sqrt(MAX_PIXELS / inches) * 0.99)  # 0.99: sizes are rounded up
    zoom = pymupdf.Matrix(dpi / 72, dpi / 72)
    return base64.b64encode(page.get_pixmap(matrix=zoom, alpha=False).tobytes("png")).decode()


def _texts(document: Any) -> list[str]:
    # sort=True keeps the cells of a table row on one line, as a person would read them.
    texts = [page.get_text("text", sort=True) for page in document]
    if sum(map(len, texts)) > MAX_TEXT:
        raise UnreadablePdf("damaged_file")
    # Postgres can't store NUL, nor half of a character pair.
    return [t.replace("\0", "").encode("utf-8", "replace").decode() for t in texts]


def _answer(pymupdf: Any, data: bytes, action: str, args: list[str]) -> dict[str, Any]:
    try:
        document = _open(pymupdf, data)
        if action == "image":
            return {"result": _image(pymupdf, document[int(args[0]) - 1])}
        texts = _texts(document)  # opens every page
        return {"result": texts if action == "texts" else len(texts)}
    except UnreadablePdf as exc:
        return {"error": exc.code}
    except Exception:  # PyMuPDF raises many kinds
        return {"error": "damaged_file"}


def _main() -> None:
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    import pymupdf

    answer = _answer(pymupdf, sys.stdin.buffer.read(), sys.argv[1], sys.argv[2:])
    sys.stdout.write(json.dumps(answer))


if __name__ == "__main__":
    _main()
