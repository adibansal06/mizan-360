"""When two invoice numbers are the same, and when they are similar (policy, section 3)."""

import re


def normalised(number: str) -> str:
    """Without case, spaces and punctuation. Leading zeros count."""
    return "".join(char for char in number.casefold() if char.isalnum())


def _without_leading_zeros(number: str) -> str:
    """Of each run of digits, before the punctuation goes: 2026/007 is 2026/7."""
    return normalised(re.sub(r"(?<!\d)0+(?=\d)", "", number))


def is_similar(a: str, b: str) -> bool:
    ours, theirs = normalised(a), normalised(b)
    if not ours or not theirs:
        return False
    return (
        ours == theirs
        or _without_leading_zeros(a) == _without_leading_zeros(b)
        or _is_one_slip(ours, theirs)
    )


def _is_one_slip(a: str, b: str) -> bool:
    """One character added, removed or changed, or two neighbours swapped."""
    if len(a) > len(b):
        a, b = b, a
    if len(b) - len(a) > 1:
        return False
    start = next((n for n, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(a))
    if len(a) < len(b):
        return a[start:] == b[start + 1 :]
    left, right = a[start:], b[start:]
    return left[1:] == right[1:] or (left[:2] == right[:2][::-1] and left[2:] == right[2:])
