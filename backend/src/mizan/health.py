"""Health checks for the host: is the process up, and can it do useful work?"""

import structlog
from alembic.script import ScriptDirectory
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from mizan.db import UnsafeDatabaseRole, can_bypass_isolation
from mizan.migrations.config import alembic_config

log = structlog.get_logger(__name__)


def health_router(engine: Engine) -> APIRouter:
    router = APIRouter(tags=["health"])
    expected_version = ScriptDirectory.from_config(alembic_config()).get_current_head()

    @router.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/readyz")
    def readyz() -> JSONResponse:
        checks = {"database": "ok", "database_role": "ok", "migrations": "ok"}
        try:
            with engine.connect() as conn:
                if can_bypass_isolation(conn):
                    checks["database_role"] = "failed"
                version = conn.scalar(text("SELECT version_num FROM alembic_version"))
            if version != expected_version:
                checks["migrations"] = "failed"
        except UnsafeDatabaseRole:  # connected, but the new connection was refused
            log.exception("readiness_failed")
            checks = {"database": "ok", "database_role": "failed", "migrations": "unknown"}
        except OperationalError:  # can't connect
            log.exception("readiness_failed")
            checks = {"database": "failed", "database_role": "unknown", "migrations": "unknown"}
        except SQLAlchemyError:  # connected, but there is no readable version table
            log.exception("readiness_failed")
            checks["migrations"] = "failed"
        ready = all(result == "ok" for result in checks.values())
        return JSONResponse(
            {"status": "ready" if ready else "not_ready", "checks": checks},
            status_code=200 if ready else 503,
        )

    return router
