"""A pretend Google that keeps a spreadsheet in memory. It stands behind the HTTP client, so the
tests run Mizan's real code for Google, and nothing here ever reaches the internet.
"""

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from cryptography.fernet import Fernet

from mizan.config import GoogleSettings
from mizan.google import Google
from tests.sheet import FakeSheets, Tab

CLIENT_ID = "fake-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "fake-client-secret-Zq81"
PICKER_KEY = "fake-picker-key-Zq82"
REFRESH_TOKEN = "fake-refresh-token-Zq83"
ACCESS_TOKEN = "fake-access-token-Zq84"
CODE = "fake-code-Zq85"
KEY = Fernet.generate_key().decode()
REDIRECT = "http://localhost:8000/api/v1/integrations/google/callback"
ACCOUNT = "tracker.owner@example.com"
# What must never be seen in a log, an error, an audit event, an API answer or the database.
SECRETS = (CLIENT_SECRET, REFRESH_TOKEN, ACCESS_TOKEN, CODE, KEY)

ALL_SCOPES = (
    "openid https://www.googleapis.com/auth/userinfo.email"
    " https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/gmail.send"
)


def google_settings(**changes: Any) -> GoogleSettings:
    """From explicit values only, never from a developer's .env file."""
    values = {
        "google_oauth_client_id": CLIENT_ID,
        "google_oauth_client_secret": CLIENT_SECRET,
        "google_oauth_redirect_uri": REDIRECT,
        "google_picker_api_key": PICKER_KEY,
        "google_project_number": "123456789012",
        "token_encryption_key": KEY,
        **changes,
    }
    return GoogleSettings(_env_file=None, **values)


class FakeGoogle:
    def __init__(self) -> None:
        self.sheets = FakeSheets()
        self.can_open = True
        self.calls: list[str] = []  # such as "token.refresh"
        self.sent: list[dict[str, Any]] = []  # the forms and bodies, in the same order
        self.scopes = ALL_SCOPES
        self.account = ACCOUNT
        self.verifier_seen: str | None = None
        self.is_withdrawn = False
        self.failures: list[Any] = []  # for the next calls: a status, an exception, or None
        self.lose_response_of: str | None = None  # do it, then lose the answer
        self.before: Callable[[str], None] = lambda operation: None
        self.google = Google(
            google_settings(), http=httpx2.Client(transport=httpx2.MockTransport(self._answer))
        )

    @property
    def tab(self) -> Tab:
        return self.sheets.tabs[0]

    def count(self, operation: str) -> int:
        return self.calls.count(operation)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        operation, sent = self._what(request)
        self.calls.append(operation)
        self.sent.append(sent)
        self.before(operation)
        failure = self.failures.pop(0) if self.failures else None
        if isinstance(failure, Exception):
            raise failure
        if isinstance(failure, int):
            # Google's own words can quote what was sent, so they must go no further.
            return httpx2.Response(failure, json={"error": {"message": f"No {REFRESH_TOKEN}"}})
        if isinstance(failure, tuple):
            return httpx2.Response(failure[0], json=failure[1])
        response = self._do(operation, sent, request)
        if self.lose_response_of == operation:
            self.lose_response_of = None
            raise httpx2.ReadTimeout("lost", request=request)
        return response

    def _what(self, request: httpx2.Request) -> tuple[str, dict[str, Any]]:
        url = urlsplit(str(request.url))
        if url.netloc == "oauth2.googleapis.com":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if url.path == "/revoke":
                return "token.revoke", form
            is_code = form["grant_type"] == "authorization_code"
            return ("token.exchange" if is_code else "token.refresh"), form
        if url.netloc == "gmail.googleapis.com":
            assert (request.method, url.path) == ("POST", "/gmail/v1/users/me/messages/send")
            return "gmail.send", json.loads(request.content)
        assert url.netloc == "sheets.googleapis.com", url.netloc
        return self.sheets.what(request)

    def _do(self, operation: str, sent: dict[str, Any], request: httpx2.Request) -> httpx2.Response:
        if operation == "gmail.send":
            if request.headers["Authorization"] != f"Bearer {ACCESS_TOKEN}" or self.is_withdrawn:
                return httpx2.Response(401, json={"error": {"status": "UNAUTHENTICATED"}})
            return httpx2.Response(200, json={"id": "gmail-1", "threadId": "gmail-1"})
        if operation.startswith("sheets."):
            if request.headers["Authorization"] != f"Bearer {ACCESS_TOKEN}" or self.is_withdrawn:
                return httpx2.Response(401, json={"error": {"status": "UNAUTHENTICATED"}})
            if not self.can_open:
                return httpx2.Response(404, json={"error": {"status": "NOT_FOUND"}})
            return httpx2.Response(200, json=self.sheets.do(operation, sent))
        if operation == "token.exchange":
            self.is_withdrawn = False  # the person has agreed again
            assert (sent["client_id"], sent["client_secret"]) == (CLIENT_ID, CLIENT_SECRET)
            assert sent["redirect_uri"] == REDIRECT
            if sent["code"] != CODE:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            self.verifier_seen = sent["code_verifier"]
            return httpx2.Response(
                200,
                json={
                    "access_token": ACCESS_TOKEN, "expires_in": 3599, "token_type": "Bearer",
                    "refresh_token": REFRESH_TOKEN, "scope": self.scopes, "id_token": self._id(),
                },
            )  # fmt: skip
        if operation == "token.refresh":
            if self.is_withdrawn or sent["refresh_token"] != REFRESH_TOKEN:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return httpx2.Response(
                200, json={"access_token": ACCESS_TOKEN, "expires_in": 3599, "scope": sent["scope"]}
            )
        assert operation == "token.revoke"
        if self.is_withdrawn:
            return httpx2.Response(400, json={"error": "invalid_token"})
        self.is_withdrawn = True
        return httpx2.Response(200, json={})

    def _id(self) -> str:
        claims = {
            "iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": self.account,
            "email": self.account,
        }  # fmt: skip
        parts = [{"alg": "RS256"}, claims, {}]
        return ".".join(
            base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=")
            for part in parts
        )
