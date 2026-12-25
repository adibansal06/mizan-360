"""Serves the built frontend from the same address as the API, so its cookies just work."""

from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Response
from starlette.exceptions import HTTPException

METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]


def add_frontend(app: FastAPI, directory: Path) -> None:
    """Call after adding every API route: the /api catch-all must come last."""
    # Without this, a browser asking for a missing /api path would get index.html and a 200.
    for path in ("/api", "/api/{path:path}"):
        app.add_api_route(path, _not_found, methods=METHODS, include_in_schema=False)
    pages = APIRouter(dependencies=[Depends(_check_for_new_version)])
    pages.frontend("/", directory=directory, fallback="index.html", check_dir=True)
    app.include_router(pages)
    # A missing asset is an error, not a page. The longer prefix wins over "/".
    app.frontend("/assets", directory=directory / "assets", fallback=None, check_dir=True)


def _not_found() -> None:
    raise HTTPException(404)


def _check_for_new_version(response: Response) -> None:
    """Applies to every page, 304s included. Asset names change with their contents, but
    index.html keeps its name: an old copy would ask for assets that a deployment removed."""
    response.headers["Cache-Control"] = "no-cache"
