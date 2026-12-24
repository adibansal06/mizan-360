"""Login, logout, and the checks that protect every other route.

- The session lives in the database. The browser holds only a random token in an HttpOnly cookie,
  and the database holds only that token's hash.
- CSRF: the browser sends our cookies even when another website triggers the request. So each
  change must also repeat a token in a header, which another website can't read or set.
"""

import hmac
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.orm import Session

from mizan import audit
from mizan.config import Settings
from mizan.db import Db, scope_to_org
from mizan.errors import ApiError, error_responses
from mizan.models import LoginAttempt, User, UserSession
from mizan.policy import Permission, Role, is_allowed
from mizan.security import keyed_hash, verify_password

SESSION_COOKIE = "mizan_session"
CSRF_COOKIE = "mizan_csrf"
CSRF_HEADER = "X-CSRF-Token"
SESSION_LIFETIME = timedelta(hours=12)
ATTEMPT_WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_USER_AND_ADDRESS = 5  # so a stranger's guesses don't lock out the real owner
MAX_FAILURES_PER_ADDRESS = 20
MAX_FAILURES_PER_USER = 50  # ceiling against guessing from many addresses
READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _hash(request: Request, purpose: str, value: str) -> str:
    return keyed_hash(_settings(request).secret_key.get_secret_value(), purpose, value)


# ---- Checks used by other routes ----


def current_user(request: Request, db: Db) -> User:
    """The logged-in user, or 401. For changes, also requires the CSRF token."""
    token = request.cookies.get(SESSION_COOKIE, "")
    user = db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == _hash(request, "session", token),
            UserSession.expires_at > func.now(),
            User.is_active,
        )
    )
    if user is None:
        raise ApiError(401, "not_logged_in", "Please log in")
    scope_to_org(db, user.org_id)
    request.state.org_id = user.org_id  # so that an unexpected error is saved under this client
    if request.method not in READ_ONLY_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), _hash(request, "csrf", token).encode()):
            raise ApiError(403, "csrf_failed", "Security check failed. Reload the page and retry")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def require(permission: Permission) -> Callable[[User], User]:
    """Route dependency: the logged-in user must hold this permission, or 403."""

    def check(user: CurrentUser) -> User:
        if not is_allowed(Role(user.role), permission):
            raise ApiError(403, "forbidden", "Your role doesn't allow this")
        return user

    return check


# ---- Routes ----


class Credentials(BaseModel):
    username: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, to_lower=True, max_length=64, pattern=r"^[A-Za-z0-9._-]+$"
        ),
    ]
    password: str = Field(min_length=1, max_length=200)


class Me(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    display_name: str
    role: Role


def _recent_failures(db: Session, *conditions: ColumnElement[bool]) -> int:
    count = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(*conditions, LoginAttempt.attempted_at > func.now() - ATTEMPT_WINDOW)
    )
    return count or 0


@router.post("/login", responses=error_responses(401, 403, 422, 429))
def login(body: Credentials, request: Request, response: Response, db: Db) -> Me:
    if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
        raise ApiError(403, "csrf_failed", "Log in from the Mizan page")

    user_key = _hash(request, "username", body.username)
    address_key = _hash(request, "address", request.client.host if request.client else "")

    # One attempt at a time per username and per address, so parallel guesses can't slip under a
    # limit. Always locking in this order means two logins can't wait for each other forever.
    for key in (user_key, address_key):
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    db.execute(
        delete(LoginAttempt).where(LoginAttempt.attempted_at < func.now() - timedelta(days=1))
    )
    db.execute(delete(UserSession).where(UserSession.expires_at < func.now()))

    user = db.scalar(select(User).where(User.username == body.username))
    same_user = LoginAttempt.username_key == user_key
    same_address = LoginAttempt.address_key == address_key
    entity_id, org_id = (user.id, user.org_id) if user else (None, None)

    if (
        _recent_failures(db, same_user, same_address) >= MAX_FAILURES_PER_USER_AND_ADDRESS
        or _recent_failures(db, same_address) >= MAX_FAILURES_PER_ADDRESS
        or _recent_failures(db, same_user) >= MAX_FAILURES_PER_USER
    ):
        audit.record(
            db, "auth.login_blocked", entity_type="user", entity_id=entity_id, org_id=org_id
        )
        db.commit()
        raise ApiError(
            429,
            "too_many_attempts",
            "Too many failed logins. Try again in 15 minutes",
            headers={"Retry-After": str(int(ATTEMPT_WINDOW.total_seconds()))},
        )

    password_ok = verify_password(body.password, user.password_hash if user else None)
    if user is None or not password_ok or not user.is_active:
        db.add(LoginAttempt(username_key=user_key, address_key=address_key))
        audit.record(
            db, "auth.login_failed", entity_type="user", entity_id=entity_id, org_id=org_id
        )
        db.commit()
        raise ApiError(401, "invalid_credentials", "Wrong username or password")

    db.execute(delete(LoginAttempt).where(same_user, same_address))
    _delete_session(request, db)  # a new login never reuses an old session
    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=_hash(request, "session", token),
            expires_at=func.now() + SESSION_LIFETIME,
        )
    )
    audit.record(db, "auth.login", entity_type="user", entity_id=user.id, org_id=org_id, actor=user)
    me = Me.model_validate(user)
    db.commit()

    for name, value, http_only in (
        (SESSION_COOKIE, token, True),
        (CSRF_COOKIE, _hash(request, "csrf", token), False),  # the frontend reads this one
    ):
        response.set_cookie(
            name,
            value,
            max_age=int(SESSION_LIFETIME.total_seconds()),
            httponly=http_only,
            secure=_settings(request).app_env == "demo",  # local development is plain http
            samesite="lax",
        )
    return me


@router.post("/logout", status_code=204, responses=error_responses(401, 403))
def logout(request: Request, response: Response, db: Db, user: CurrentUser) -> None:
    _delete_session(request, db)
    audit.record(
        db, "auth.logout", entity_type="user", entity_id=user.id, org_id=user.org_id, actor=user
    )
    db.commit()
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(CSRF_COOKIE)


@router.get("/me", responses=error_responses(401))
def me(user: CurrentUser) -> Me:
    return Me.model_validate(user)


def _delete_session(request: Request, db: Session) -> None:
    token = request.cookies.get(SESSION_COOKIE, "")
    db.execute(
        delete(UserSession).where(UserSession.token_hash == _hash(request, "session", token))
    )
