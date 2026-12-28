"""Draws the practice scans S01 to S08 into eval/datasets/practice/scans/, from documents of
D01-D20. Their answer files are those of the originals. Touches no other dataset.

From data/: uv run --project ../backend python -m generators.scans

They are practice, for seeing how scans are read. Never count them as Mizan's accuracy.
"""

import hashlib
import io
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageChops, ImageEnhance, ImageFilter

from .build import Json, write_json

DATASETS = Path(__file__).resolve().parents[2] / "eval" / "datasets"
SCANS = DATASETS / "practice" / "scans"
SEED = 20261228
DPI = 200
EXIF_ORIENTATION, SHOW_TURNED_RIGHT = 0x0112, 6

Picture = Image.Image
fitz: Any = pymupdf  # it has no type information


@dataclass(frozen=True)
class Scan:
    id: str
    source: str  # the document it is made from
    how: str
    spoil: Callable[[Picture], Picture]
    quality: int = 80
    is_photo: bool = False  # a JPG as a phone saves it, instead of a PDF


def _blurred(picture: Picture) -> Picture:
    return picture.filter(ImageFilter.GaussianBlur(0.8))


def _tilted(picture: Picture) -> Picture:
    return picture.rotate(2, Image.Resampling.BICUBIC, fillcolor="white")


def _noise(size: tuple[int, int], strength: int) -> Picture:
    """Grey grains around 128. The bytes come from a hash, so they are the same everywhere."""
    count = size[0] * size[1]
    grains = hashlib.shake_256(str(SEED).encode()).digest(count)
    return Image.frombytes("L", size, grains).point(
        [128 + (value - 128) * strength // 128 for value in range(256)]
    )


def _grey_and_noisy(picture: Picture) -> Picture:
    pale = ImageEnhance.Contrast(picture.convert("L")).enhance(0.45)
    return ImageChops.add(pale, _noise(pale.size, 28), offset=-128)


def _turned(picture: Picture) -> Picture:
    return picture.transpose(Image.Transpose.ROTATE_90)


def _photographed(picture: Picture) -> Picture:
    """Held a little askew, on a dark table, with light from the left."""
    wide, high = picture.size
    room = 90
    table = Image.new("RGB", (wide + 2 * room, high + 2 * room), (92, 74, 58))
    table.paste(picture, (room, room))
    size = table.size
    askew = table.transform(
        size, Image.Transform.QUAD,
        (25, 10, 0, size[1] - 5, size[0] - 30, size[1] - 40, size[0] - 5, 35),
        Image.Resampling.BICUBIC,
    )  # fmt: skip
    light = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90).resize(size)
    shade = light.point([200 + value * 55 // 255 for value in range(256)]).convert("RGB")
    return ImageChops.multiply(askew, shade).filter(ImageFilter.GaussianBlur(0.6))


PRACTICE_SCANS = (
    Scan("S01", "D04/invoice", "light blur", _blurred),
    Scan("S02", "D01/invoice", "JPEG marks", lambda picture: picture, quality=22),
    Scan("S03", "D05/invoice", "tilted by 2 degrees", _tilted),
    Scan("S04", "D13/grn-1", "low contrast and noise", _grey_and_noisy, quality=70),
    Scan("S05", "D04/po", "light blur and JPEG marks", _blurred, quality=35),
    Scan("S06", "D06/invoice", "turned by 90 degrees", _turned),
    Scan("S07", "D03/invoice", "phone photo", _photographed, is_photo=True),
    Scan("S08", "D02/invoice", "two pages, tilted and blurred", lambda p: _tilted(_blurred(p))),
)


def _jpeg(picture: Picture, quality: int, **more: Any) -> bytes:
    saved = io.BytesIO()
    picture.save(saved, "JPEG", quality=quality, **more)
    return saved.getvalue()


def _pages(source: str) -> list[Picture]:
    document = fitz.open(DATASETS / "ap_cases" / f"{source}.pdf")
    found = []
    for page in document:
        drawn = page.get_pixmap(dpi=DPI, alpha=False)
        found.append(Image.frombytes("RGB", (drawn.width, drawn.height), drawn.samples))
    return found


def _photo(scan: Scan) -> bytes:
    """Saved sideways with a note to turn it, as phones do."""
    [page] = _pages(scan.source)
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = SHOW_TURNED_RIGHT
    sideways = scan.spoil(page).transpose(Image.Transpose.ROTATE_90)
    return _jpeg(sideways, scan.quality, exif=exif)


def _pdf(scan: Scan) -> bytes:
    document = fitz.open()
    for page in _pages(scan.source):
        picture = scan.spoil(page)
        size = [side * 72 / DPI for side in picture.size]
        document.new_page(width=size[0], height=size[1]).insert_image(
            (0, 0, *size), stream=_jpeg(picture, scan.quality)
        )
    document.set_metadata({})
    data: bytes = document.tobytes(no_new_id=True, deflate=True)
    return data


def build_scans(root: Path) -> None:
    cases: list[Json] = []
    for scan in PRACTICE_SCANS:
        folder = root / scan.id
        folder.mkdir(parents=True, exist_ok=True)
        name = scan.source.split("/")[1]
        file, data = (f"{name}.jpg", _photo(scan)) if scan.is_photo else (f"{name}.pdf", _pdf(scan))
        (folder / file).write_bytes(data)
        truth = DATASETS / "ap_cases" / f"{scan.source}.gold.json"
        shutil.copyfile(truth, folder / truth.name)
        files = [
            {"name": each, "sha256": hashlib.sha256((folder / each).read_bytes()).hexdigest()}
            for each in (file, truth.name)
        ]
        cases.append(
            {"id": scan.id, "split": "practice-scans", "tier": "synthetic",
             "made_from": scan.source, "how": scan.how, "files": files}
        )  # fmt: skip
    write_json(root / "manifest.json", {"cases": cases})


if __name__ == "__main__":
    if SCANS.exists():
        shutil.rmtree(SCANS)
    build_scans(SCANS)
    print(f"Wrote {SCANS}")
