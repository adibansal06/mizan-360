"""Password hashing and keyed hashes."""

import hashlib
import hmac
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

_hasher = PasswordHasher()  # argon2id


def hash_password(password: str) -> str:
    return _hasher.hash(password)


@lru_cache
def _dummy_hash() -> str:
    return _hasher.hash("no user has this password")


def verify_password(password: str, password_hash: str | None) -> bool:
    """Pass None for an unknown user: the work is the same, so timing doesn't reveal who exists."""
    try:
        _hasher.verify(password_hash or _dummy_hash(), password)
    except VerifyMismatchError:
        return False
    return password_hash is not None


def keyed_hash(secret_key: str, purpose: str, value: str) -> str:
    """A one-way fingerprint that can't be recomputed without the app's secret key."""
    return hmac.new(secret_key.encode(), f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()
