"""What the first bytes of a JPG or PNG say about it, without unpacking it."""

from typing import Literal

MediaType = Literal["image/png", "image/jpeg"]

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"


def media_type(data: bytes) -> MediaType | None:
    if data.startswith(_PNG):
        return "image/png"
    return "image/jpeg" if data.startswith(_JPEG) else None


def size(data: bytes) -> tuple[int, int] | None:
    """Width and height in pixels, or None if the file doesn't say or was cut off."""
    kind = media_type(data)
    if kind == "image/png":
        whole = data[12:16] == b"IHDR" and b"IEND" in data[24:]
        found = int.from_bytes(data[16:20]), int.from_bytes(data[20:24])
    elif kind == "image/jpeg":
        found, whole = _jpeg(data)
    else:
        return None
    return found if whole and min(found) > 0 else None


def _jpeg(data: bytes) -> tuple[tuple[int, int], bool]:
    """Walks over the parts before the picture itself. Each begins with FF, its kind and its
    length. A small preview inside one of them has a size and an end of its own, and is skipped."""
    found, at = (0, 0), 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        kind = data[at + 1]
        if kind == 0xFF:  # filler
            at += 1
            continue
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            found = int.from_bytes(data[at + 7 : at + 9]), int.from_bytes(data[at + 5 : at + 7])
        if kind == 0xDA:  # the picture. FF D9 in it can only mean its end
            return found, b"\xff\xd9" in data[at:]
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
    return found, False
