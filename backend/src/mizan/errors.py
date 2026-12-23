"""One error format for the whole API, and a record of every unexpected failure."""

from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from mizan.logging import stack_of
from mizan.models import ErrorEvent

log = structlog.get_logger(__name__)


class ApiError(HTTPException):
    """A refusal with its own code, so the frontend can tell one 403 from another."""

    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(status, message, headers)
        self.code = code


def error_response(
    status: int,
    code: str,
    message: str,
    request_id: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = {"code": code, "message": message, "request_id": request_id, "details": details}
    return JSONResponse({"error": body}, status_code=status, headers=headers)


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101 - narrows the type for mypy
    return error_response(
        exc.status_code,
        exc.code if isinstance(exc, ApiError) else HTTPStatus(exc.status_code).name.lower(),
        str(exc.detail),
        request.state.request_id,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - narrows the type for mypy
    # Name the field and the problem, but never echo the submitted value.
    details = [{"field": ".".join(map(str, e["loc"])), "problem": e["type"]} for e in exc.errors()]
    return error_response(
        422, "validation_error", "Some fields are invalid", request.state.request_id, details
    )


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)


def record_error(
    engine: Engine, exc: Exception, *, source: str, request_id: str | None, route: str | None
) -> None:
    """Save the failure for the Ops page. Never raises: the caller is already handling an error."""
    stack = stack_of(exc.__traceback__)
    try:
        with Session(engine) as session, session.begin():
            session.add(
                ErrorEvent(
                    source=source,
                    category="database" if isinstance(exc, SQLAlchemyError) else "unhandled",
                    error_type=type(exc).__name__,
                    location=stack[-1] if stack else None,
                    route=route,
                    request_id=request_id,
                )
            )
    except SQLAlchemyError:
        log.exception("error_event_not_saved")
