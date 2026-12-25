"""Database connection and the base class for all tables."""

from collections.abc import Iterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import Connection, Engine, MetaData, create_engine, event, text
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import DeclarativeBase, Session

from mizan.config import Settings


class Base(DeclarativeBase):
    # Predictable constraint names, so migrations can refer to them.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def make_engine(settings: Settings) -> Engine:
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,  # replace connections the server has dropped
        hide_parameters=True,  # keep row values out of error messages
        connect_args={"connect_timeout": 5},
    )
    event.listen(engine, "connect", _refuse_unsafe_role)
    return engine


# ---- Client isolation (docs/ARCHITECTURE.md, v0.6 addendum, section A) ----

# "true" means: until the end of the transaction. So it can't leak to the connection's next user.
_SET_ORG = text("SELECT set_config('app.org_id', :org_id, true)")


def scope_to_org(db: Session, org_id: UUID) -> None:
    """From now on, this session sees and changes only this client's rows."""
    current = db.info.setdefault("org_id", org_id)
    if current != org_id:
        # The session may still hold the first client's rows in memory.
        raise RuntimeError("This session already belongs to another client")
    if db.in_transaction():  # otherwise the hook below sets it when a transaction starts
        db.execute(_SET_ORG, {"org_id": str(org_id)})


@event.listens_for(Session, "after_begin")
def _set_org_again(db: Session, _: Any, connection: Connection) -> None:
    """Postgres forgets the client at every commit and rollback."""
    if org_id := db.info.get("org_id"):
        connection.execute(_SET_ORG, {"org_id": str(org_id)})


class UnsafeDatabaseRole(Exception):
    """The app is connected as a role that Postgres doesn't apply client isolation to."""

    def __init__(self) -> None:
        super().__init__(
            "The database role can bypass client isolation: it is, or can switch to, a superuser,"
            " a role with BYPASSRLS or a table owner. Set DATABASE_URL to use mizan_app"
        )


# MEMBER, not USAGE: a role that doesn't inherit another's rights can still SET ROLE to it.
# Every role is a member of itself.
_CAN_BYPASS = """
    SELECT EXISTS (SELECT 1 FROM pg_roles
                   WHERE (rolsuper OR rolbypassrls) AND pg_has_role(current_user, oid, 'MEMBER'))
        OR EXISTS (SELECT 1 FROM pg_class
                   WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p')
                     AND pg_has_role(current_user, relowner, 'MEMBER'))
"""


def can_bypass_isolation(conn: Connection) -> bool:
    return bool(conn.scalar(text(_CAN_BYPASS)))


def _refuse_unsafe_role(connection: DBAPIConnection, _: Any) -> None:
    """Runs on every new connection. The check at startup can't see a database that is down then."""
    try:
        cursor = connection.cursor()
        cursor.execute(_CAN_BYPASS)
        row = cursor.fetchone()
        cursor.close()
        if row is None or row[0]:
            raise UnsafeDatabaseRole
        connection.rollback()  # the check opened a transaction; hand the connection over clean
    except BaseException:
        connection.close()
        raise


def check_database_role(engine: Engine) -> None:
    """Raises UnsafeDatabaseRole, or OperationalError if the database can't be reached."""
    with engine.connect() as conn:
        if can_bypass_isolation(conn):
            raise UnsafeDatabaseRole


def _request_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


# A database session for one request. Routes call db.commit() themselves, before replying, so a
# caller is never told "done" about something that then failed to save.
Db = Annotated[Session, Depends(_request_session)]
