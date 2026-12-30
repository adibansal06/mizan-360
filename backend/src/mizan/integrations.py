"""The Integrations page: the connection to Google, and the tracker. Only for the admin."""

import base64
import hashlib
import secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, or_

from mizan import audit, google_connection, sync, tracker
from mizan.auth import CurrentUser, Principal, require, session_hash
from mizan.db import Db
from mizan.errors import ApiError, error_responses
from mizan.external import CallFailed
from mizan.google import Google, Tab
from mizan.google_connection import Access, Calls, NeedsReconnect
from mizan.jobs import TransientError
from mizan.models import OauthState, TrackerConnection, User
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
            503, "google_unavailable", "Google didn't answer, so Mizan has saved nothing. Try again"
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
        description="7 days after connecting, in Google's Testing mode. Else null."
    )
    ends_soon: bool = Field(description="It ends within 2 days.")


@router.get("/google", summary="See the Google connection", responses=error_responses(401, 403))
def get_google(request: Request, db: Db, calls: Caller) -> GoogleOut:
    missing = calls.google.settings.missing
    found = google_connection.current(db)
    is_test_mode = request.app.state.settings.google_test_mode
    end = google_connection.ends_at(found, is_test_mode=is_test_mode) if found else None
    now = db.scalar(func.now().select())
    return GoogleOut(
        set_up=not missing,
        missing_settings=missing,
        state=ConnectionState(found.status) if found else ConnectionState.NOT_CONNECTED,
        account=found.account_email if found else None,
        connected_at=found.connected_at if found else None,
        connected_by=db.get_one(User, found.connected_by).display_name if found else None,
        ends_at=end,
        ends_soon=bool(end and now and now >= end - google_connection.WARN_BEFORE),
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
    `google_unavailable`: Mizan still has the permission, so try again."""
    credential = google_connection.current(db)
    if credential is None:
        raise ApiError(409, "not_connected", "Google isn't connected")
    withdrawn = ask_google(lambda: google_connection.disconnect(db, calls, credential))
    _audit(db, principal, user, "google.disconnected", {"withdrawn_at_google": withdrawn})
    db.commit()
    return DisconnectOut(withdrawn_at_google=withdrawn)


def _audit(
    db: Db, principal: Principal, user: User, action: str,
    after: Mapping[str, object] | None = None, entity_id: UUID | None = None,
) -> None:  # fmt: skip
    """Never with the account's address or anything of Google's."""
    audit.record(
        db, action, entity_type="google", entity_id=entity_id, org_id=principal.org_id,
        actor=user, after=after,
    )  # fmt: skip


class PickerOut(BaseModel):
    access_token: str = Field(description="For the file picker only. Never keep it.")
    api_key: str
    app_id: str = Field(description="The number of Mizan's Google Cloud project.")


@router.post(
    "/google/picker-token",
    summary="Get a token for Google's file picker",
    responses=error_responses(401, 403, 409),
)
def picker_token(response: Response, db: Db, calls: Caller) -> PickerOut:
    """Google's picker runs in the browser and needs an access token there. Each one works for at
    most an hour, and only for files that the person chooses."""
    token = ask_google(lambda: google_connection.access_token(db, calls))
    settings = calls.google.settings
    response.headers["Cache-Control"] = "no-store"
    api_key = settings.google_picker_api_key
    return PickerOut(
        access_token=token,
        api_key=api_key.get_secret_value() if api_key else "",
        app_id=settings.google_project_number or "",
    )


# ---- The tracker ----


class TrackerState(StrEnum):
    READY = "ready"
    PAUSED = "paused"


class TrackerOut(BaseModel):
    spreadsheet_id: str
    name: str
    tab: str
    sheet_id: int
    state: TrackerState = Field(
        description="`paused`: its headers have changed, so nothing is written until an admin looks"
        " at it and confirms again."
    )
    prepared_at: datetime
    missing_decisions: int = Field(
        description="Decisions that aren't in this tracker, and that sending again can add."
    )


def _tracker(db: Db, connection: TrackerConnection) -> TrackerOut:
    return TrackerOut(
        spreadsheet_id=connection.spreadsheet_id, name=connection.spreadsheet_name,
        tab=connection.sheet_title, sheet_id=connection.sheet_id,
        state=TrackerState(connection.status), prepared_at=connection.prepared_at,
        missing_decisions=len(sync.missing(db, connection)),
    )  # fmt: skip


@router.get("/tracker", summary="See the tracker", responses=error_responses(401, 403))
def get_tracker(db: Db, principal: Admin) -> TrackerOut | None:
    """Null: none was chosen yet."""
    connection = tracker.in_use(db)
    return _tracker(db, connection) if connection else None


FileId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{10,200}$")]


class LookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spreadsheet_id: FileId = Field(description="From the file picker.")
    sheet_id: int | None = Field(
        default=None, ge=0, description="The tab. Needed only if there are several."
    )


class TabOut(BaseModel):
    sheet_id: int
    title: str


class LookOut(BaseModel):
    spreadsheet_id: str
    name: str
    tabs: list[TabOut]
    sheet_id: int | None = Field(description="Null: choose one of `tabs` first.")
    tab: str | None
    missing: list[str] = Field(description="Headers that the first row must have.")
    repeated: list[str] = Field(description="Headers that stand there more than once.")
    unnamed: list[str] = Field(description="Columns without a header, by their letters.")
    will_add: list[str] = Field(description="The columns that Confirm adds, on the right.")
    already_there: list[str] = Field(description="Of Mizan's own columns.")
    fingerprint: str | None = Field(description="Send it with Confirm.")


def _open(access: Access, body: LookIn) -> tuple[str, list[Tab], Tab | None]:
    name, tabs = access.do(
        "sheets.open", lambda google, token: google.open(token, body.spreadsheet_id)
    )
    if body.sheet_id is None:
        return name, tabs, tabs[0] if len(tabs) == 1 else None
    return name, tabs, next((tab for tab in tabs if tab.sheet_id == body.sheet_id), None)


def _layout(access: Access, spreadsheet_id: str, tab: Tab) -> tracker.Layout:
    return tracker.layout_of(
        access.do(
            "sheets.read", lambda google, token: google.read(token, spreadsheet_id, tab.title)
        )
    )


@router.post(
    "/tracker/check",
    summary="Look at a spreadsheet before using it",
    responses=error_responses(401, 403, 409, 422),
)
def check_tracker(db: Db, calls: Caller, body: LookIn) -> LookOut:
    """Writes nothing. 409: `needs_reconnect` · `tracker_unreachable` (choose it again in the
    picker) · `google_api_disabled` · `google_refused`. 503 `google_unavailable`."""

    def look() -> LookOut:
        access = Access(db, calls)
        name, tabs, tab = _open(access, body)
        layout = _layout(access, body.spreadsheet_id, tab) if tab else None
        return LookOut(
            spreadsheet_id=body.spreadsheet_id,
            name=name,
            tabs=[TabOut(sheet_id=each.sheet_id, title=each.title) for each in tabs],
            sheet_id=tab.sheet_id if tab else None,
            tab=tab.title if tab else None,
            missing=layout.missing if layout else [],
            repeated=layout.repeated if layout else [],
            unnamed=layout.unnamed if layout else [],
            will_add=layout.will_add if layout else [],
            already_there=layout.already_there if layout else [],
            fingerprint=layout.fingerprint if layout else None,
        )

    return ask_google(look)


class PrepareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spreadsheet_id: FileId
    sheet_id: int = Field(ge=0)
    fingerprint: str = Field(description="From the look that the admin confirms.")


def _no_tracker() -> ApiError:
    return ApiError(409, "no_tracker", "Choose a tracker first")


def _layout_changed() -> ApiError:
    return ApiError(
        409, "layout_changed",
        "The tracker's first row has changed, so Mizan has written nothing. Look at it again and"
        " confirm",
    )  # fmt: skip


@router.post(
    "/tracker/prepare",
    summary="Confirm: add Mizan's columns and use this tracker",
    responses=error_responses(401, 403, 409, 422),
)
def prepare_tracker(
    db: Db, principal: Admin, calls: Caller, user: CurrentUser, body: PrepareIn
) -> TrackerOut:
    """Adds exactly what the look named, and hides the key column. 409, also: `layout_changed` since
    that look · `headers_not_right`."""

    def confirm() -> TrackerConnection:
        access = Access(db, calls)
        tracker.lock(db, body.spreadsheet_id)
        chosen = LookIn(spreadsheet_id=body.spreadsheet_id, sheet_id=body.sheet_id)
        name, _, tab = _open(access, chosen)
        if tab is None:
            raise _layout_changed()
        layout = _layout(access, body.spreadsheet_id, tab)
        if layout.fingerprint != body.fingerprint:
            raise _layout_changed()
        if not layout.is_right:
            raise ApiError(
                409, "headers_not_right",
                "The tracker's first row isn't ready yet, so Mizan has written nothing",
            )  # fmt: skip
        columns, fingerprint = tracker.prepare(access, body.spreadsheet_id, tab, layout)
        found = tracker.remember(db, user, (body.spreadsheet_id, name), tab, columns, fingerprint)
        added = {"added": layout.will_add, "sheet_id": tab.sheet_id}
        _audit(db, principal, user, "tracker.prepared", added, found.id)
        return found

    try:
        connection = ask_google(confirm)
    except tracker.LayoutChanged:
        raise _layout_changed() from None
    found = _tracker(db, connection)
    db.commit()
    return found


class LinkOut(BaseModel):
    read: int = Field(description="Rows with something in them.")
    linked: int = Field(description="Rows that belong to an invoice in Mizan now.")
    newly_linked: int = Field(description="Of those, the ones that were linked just now.")
    not_found: int = Field(description="Mizan has no such invoice. Nothing was created.")
    unclear: int = Field(
        description="More than one fit, another order, a copied row or a changed key. Not linked."
    )
    unclear_rows: list[int] = Field(description="The first 20 of them, as numbered in the sheet.")


@router.post(
    "/tracker/link",
    summary="Link the tracker's rows to invoices",
    responses=error_responses(401, 403, 409),
)
def link_rows(db: Db, principal: Admin, calls: Caller, user: CurrentUser) -> LinkOut:
    """Only to invoices that Mizan already has: the same number and vendor. It writes the hidden key
    and no other cell, and can be repeated. 409, also: `no_tracker` · `layout_changed`."""
    connection = tracker.in_use(db)
    if connection is None:
        raise _no_tracker()
    try:
        done = ask_google(lambda: tracker.link(db, Access(db, calls), connection, principal.org_id))
    except tracker.LayoutChanged:
        connection.status = "paused"
        db.commit()
        raise _layout_changed() from None
    counts = {
        "read": done.read, "linked": done.linked, "newly_linked": done.newly_linked,
        "not_found": done.not_found, "unclear": len(done.unclear_rows),
    }  # fmt: skip
    _audit(db, principal, user, "tracker.linked", counts, connection.id)
    db.commit()
    return LinkOut(**counts, unclear_rows=done.unclear_rows[:20])


class SentOut(BaseModel):
    queued: int = Field(description="Decisions that Mizan writes now, one after the other.")


@router.post(
    "/tracker/send-missing",
    status_code=202,
    summary="Send the decisions that are missing in the tracker",
    responses=error_responses(401, 403, 409),
)
def send_missing(db: Db, principal: Admin, user: CurrentUser) -> SentOut:
    """Those from before the tracker was chosen, and those that couldn't be written. A conflict or a
    deleted row still needs a person's choice. 409: `no_tracker` · `layout_changed` ·
    `needs_reconnect`."""
    connection = tracker.in_use(db)
    if connection is None:
        raise _no_tracker()
    credential = google_connection.current(db)
    if credential is None or credential.status != "connected":
        raise ApiError(409, "needs_reconnect", "Connect Google first")
    if connection.status == "paused":
        raise _layout_changed()
    queued = sync.queue_missing(db, principal.org_id, connection)
    _audit(db, principal, user, "tracker.missing_sent", {"queued": queued}, connection.id)
    db.commit()
    return SentOut(queued=queued)
