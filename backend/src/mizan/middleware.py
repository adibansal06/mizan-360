"""Gives each request an ID, logs it, turns unexpected failures into a safe 500, and limits how
much a caller can send."""

import time
from collections.abc import Mapping
from uuid import UUID, uuid4

import structlog
from anyio import to_thread
from sqlalchemy import Engine
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mizan.errors import ApiError, error_response, record_error

log = structlog.get_logger(__name__)


def _route(scope: Scope) -> str | None:
    """The route template ('/invoices/{id}'), never the real path, which can hold data."""
    return getattr(scope.get("route"), "path", None)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, engine: Engine) -> None:
        self.app = app
        self.engine = engine

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())  # always ours; a caller's header is not trusted
        scope.setdefault("state", {})["request_id"] = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status: int | None = None

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            log.exception("unhandled_error", route=_route(scope))
            already_started = status is not None
            if not already_started:
                response = error_response(
                    500, "internal_error", "Something went wrong on our side", request_id
                )
                await response(scope, receive, send_with_id)
            org_id = scope["state"].get("org_id")  # set by the login check
            await to_thread.run_sync(self._record, exc, request_id, _route(scope), org_id)
            if already_started:
                raise  # too late for a clean reply; let the server close the connection
        finally:
            log.info(
                "request",
                method=scope["method"],
                route=_route(scope),
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )

    def _record(
        self, exc: Exception, request_id: str, route: str | None, org_id: UUID | None
    ) -> None:
        record_error(
            self.engine, exc, source="api", request_id=request_id, route=route, org_id=org_id
        )


class BodyLimitMiddleware:
    """Stops an oversized body while it arrives.

    FastAPI reads the whole form, onto the disk, before a route's login check runs. So without
    this anyone could fill the disk. The Content-Length header may be missing or false: it can
    only refuse a body earlier, never let one through.
    """

    def __init__(self, app: ASGIApp, limit: int, exceptions: Mapping[str, int]) -> None:
        self.app = app
        self.limit = limit
        self.exceptions = exceptions  # path -> its own limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.exceptions.get(scope["path"], self.limit)
        declared = Headers(scope=scope).get("content-length", "")
        received = 0

        async def receive_limited() -> Message:
            nonlocal received
            if declared.isdecimal() and int(declared) > limit:
                raise _too_large()
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise _too_large()
            return message

        await self.app(scope, receive_limited, send)


def _too_large() -> ApiError:
    """Raised inside the route's own reading of the body, so FastAPI answers in our format."""
    return ApiError(413, "too_large", "This is too large. The limit for a file is 15 MB")
