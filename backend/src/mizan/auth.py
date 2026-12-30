"""Login, logout, and the checks that protect every other route.

- A caller is a person (session cookie) or a client app (Authorization header), never both.
- The session lives in the database. The browser holds only a random token in an HttpOnly cookie,
  and the database holds only that token's hash.
- CSRF: the browser sends our cookies even when another website triggers the request. So each
  change must also repeat a token in a header, which another website can't read or set.
"""

import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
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
from mizan.errors import ApiError, FieldProblem, error_responses
from mizan.models import LoginAttempt, User, UserSession
from mizan.policy import CLIENT_APP_PERMISSIONS, Permission, Role, is_allowed
from mizan.security import hash_password, keyed_hash, verify_password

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


def session_hash(request: Request, purpose: str) -> str:
    """Ties something to this login. The session itself can't be found with it."""
    return _hash(request, purpose, request.cookies.get(SESSION_COOKIE, ""))


# ---- Checks used by other routes ----


@dataclass(frozen=True)
class ClientApp:
    """Another program, calling with an API key for one client organisation."""

    id: UUID
    org_id: UUID
    scopes: frozenset[Permission]


@dataclass(frozen=True)
class Principal:
    """Who is calling: exactly one user or one client app."""

    caller: User | ClientApp

    @property
    def org_id(self) -> UUID:
        return self.caller.org_id


def find_client_app(db: Session, key: str) -> ClientApp | None:
    """The app this key belongs to. No key exists until Day 8, so none is accepted."""
    return None


def _app_from_key(db: Session, authorization: str) -> ClientApp:
    scheme, _, key = authorization.partition(" ")
    app = find_client_app(db, key) if scheme.lower() == "bearer" and key else None
    if app is None:
        raise ApiError(401, "invalid_api_key", "The API key isn't valid")
    return app


def _user_from_cookie(request: Request, db: Session) -> User:
    """For changes, also requires the CSRF token."""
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
    if request.method not in READ_ONLY_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), _hash(request, "csrf", token).encode()):
            raise ApiError(403, "csrf_failed", "Security check failed. Reload the page and retry")
    return user


def current_principal(request: Request, db: Db) -> Principal:
    """The caller, or 401. An Authorization header, even an empty one, always means a client app:
    a bad key must never fall back to the cookie."""
    authorization = request.headers.get("Authorization")
    if authorization is not None:
        principal = Principal(_app_from_key(db, authorization))
    else:
        principal = Principal(_user_from_cookie(request, db))
    scope_to_org(db, principal.org_id)
    request.state.org_id = principal.org_id  # an unexpected error is saved under this client
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


def current_user(principal: CurrentPrincipal) -> User:
    """For routes that need a person: a client app gets 403."""
    if not isinstance(principal.caller, User):
        raise _human_required()
    return principal.caller


CurrentUser = Annotated[User, Depends(current_user)]


def _human_required() -> ApiError:
    return ApiError(403, "human_required", "Only a logged-in person can do this")


def require(permission: Permission) -> Callable[[Principal], Principal]:
    """Route dependency: the caller must hold this permission, or 403. A route that also needs to
    know which person is calling must ask for CurrentUser too."""

    def check(principal: CurrentPrincipal) -> Principal:
        caller = principal.caller
        if isinstance(caller, User):
            if not is_allowed(Role(caller.role), permission):
                raise ApiError(403, "forbidden", "Your role doesn't allow this")
        elif permission not in CLIENT_APP_PERMISSIONS:  # whatever its scopes say
            raise _human_required()
        elif permission not in caller.scopes:
            raise ApiError(403, "forbidden", "This API key doesn't allow this")
        return principal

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
    can_change_password: bool = Field(description="False where the accounts are shared.")


def _me(request: Request, user: User) -> Me:
    return Me(
        id=user.id, username=user.username, display_name=user.display_name, role=Role(user.role),
        can_change_password=_settings(request).allow_password_change,
    )  # fmt: skip


def _recent_failures(db: Session, *conditions: ColumnElement[bool]) -> int:
    count = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(*conditions, LoginAttempt.attempted_at > func.now() - ATTEMPT_WINDOW)
    )
    return count or 0


@dataclass(frozen=True)
class _Attempts:
    """The wrong passwords for one username, from one address."""

    user_key: str
    address_key: str

    def are_too_many(self, db: Session) -> bool:
        same_user = LoginAttempt.username_key == self.user_key
        same_address = LoginAttempt.address_key == self.address_key
        return (
            _recent_failures(db, same_user, same_address) >= MAX_FAILURES_PER_USER_AND_ADDRESS
            or _recent_failures(db, same_address) >= MAX_FAILURES_PER_ADDRESS
            or _recent_failures(db, same_user) >= MAX_FAILURES_PER_USER
        )

    def add_failure(self, db: Session) -> None:
        db.add(LoginAttempt(username_key=self.user_key, address_key=self.address_key))

    def forget(self, db: Session) -> None:
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.username_key == self.user_key,
                LoginAttempt.address_key == self.address_key,
            )
        )


def _lock_attempts(request: Request, db: Session, username: str) -> _Attempts:
    """One attempt at a time per username and per address, so parallel guesses can't slip under a
    limit. Always locking in this order means two of them can't wait for each other forever."""
    user_key = _hash(request, "username", username)
    address_key = _hash(request, "address", request.client.host if request.client else "")
    for key in (user_key, address_key):
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    return _Attempts(user_key, address_key)


def _too_many() -> ApiError:
    return ApiError(
        429,
        "too_many_attempts",
        "Too many failed logins. Try again in 15 minutes",
        headers={"Retry-After": str(int(ATTEMPT_WINDOW.total_seconds()))},
    )


@router.post("/login", responses=error_responses(401, 403, 422, 429))
def login(body: Credentials, request: Request, response: Response, db: Db) -> Me:
    if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
        raise ApiError(403, "csrf_failed", "Log in from the Mizan page")

    attempts = _lock_attempts(request, db, body.username)
    db.execute(
        delete(LoginAttempt).where(LoginAttempt.attempted_at < func.now() - timedelta(days=1))
    )
    db.execute(delete(UserSession).where(UserSession.expires_at < func.now()))

    user = db.scalar(select(User).where(User.username == body.username))
    entity_id, org_id = (user.id, user.org_id) if user else (None, None)

    if attempts.are_too_many(db):
        audit.record(
            db, "auth.login_blocked", entity_type="user", entity_id=entity_id, org_id=org_id
        )
        db.commit()
        raise _too_many()

    password_ok = verify_password(body.password, user.password_hash if user else None)
    if user is None or not password_ok or not user.is_active:
        attempts.add_failure(db)
        audit.record(
            db, "auth.login_failed", entity_type="user", entity_id=entity_id, org_id=org_id
        )
        db.commit()
        raise ApiError(401, "invalid_credentials", "Wrong username or password")

    attempts.forget(db)
    _delete_session(request, db)  # a new login never reuses an old session
    token = _start_session(request, db, user)
    audit.record(db, "auth.login", entity_type="user", entity_id=user.id, org_id=org_id, actor=user)
    me = _me(request, user)
    db.commit()
    _set_cookies(request, response, token)
    return me


def _start_session(request: Request, db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=_hash(request, "session", token),
            expires_at=func.now() + SESSION_LIFETIME,
        )
    )
    return token


def _set_cookies(request: Request, response: Response, token: str) -> None:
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


@router.post("/logout", status_code=204, responses=error_responses(401, 403))
def logout(request: Request, response: Response, db: Db, user: CurrentUser) -> None:
    _delete_session(request, db)
    audit.record(
        db, "auth.logout", entity_type="user", entity_id=user.id, org_id=user.org_id, actor=user
    )
    db.commit()
    response.delete_cookie(SESSION_COOKIE)
    response.delete_cookie(CSRF_COOKIE)


@router.get("/me", responses=error_responses(401, 403))
def me(request: Request, user: CurrentUser) -> Me:
    return _me(request, user)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(
        min_length=12,
        max_length=200,
        description="Saved exactly as sent. Neither the present one nor the username.",
    )


@router.post(
    "/password",
    summary="Change your own password",
    responses=error_responses(401, 403, 422, 429),
)
def change_password(
    body: PasswordIn, request: Request, response: Response, db: Db, user: CurrentUser
) -> Me:
    """Only a logged-in person. This session goes on with new cookies, and every other session of
    this person ends. Wrong present passwords count towards the limits of the login.

    403: `wrong_password` · `shared_account` (a public demo, where it can't be changed). 422
    `invalid_password`: `same_as_now` or `is_the_username`.
    """
    if not _settings(request).allow_password_change:
        raise ApiError(
            403, "shared_account",
            "These demo accounts are shared, so their password can't be changed here.",
        )  # fmt: skip
    attempts = _lock_attempts(request, db, user.username)
    _user_from_cookie(request, db)  # another change may have ended this session while we waited
    db.refresh(user)

    def note(action: str) -> None:  # never what was typed, and not how long it is either
        audit.record(
            db, action, entity_type="user", entity_id=user.id, org_id=user.org_id, actor=user
        )

    if attempts.are_too_many(db):
        note("auth.password_change_blocked")
        db.commit()
        raise _too_many()
    if not verify_password(body.current_password, user.password_hash):
        attempts.add_failure(db)
        note("auth.password_change_failed")
        db.commit()
        raise ApiError(403, "wrong_password", "The present password isn't right")
    problem = (
        "same_as_now" if body.new_password == body.current_password
        else "is_the_username" if body.new_password.casefold() == user.username.casefold()
        else None
    )  # fmt: skip
    if problem:
        details = [FieldProblem(field="new_password", problem=problem)]
        raise ApiError(422, "invalid_password", "Choose another new password", None, details)

    attempts.forget(db)
    user.password_hash = hash_password(body.new_password)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))  # this one too
    token = _start_session(request, db, user)
    note("auth.password_changed")
    shown = _me(request, user)
    db.commit()
    _set_cookies(request, response, token)
    return shown


def _delete_session(request: Request, db: Session) -> None:
    token = request.cookies.get(SESSION_COOKIE, "")
    db.execute(
        delete(UserSession).where(UserSession.token_hash == _hash(request, "session", token))
    )
