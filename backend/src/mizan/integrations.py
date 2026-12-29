"""The Integrations page: the connection to Google. Only for the admin."""

import base64
import hashlib
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_

from mizan import audit, google_connection
from mizan.auth import CurrentUser, Principal, require, session_hash
from mizan.db import Db
from mizan.errors import ApiError, error_responses
from mizan.external import CallFailed
from mizan.google import Google
from mizan.google_connection import Calls, NeedsReconnect
from mizan.jobs import TransientError
from mizan.models import OauthState, User
from mizan.policy import Permission
from mizan.security import keyed_hash

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])

STATE_LASTS = timedelta(minutes=10)

Admin = Annotated[Principal, Depends(require(Permission.CONNECT_GOOGLE))]


def _calls(request: Request, principal: Admin) -> Calls:
    google: Google = request.app.state.google
    return Calls(request.app.state.engine, principal.org_id, google)


Caller = Annotated[Calls, Depends(_calls)]


def not_set_up() -> ApiError:
    return ApiError(
        409, "google_not_set_up",
        "Google isn't set up on this server yet. The Integrations page names what is missing",
    )  # fmt: skip


_REFUSED = {
    "no_access": (
        "tracker_unreachable",
        "Google doesn't let Mizan open this spreadsheet. Choose it again",
    ),
    "api_disabled": (
        "google_api_disabled",
        "The Google Sheets API isn't turned on in Mizan's Google Cloud project",
    ),
    "bad_client": (
        "google_client_refused",
        "Google refused Mizan's own client ID or secret. Check the server's settings",
    ),
}


def ask_google[T](work: Callable[[], T]) -> T:
    """Runs it, and turns what can go wrong at Google into an answer in plain words."""
    try:
        return work()
    except TransientError:
        raise ApiError(
            503, "google_unavailable", "Google didn't answer. Nothing has changed. Try again soon"
        ) from None
    except NeedsReconnect:
        raise ApiError(
            409, "needs_reconnect", "The permission from Google has ended. Connect Google again"
        ) from None
    except CallFailed as exc:
        code, words = _REFUSED.get(
            exc.kind, ("google_refused", "Google refused this. Connect Google again, then retry")
        )
        raise ApiError(409, code, words) from None


# ---- The connection ----


class ConnectionState(StrEnum):
    NOT_CONNECTED = "not_connected"
    CONNECTED = "connected"
    NEEDS_RECONNECT = "needs_reconnect"


class GoogleOut(BaseModel):
    set_up: bool = Field(description="False: the server has no usable settings for Google yet.")
    missing_settings: list[str] = Field(
        description="The names of the settings that are missing or can't be right, never a value."
    )
    state: ConnectionState = Field(
        description="`needs_reconnect`: Google no longer accepts the permission."
    )
    account: str | None = Field(description="The Google account that is connected.")
    connected_at: datetime | None
    connected_by: str | None
    ends_at: datetime | None = Field(
        description="In Google's Testing mode a permission ends after 7 days."
    )
    ends_soon: bool = Field(description="From day 5 on.")


@router.get("/google", summary="See the Google connection", responses=error_responses(401, 403))
def get_google(db: Db, calls: Caller) -> GoogleOut:
    missing = calls.google.settings.missing
    found = google_connection.current(db)
    now = db.scalar(func.now().select())
    return GoogleOut(
        set_up=not missing,
        missing_settings=missing,
        state=ConnectionState(found.status) if found else ConnectionState.NOT_CONNECTED,
        account=found.account_email if found else None,
        connected_at=found.connected_at if found else None,
        connected_by=db.get_one(User, found.connected_by).display_name if found else None,
        ends_at=google_connection.ends_at(found) if found else None,
        ends_soon=bool(found and now and now >= found.connected_at + google_connection.WARN_AFTER),
    )


class ConnectOut(BaseModel):
    url: str = Field(description="Send the browser here. It works once, for ten minutes.")


def _state_hash(request: Request, state: str) -> str:
    secret_key: str = request.app.state.settings.secret_key.get_secret_value()
    return keyed_hash(secret_key, "google-state", state)


@router.post(
    "/google/connect",
    summary="Start connecting Google",
    responses=error_responses(401, 403, 409),
)
def connect(
    request: Request, response: Response, db: Db, principal: Admin, calls: Caller, user: CurrentUser
) -> ConnectOut:
    """Also to connect again. Only the browser session that starts this can finish it. 409
    `google_not_set_up`."""
    if not calls.google.is_set_up:
        raise not_set_up()
    session = session_hash(request, "google-session")
    db.execute(
        delete(OauthState).where(
            or_(OauthState.expires_at <= func.now(), OauthState.session_hash == session)
        )
    )
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    db.add(
        OauthState(
            user_id=user.id, state_hash=_state_hash(request, state), session_hash=session,
            verifier_encrypted=calls.google.encrypt(verifier),
            expires_at=func.now() + STATE_LASTS,
        )
    )  # fmt: skip
    db.commit()
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    response.headers["Cache-Control"] = "no-store"
    return ConnectOut(url=calls.google.consent_url(state, challenge))


def _back(result: str, **more: str) -> RedirectResponse:
    """To the page, which knows these words. The code from Google isn't in the new address."""
    query = urlencode({"google": result, **more})
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    return RedirectResponse(f"/integrations?{query}", status_code=303, headers=headers)


@router.get(
    "/google/callback",
    summary="Finish connecting Google",
    status_code=303,
    response_class=RedirectResponse,
    responses=error_responses(401, 403, 422),
)
def callback(
    request: Request,
    db: Db,
    principal: Admin,
    calls: Caller,
    user: CurrentUser,
    state: str = "",
    code: str = "",
    error: Annotated[str, Query(description="From Google, if the person said no.")] = "",
) -> RedirectResponse:
    """Google sends the browser here. It always goes on to `/integrations`, with the result in
    `google`: `connected` · `refused` (the person said no) · `missing_permission`, with the
    unticked ones in `missing` · `link_not_valid` (`state` is unknown, was used, is older than ten
    minutes or belongs to another session) · `unavailable` · `bad_client` · `failed`."""
    if not calls.google.is_set_up:
        return _back("failed")
    encrypted = db.scalar(
        delete(OauthState)
        .where(
            OauthState.state_hash == _state_hash(request, state),
            OauthState.session_hash == session_hash(request, "google-session"),
            OauthState.user_id == user.id,
            OauthState.expires_at > func.now(),
        )
        .returning(OauthState.verifier_encrypted)
    )
    db.commit()  # used, whatever happens next
    if encrypted is None or (verifier := calls.google.decrypt(encrypted)) is None:
        return _back("link_not_valid")
    if error or not code:
        return _back("refused" if error == "access_denied" else "failed")
    try:
        grant = calls.do("token.exchange", lambda: calls.google.exchange(code, verifier))
    except TransientError:
        return _back("unavailable")
    except CallFailed as exc:
        return _back("bad_client" if exc.kind == "bad_client" else "failed")
    if grant.missing:
        present = google_connection.current(db)
        db.commit()
        if present is None:  # with one, this could withdraw the permission that is in use
            google_connection.withdraw(calls, grant.refresh_token)
        return _back("missing_permission", missing=",".join(grant.missing))
    if not grant.account_id or not grant.account_email:
        return _back("failed")
    google_connection.save(db, calls, grant, user)
    _audit(db, principal, user, "google.connected")
    db.commit()
    return _back("connected")


class DisconnectOut(BaseModel):
    withdrawn_at_google: bool = Field(
        description="False: Mizan has forgotten the permission, but couldn't withdraw it. Do that"
        " in the Google account."
    )


@router.post(
    "/google/disconnect",
    summary="Disconnect Google",
    responses=error_responses(401, 403, 409),
)
def disconnect(db: Db, principal: Admin, calls: Caller, user: CurrentUser) -> DisconnectOut:
    """Withdraws the permission at Google too. Decisions keep working. 409 `not_connected` · 503
    `google_unavailable`: nothing has changed."""
    credential = google_connection.current(db)
    if credential is None:
        raise ApiError(409, "not_connected", "Google isn't connected")
    withdrawn = ask_google(lambda: google_connection.disconnect(db, calls, credential))
    _audit(db, principal, user, "google.disconnected", {"withdrawn_at_google": withdrawn})
    db.commit()
    return DisconnectOut(withdrawn_at_google=withdrawn)


def _audit(
    db: Db, principal: Principal, user: User, action: str, after: dict[str, object] | None = None,
    entity_id: UUID | None = None,
) -> None:  # fmt: skip
    """Never with the account's address or anything of Google's."""
    audit.record(
        db, action, entity_type="google", entity_id=entity_id, org_id=principal.org_id,
        actor=user, after=after,
    )  # fmt: skip
