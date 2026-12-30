"""The client's connection to Google: who connected it, and tokens to use it with.

The refresh token is stored encrypted. An access token lives only as long as the work that needs
it. Neither ever gets into a log, an error, an audit event or an answer of the API; the one
exception is the token for Google's file picker, which needs it in the browser.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from mizan.db import scope_to_org
from mizan.external import CallFailed, Outcome, call_external
from mizan.google import DRIVE_FILE, Google, Grant
from mizan.jobs import TransientError
from mizan.models import IntegrationCall, OauthCredential, User

# In Google's Testing mode a permission ends after 7 days, and nothing tells us that beforehand.
# GOOGLE_TEST_MODE says whether Mizan's Google Cloud project is in that mode.
LASTS = timedelta(days=7)
WARN_BEFORE = timedelta(days=2)


class NeedsReconnect(Exception):
    """There is no permission that works. Only the admin can give a new one."""


class Calls:
    """Calls Google for one client. Each attempt is recorded in a transaction of its own, so the
    record stays when the work is undone."""

    def __init__(self, engine: Engine, org_id: UUID, google: Google) -> None:
        self.google = google
        self._engine, self._org_id = engine, org_id

    def session(self) -> Session:
        db = Session(self._engine)
        scope_to_org(db, self._org_id)
        return db

    def do[T](self, operation: str, call: Callable[[], T]) -> T:
        def finish(outcome: Outcome[T]) -> None:
            with self.session() as db:
                db.add(
                    IntegrationCall(
                        provider="google", operation=operation, status=outcome.status,
                        latency_ms=outcome.latency_ms,
                        request_id=structlog.contextvars.get_contextvars().get("request_id"),
                    )
                )  # fmt: skip
                db.commit()

        return call_external(
            "google", operation, call, finish=finish, unavailable="google_unavailable",
            fault=self.google.fault,
        )  # fmt: skip


def current(db: Session) -> OauthCredential | None:
    """Null: never connected, or disconnected."""
    return db.scalar(
        select(OauthCredential)
        .where(OauthCredential.status != "disconnected")
        .execution_options(populate_existing=True)
    )


def ends_at(credential: OauthCredential, *, is_test_mode: bool) -> datetime | None:
    """Seven days after the last connection. Null: it doesn't end by itself."""
    return credential.connected_at + LASTS if is_test_mode else None


def save(db: Session, calls: Calls, grant: Grant, user: User) -> None:
    """The new permission replaces the old one. That of another account is withdrawn if Google can
    be reached; with the same account that would withdraw the new one too."""
    old = db.scalar(select(OauthCredential).with_for_update())
    if old and old.account_id != grant.account_id and (token := _token_of(calls.google, old)):
        withdraw(calls, token)
    credential = old or OauthCredential(org_id=user.org_id)
    credential.status = "connected"
    credential.account_id = grant.account_id
    credential.account_email = grant.account_email
    credential.refresh_token_encrypted = calls.google.encrypt(grant.refresh_token)
    credential.connected_by = user.id
    credential.connected_at = credential.updated_at = func.now()
    db.add(credential)
    db.flush()


def _token_of(google: Google, credential: OauthCredential) -> str | None:
    stored = credential.refresh_token_encrypted
    return google.decrypt(stored) if stored and google.is_set_up else None


def withdraw(calls: Calls, token: str) -> bool:
    """For a permission that nobody needs any more, so a failure stops nothing."""
    try:
        calls.do("token.revoke", lambda: calls.google.revoke(token))
    except (CallFailed, TransientError):
        return False
    return True


def disconnect(db: Session, calls: Calls, credential: OauthCredential) -> bool:
    """Withdraws the permission at Google, then forgets the token. False: we can't read the token
    any more, so only ours is gone. If Google is down it raises, and nothing changes: forgetting
    the token would leave a permission that we can no longer withdraw."""
    token = _token_of(calls.google, credential)
    if token:
        try:
            calls.do("token.revoke", lambda: calls.google.revoke(token))
        except CallFailed as exc:
            if exc.kind != "expired":  # it was withdrawn already
                raise
    credential.status, credential.refresh_token_encrypted = "disconnected", None
    credential.updated_at = func.now()
    db.flush()
    return token is not None


def access_token(db: Session, calls: Calls, scope: str = DRIVE_FILE) -> str:
    """Raises NeedsReconnect, and remembers it, also if the caller's work is undone."""
    credential = current(db)
    if credential is None or credential.status != "connected" or not calls.google.is_set_up:
        raise NeedsReconnect
    token = _token_of(calls.google, credential)
    if token:
        try:
            return calls.do("token.refresh", lambda: calls.google.refresh(token, scope))
        except CallFailed as exc:
            if exc.kind != "expired":
                raise
    _remember_the_end(calls, credential)
    raise NeedsReconnect


def _remember_the_end(calls: Calls, credential: OauthCredential) -> None:
    """Only of this permission: the admin may have connected again in the meantime."""
    ended = credential.refresh_token_encrypted
    with calls.session() as db:
        db.execute(
            update(OauthCredential)
            .where(
                OauthCredential.id == credential.id,
                OauthCredential.refresh_token_encrypted == ended,
            )
            .values(status="needs_reconnect", updated_at=func.now())
        )
        db.commit()


class Access:
    """One piece of work with Google, such as writing one decision to the tracker."""

    def __init__(self, db: Session, calls: Calls) -> None:
        self._db, self._calls = db, calls
        self._token = access_token(db, calls)

    def do[T](self, operation: str, call: Callable[[Google, str], T]) -> T:
        """If Google refuses the token it is renewed, once. Raises NeedsReconnect after that."""
        google = self._calls.google
        try:
            return self._calls.do(operation, lambda: call(google, self._token))
        except CallFailed as exc:
            if exc.kind != "not_authorised":
                raise
        self._token = access_token(self._db, self._calls)
        try:
            return self._calls.do(operation, lambda: call(google, self._token))
        except CallFailed as exc:
            if exc.kind != "not_authorised":
                raise
        if credential := current(self._db):
            _remember_the_end(self._calls, credential)
        raise NeedsReconnect
