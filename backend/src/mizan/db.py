"""Database connection and the base class for all tables."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine, MetaData, create_engine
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
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,  # replace connections the server has dropped
        hide_parameters=True,  # keep row values out of error messages
        connect_args={"connect_timeout": 5},
    )


def _request_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


# A database session for one request. Routes call db.commit() themselves, before replying, so a
# caller is never told "done" about something that then failed to save.
Db = Annotated[Session, Depends(_request_session)]
