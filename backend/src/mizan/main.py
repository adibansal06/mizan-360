"""Builds the API. Run with: uvicorn --factory mizan.main:create_app"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from sqlalchemy.exc import OperationalError

from mizan import (
    auth,
    corrections,
    documents,
    history,
    home,
    integrations,
    investigations,
    limits,
    ops,
    policy_pages,
    questions,
    results,
    users,
    vendor_contacts,
    vendor_emails,
    vendor_links,
)
from mizan.config import (
    EmailSettings,
    EmbeddingSettings,
    GoogleSettings,
    Settings,
    get_settings,
)
from mizan.db import check_database_role, make_engine
from mizan.embeddings import Embedder, embedder_from
from mizan.errors import add_error_handlers
from mizan.frontend import add_frontend
from mizan.google import Google
from mizan.health import health_router
from mizan.logging import configure_logging
from mizan.middleware import BodyLimitMiddleware, RequestContextMiddleware

log = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Given settings, as in the tests, nothing is read from the environment, so neither Google nor
    the embeddings are set up, and no address is allowed. Only the deployed app loads those."""
    google_settings = GoogleSettings.model_construct() if settings else GoogleSettings()
    allowed_recipients = frozenset[str]() if settings else EmailSettings().allowed
    embedding_settings = None if settings else EmbeddingSettings()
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
    app.state.google = Google(google_settings, settings.mizan_fault)
    app.state.allowed_recipients = allowed_recipients
    app.state.embedder = (
        embedder_from(embedding_settings, settings.mizan_fault)
        if embedding_settings
        else Embedder()
    )
    # The last one added runs first, so a refused body still gets a request ID and a log line.
    app.add_middleware(
        BodyLimitMiddleware,
        limit=1024**2,
        # A little more than the file, for the rest of the form.
        exceptions={documents.UPLOAD_PATH: documents.MAX_FILE_BYTES + 64 * 1024},
    )
    app.add_middleware(RequestContextMiddleware, engine=engine)
    add_error_handlers(app)
    app.include_router(health_router(engine))
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(home.router)
    app.include_router(documents.router)
    app.include_router(corrections.router)
    app.include_router(results.router)
    app.include_router(history.router)
    app.include_router(investigations.router)
    app.include_router(questions.router)
    app.include_router(limits.router)
    app.include_router(ops.router)
    app.include_router(vendor_links.router)
    app.include_router(vendor_contacts.router)
    app.include_router(vendor_emails.router)
    app.include_router(integrations.router)
    app.include_router(policy_pages.router)
    if settings.frontend_dir:
        add_frontend(app, settings.frontend_dir)
    return app
