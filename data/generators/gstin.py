"""GSTIN check digit (mod 36)."""

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def check_digit(first_14: str) -> str:
    """The 15th character of a GSTIN, from its first 14."""
    if len(first_14) != 14:
        raise ValueError("expected 14 characters")
    total = 0
    for position, char in enumerate(first_14):
        product = ALPHABET.index(char) * (1 + position % 2)
        total += product // 36 + product % 36
    return ALPHABET[-total % 36]


def make_gstin(state_code: str, pan: str) -> str:
    first_14 = f"{state_code}{pan}1Z"
    return first_14 + check_digit(first_14)
