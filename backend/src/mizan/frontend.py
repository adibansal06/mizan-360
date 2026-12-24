"""Serves the built frontend from the same address as the API, so its cookies just work."""

from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]


def add_frontend(app: FastAPI, directory: Path) -> None:
    """Call after adding every API route: the /api catch-all must come last."""
    # Without this, a browser asking for a missing /api path would get index.html and a 200.
    for path in ("/api", "/api/{path:path}"):
        app.add_api_route(path, _not_found, methods=METHODS, include_in_schema=False)
    app.frontend("/", directory=directory, fallback="index.html", check_dir=True)
    # A missing asset is an error, not a page. The longer prefix wins over "/".
    app.frontend("/assets", directory=directory / "assets", fallback=None, check_dir=True)


def _not_found() -> None:
    raise HTTPException(404)
