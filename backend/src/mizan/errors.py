"""One error format for the whole API, and a record of every unexpected failure."""

from http import HTTPStatus
from typing import Any
from uuid import UUID

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine, insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from mizan.db import UnsafeDatabaseRole
from mizan.logging import stack_of
from mizan.models import ErrorEvent

log = structlog.get_logger(__name__)


class ApiError(HTTPException):
    """A refusal with its own code, so the frontend can tell one 403 from another."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
        details: "list[FieldProblem] | None" = None,
    ) -> None:
        super().__init__(status, message, headers)
        self.code = code
        self.details = details


class FieldProblem(BaseModel):
    field: str
    problem: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    details: list[FieldProblem] | None


class ErrorResponse(BaseModel):
    """The body of every error the API returns."""

    error: ErrorDetail


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """Declare a route's errors in OpenAPI. A route that takes input must include 422, or FastAPI
    declares its own error format, which we don't use."""
    return {status: {"model": ErrorResponse} for status in statuses}


def error_response(
    status: int,
    code: str,
    message: str,
    request_id: str,
    details: list[FieldProblem] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error = ErrorDetail(code=code, message=message, request_id=request_id, details=details)
    return JSONResponse(
        ErrorResponse(error=error).model_dump(), status_code=status, headers=headers
    )


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101 - narrows the type for mypy
    return error_response(
        exc.status_code,
        exc.code if isinstance(exc, ApiError) else HTTPStatus(exc.status_code).name.lower(),
        str(exc.detail),
        request.state.request_id,
        exc.details if isinstance(exc, ApiError) else None,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - narrows the type for mypy
    # Name the field and the problem, but never echo the submitted value.
    details = [
        FieldProblem(field=".".join(map(str, e["loc"])), problem=e["type"]) for e in exc.errors()
    ]
    return error_response(
        422, "validation_error", "Some fields are invalid", request.state.request_id, details
    )


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)


def record_error(
    engine: Engine,
    exc: Exception,
    *,
    source: str,
    request_id: str | None,
    route: str | None,
    org_id: UUID | None,
) -> None:
    """Save the failure for the Ops page. Never raises: the caller is already handling an error."""
    stack = stack_of(exc.__traceback__)
    try:
        with Session(engine) as session, session.begin():
            # Not session.add(): it would read the new row back, which isn't allowed here.
            session.execute(
                insert(ErrorEvent)
                .inline()
                .values(
                    source=source,
                    category="database" if isinstance(exc, SQLAlchemyError) else "unhandled",
                    error_type=type(exc).__name__,
                    location=stack[-1] if stack else None,
                    route=route,
                    request_id=request_id,
                    org_id=org_id,
                )
            )
    except (SQLAlchemyError, UnsafeDatabaseRole):
        log.exception("error_event_not_saved")
