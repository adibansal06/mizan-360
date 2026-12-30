"""Google's REST API: the only code that talks to Google. No Google library.

A failure is a CallFailed with a fixed word of ours. Google's own message goes no further, because
it can quote what we sent. Call everything through `google_connection.Calls`, which records it.
"""

import base64
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

import httpx2
from cryptography.fernet import Fernet, InvalidToken

from mizan.config import GoogleSettings
from mizan.external import CallFailed

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an address
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SHEETS_URL = "https://sheets.googleapis.com/v4/spreadsheets"
GMAIL_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
SCOPES = ("openid", "email", DRIVE_FILE, GMAIL_SEND)
# Google names this one in full in its answer.
_SAME_SCOPE = {"https://www.googleapis.com/auth/userinfo.email": "email"}

TOKEN_SECONDS = 10
SHEETS_SECONDS = 15
GMAIL_SECONDS = 20


@dataclass(frozen=True)
class Grant:
    """What Google gives after a person has agreed. The tokens never appear when it is printed."""

    refresh_token: str = field(repr=False)
    access_token: str = field(repr=False)
    scopes: frozenset[str]
    account_id: str
    account_email: str = field(repr=False)

    @property
    def missing(self) -> list[str]:
        """The permissions that the person has unticked, by their short names."""
        return [scope.rpartition("/")[2] for scope in SCOPES if scope not in self.scopes]


@dataclass(frozen=True)
class Tab:
    """One worksheet of a spreadsheet."""

    sheet_id: int  # stays the same when a person renames the tab
    title: str
    columns: int


def letters(column: int) -> str:
    """0 is A, 26 is AA."""
    name = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        name = chr(65 + rest) + name
    return name


def _tab_name(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


class Google:
    def __init__(
        self, settings: GoogleSettings, fault: str | None = None, http: httpx2.Client | None = None
    ) -> None:
        self.settings = settings
        self.fault = fault
        self._http = http or httpx2.Client()

    @property
    def is_set_up(self) -> bool:
        return not self.settings.missing

    # ---- Encryption of what is stored ----

    def encrypt(self, secret: str) -> bytes:
        return self._fernet().encrypt(secret.encode())

    def decrypt(self, stored: bytes) -> str | None:
        """Null: it was encrypted with another key."""
        try:
            return self._fernet().decrypt(stored).decode()
        except InvalidToken:
            return None

    def _fernet(self) -> Fernet:
        key = self.settings.token_encryption_key
        return Fernet(key.get_secret_value() if key else "")

    # ---- Signing in ----

    def consent_url(self, state: str, challenge: str) -> str:
        """`prompt=consent`, because Google otherwise gives no refresh token the second time."""
        query = {
            "client_id": self.settings.google_oauth_client_id,
            "redirect_uri": self.settings.google_oauth_redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(query)}"

    def exchange(self, code: str, verifier: str) -> Grant:
        answer = self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": self.settings.google_oauth_redirect_uri,
            }
        )
        granted = str(answer.get("scope", "")).split()
        who = _claims(answer.get("id_token"))
        if who.get("aud") not in (None, self.settings.google_oauth_client_id):
            raise CallFailed("bad_answer", billed=False)
        try:
            return Grant(
                refresh_token=answer["refresh_token"],
                access_token=answer["access_token"],
                scopes=frozenset(_SAME_SCOPE.get(scope, scope) for scope in granted),
                account_id=str(who.get("sub", "")),
                account_email=str(who.get("email", "")),
            )
        except KeyError:
            raise CallFailed("bad_answer", billed=False) from None

    def refresh(self, refresh_token: str, scope: str) -> str:
        """An access token for one permission only. It works for an hour."""
        answer = self._token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token, "scope": scope}
        )
        try:
            return str(answer["access_token"])
        except KeyError:
            raise CallFailed("bad_answer", billed=False) from None

    def revoke(self, token: str) -> None:
        self._send("POST", REVOKE_URL, TOKEN_SECONDS, data={"token": token})

    def _token(self, form: Mapping[str, str | None]) -> dict[str, Any]:
        secret = self.settings.google_oauth_client_secret
        ours = {
            "client_id": self.settings.google_oauth_client_id,
            "client_secret": secret.get_secret_value() if secret else None,
        }
        return self._send("POST", TOKEN_URL, TOKEN_SECONDS, data={**ours, **form})

    # ---- Sheets. Rows and columns are counted from 0. ----

    def open(self, access: str, file: str) -> tuple[str, list[Tab]]:
        """The spreadsheet's name and its tabs."""
        fields = "properties.title,sheets.properties(sheetId,title,sheetType,gridProperties)"
        found = self._sheets("GET", f"/{file}", access, params={"fields": fields})
        tabs = [each["properties"] for each in found.get("sheets", [])]
        return found["properties"]["title"], [
            Tab(tab.get("sheetId", 0), tab["title"], tab["gridProperties"]["columnCount"])
            for tab in tabs
            if tab.get("sheetType", "GRID") == "GRID" and "gridProperties" in tab
        ]

    def read(self, access: str, file: str, tab: str) -> list[list[str]]:
        """Every cell as a person sees it, in one answer, so it is one moment of the sheet."""
        where = quote(_tab_name(tab), safe="")
        found = self._sheets("GET", f"/{file}/values/{where}", access)
        return [[str(cell) for cell in row] for row in found.get("values", [])]

    def write(self, access: str, file: str, tab: str, cells: Mapping[tuple[int, int], str]) -> None:
        """All of these cells or none. RAW: Google stores the text, and never runs it."""
        data = [
            {"range": f"{_tab_name(tab)}!{letters(column)}{row + 1}", "values": [[value]]}
            for (row, column), value in cells.items()
        ]
        body = {"valueInputOption": "RAW", "data": data}
        self._sheets("POST", f"/{file}/values:batchUpdate", access, json=body)

    def append(self, access: str, file: str, tab: str, row: Sequence[str | None]) -> None:
        """A new row below the table that starts at A1. Google finds the place and moves what is
        further down, so it can't land on another row. Without A1 it could choose another table,
        and start in that one's first column."""
        where = quote(f"{_tab_name(tab)}!A1:{letters(len(row) - 1)}1", safe="")
        self._sheets(
            "POST", f"/{file}/values/{where}:append", access, json={"values": [list(row)]},
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
        )  # fmt: skip

    def add_columns(
        self, access: str, file: str, tab: Tab, start: int, headers: Sequence[str], hide: int
    ) -> None:
        """Writes these headers from column `start` on, and hides one column. All or nothing."""
        requests: list[dict[str, Any]] = []
        if (more := start + len(headers) - tab.columns) > 0:
            where = {"sheetId": tab.sheet_id, "dimension": "COLUMNS", "length": more}
            requests.append({"appendDimension": where})
        if headers:
            cells = [{"userEnteredValue": {"stringValue": header}} for header in headers]
            first = {"sheetId": tab.sheet_id, "rowIndex": 0, "columnIndex": start}
            requests.append(
                {
                    "updateCells": {
                        "start": first,
                        "rows": [{"values": cells}],
                        "fields": "userEnteredValue",
                    }
                }
            )
        span = {
            "sheetId": tab.sheet_id, "dimension": "COLUMNS", "startIndex": hide,
            "endIndex": hide + 1,
        }  # fmt: skip
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": span,
                    "properties": {"hiddenByUser": True},
                    "fields": "hiddenByUser",
                }
            }
        )
        self._sheets("POST", f"/{file}:batchUpdate", access, json={"requests": requests})

    def _sheets(self, method: str, path: str, access: str, **more: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {access}"}
        return self._send(method, SHEETS_URL + path, SHEETS_SECONDS, headers=headers, **more)

    # ---- Gmail ----

    def send_mail(self, access: str, raw: str) -> str | None:
        """Sends this message, and gives Gmail's own id for it. Call it once: a second call sends a
        second email. `never_connected` is the only failure after which surely nothing was sent."""
        answer = self._send(
            "POST", GMAIL_URL, GMAIL_SECONDS, headers={"Authorization": f"Bearer {access}"},
            json={"raw": raw}, never_opened="never_connected",
        )  # fmt: skip
        return str(answer["id"]) if "id" in answer else None

    # ---- One request ----

    def _send(
        self, method: str, url: str, seconds: int, never_opened: str | None = None, **more: Any
    ) -> dict[str, Any]:
        """`never_opened`: the kind of failure if the connection to Google never opened."""
        timeout = httpx2.Timeout(seconds, connect=5)
        try:
            response = self._http.request(method, url, timeout=timeout, **more)
            answer = response.json() if response.content else {}
        except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:
            is_slow = isinstance(exc, httpx2.ConnectTimeout)
            kind = never_opened or ("timeout" if is_slow else "connection")
            raise CallFailed(kind, billed=False) from None
        except httpx2.TimeoutException:
            raise CallFailed("timeout", billed=False) from None
        except httpx2.TransportError:
            raise CallFailed("connection", billed=False) from None
        except ValueError:  # not JSON, such as an error page of a proxy
            answer = {}
        if not isinstance(answer, dict):
            answer = {}
        if response.status_code != 200:
            raise CallFailed(_kind(response.status_code, answer), billed=False)
        return answer


# What Google answers when a token or a code isn't good any more, and to a wrong client ID.
_TOKEN_ERRORS = {
    "invalid_grant": "expired",
    "invalid_token": "expired",
    "invalid_client": "bad_client",
    "unauthorized_client": "bad_client",
    "invalid_scope": "missing_scope",  # the person has unticked this permission
}


def _kind(status: int, answer: dict[str, Any]) -> str:
    """Google's details choose our word for it, and go no further."""
    error = answer.get("error")
    if isinstance(error, str) and error in _TOKEN_ERRORS:
        return _TOKEN_ERRORS[error]
    details = json.dumps(error)
    if status == 429 or (status == 403 and "rateLimitExceeded" in details):
        return "rate_limited"
    if status in (408, 504):
        return "timeout"
    if status >= 500:
        return "server_error"
    if status == 401:
        return "not_authorised"
    if status == 403 and ("SERVICE_DISABLED" in details or "accessNotConfigured" in details):
        return "api_disabled"
    return "no_access" if status in (403, 404) else "bad_request"


def _claims(id_token: object) -> dict[str, Any]:
    """Who agreed. Not checked against Google's signature, because it comes straight from Google
    over HTTPS, in the answer to our own request (Google's OpenID Connect guide)."""
    try:
        body = str(id_token).split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}
