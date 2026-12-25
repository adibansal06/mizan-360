"""Builds the API. Run with: uvicorn --factory mizan.main:create_app"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from mizan import auth, users
from mizan.config import Settings, get_settings
from mizan.db import check_database_role, make_engine
from mizan.errors import add_error_handlers
from mizan.frontend import add_frontend
from mizan.health import health_router
from mizan.logging import configure_logging
from mizan.middleware import RequestContextMiddleware

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = make_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            check_database_role(engine)
        except OperationalError:  # the database is down: start anyway, and /readyz reports it
            log.exception("database_role_not_checked")
        yield
        engine.dispose()

    app = FastAPI(
        title="Mizan 360",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,  # /docs is enough
        swagger_ui_oauth2_redirect_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.add_middleware(RequestContextMiddleware, engine=engine)
    add_error_handlers(app)
    app.include_router(health_router(engine))
    app.include_router(auth.router)
    app.include_router(users.router)
    if settings.frontend_dir:
        add_frontend(app, settings.frontend_dir)
    return app
