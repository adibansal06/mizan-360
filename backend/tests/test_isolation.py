"""One client can never see or change another's data (ADR-023).

Everything here runs as mizan_app, except setup and direct checks through `owner_engine`:
superusers and table owners skip row-level security. `queue` is the app's own engine.
"""

import re
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import audit, jobs, worker
from mizan.auth import CurrentUser
from mizan.db import Db, scope_to_org
from mizan.jobs import ClaimedJob
from mizan.migrations.isolation import isolate
from mizan.models import (
    AuditEvent,
    ErrorEvent,
    Investigation,
    Invoice,
    Job,
    OauthCredential,
    ReconciliationRun,
    User,
)
from mizan.policy import Role
from mizan.policy_config import add_default_policy
from mizan.worker import JobType
from tests.conftest import PASSWORD_HASH, csrf, log_in
from tests.google import ACCOUNT, REFRESH_TOKEN, FakeGoogle
from tests.reading import add_read, check_all
from tests.test_jobs import add_job

LEASES = {"extract": timedelta(minutes=5)}
REFUSED = "row-level security"

# Tables without the standard policy, and why (docs/DATA_MODEL.md, "Client isolation").
EXCEPTIONS = {
    "orgs": "read before the client is known",
    "users": "read at login, before the client is known",
    "sessions": "no client data; looked up only by hash",
    "login_attempts": "no client data; looked up only by hash",
    "alembic_version": "shared, nothing about a client",
    "jobs": "one worker serves every client",
    "audit_events": "some rows are written before the client is known; has its own policies",
    "error_events": "some rows are written before the client is known; has its own policies",
}


def add_org(owner_engine: Engine, name: str) -> UUID:
    with owner_engine.begin() as conn:
        org_id: UUID = conn.execute(
            text("INSERT INTO orgs (name) VALUES (:name) RETURNING id"), {"name": name}
        ).scalar_one()
    return org_id


def add_user(owner_engine: Engine, org_id: UUID, username: str, role: Role = Role.ADMIN) -> UUID:
    with Session(owner_engine) as db, db.begin():
        user = User(
            org_id=org_id,
            username=username,
            display_name=username,
            role=role.value,
            password_hash=PASSWORD_HASH,
        )
        db.add(user)
        db.flush()
        return user.id


@pytest.fixture
def org_a(queue: Engine, owner_engine: Engine) -> UUID:
    return add_org(owner_engine, "Client A")


@pytest.fixture
def org_b(queue: Engine, owner_engine: Engine) -> UUID:
    return add_org(owner_engine, "Client B")


# ---- Every table in the real database is isolated ----

CURRENT_ORG_SQL = "(NULLIF(current_setting('app.org_id'::text, true), ''::text))::uuid"


def all_tables(conn: Connection) -> set[str]:
    return set(
        conn.scalars(
            text(
                "SELECT relname FROM pg_class"
                " WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p')"
            )
        )
    )


def policies(conn: Connection, table: str) -> set[tuple[Any, ...]]:
    rows = conn.execute(
        text(
            "SELECT cmd, permissive, qual, with_check FROM pg_policies"
            " WHERE schemaname = 'public' AND tablename = :table"
        ),
        {"table": table},
    )
    return {tuple(row) for row in rows}


def rls_enabled(conn: Connection, table: str) -> bool:
    return bool(
        conn.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:table)"),
            {"table": table},
        )
    )


def isolation_problems(conn: Connection, table: str) -> list[str]:
    """What stops this table from being isolated. An empty list means nothing does."""
    problems = []
    column = conn.execute(
        text(
            "SELECT a.attnotnull, pg_get_expr(d.adbin, d.adrelid) FROM pg_attribute a"
            " LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
            " WHERE a.attrelid = to_regclass(:table) AND a.attname = 'org_id'"
            " AND NOT a.attisdropped"
        ),
        {"table": table},
    ).one_or_none()
    if column is None:
        problems.append("no org_id")
    elif tuple(column) != (True, CURRENT_ORG_SQL):
        problems.append("org_id can be null or has the wrong default")
    if not rls_enabled(conn, table):
        problems.append("row-level security is off")
    own_rows = f"(org_id = {CURRENT_ORG_SQL})"
    if policies(conn, table) != {("ALL", "PERMISSIVE", own_rows, own_rows)}:
        problems.append("wrong policy")
    constraints = conn.scalars(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = to_regclass(:table)"
        ),
        {"table": table},
    ).all()
    if "UNIQUE (org_id, id)" not in constraints:
        problems.append("no UNIQUE (org_id, id)")
    if "FOREIGN KEY (org_id) REFERENCES orgs(id)" not in constraints:
        problems.append("org_id is not linked to orgs")
    return problems


def links_without_org(conn: Connection) -> list[str]:
    """Links between two tables that both have org_id, but that leave it out."""
    rows = conn.execute(
        text(
            "SELECT conrelid::regclass::text AS source, pg_get_constraintdef(c.oid) AS link"
            " FROM pg_constraint c"
            " JOIN pg_attribute s ON s.attrelid = conrelid AND s.attname = 'org_id'"
            " JOIN pg_attribute t ON t.attrelid = confrelid AND t.attname = 'org_id'"
            " WHERE contype = 'f'"
        )
    )
    with_org = re.compile(r"FOREIGN KEY \(org_id, .+\) REFERENCES \w+\(org_id, .+\)")
    return [f"{row.source}: {row.link}" for row in rows if not with_org.match(row.link)]


def test_every_table_is_isolated_or_a_listed_exception(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        tables = all_tables(conn)
        problems = {t: isolation_problems(conn, t) for t in tables - set(EXCEPTIONS)}
    assert {t: p for t, p in problems.items() if p} == {}
    assert set(EXCEPTIONS) <= tables  # no exception for a table that is gone


def test_every_link_between_client_tables_includes_the_client(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        assert links_without_org(conn) == []


@pytest.mark.parametrize("table", ["audit_events", "error_events"])
def test_event_tables_have_their_own_policies(owner_engine: Engine, table: str) -> None:
    own_rows = f"(org_id = {CURRENT_ORG_SQL})"
    with owner_engine.connect() as conn:
        assert rls_enabled(conn, table)
        assert policies(conn, table) == {
            ("SELECT", "PERMISSIVE", own_rows, None),
            ("INSERT", "PERMISSIVE", None, f"(({CURRENT_ORG_SQL} IS NULL) OR {own_rows})"),
        }


@pytest.mark.parametrize(
    ("break_it", "problem"),
    [
        ("DROP TABLE things; CREATE TABLE things (id uuid)", "no org_id"),
        ("ALTER TABLE things ALTER org_id DROP NOT NULL", "org_id can be null"),
        ("ALTER TABLE things ALTER org_id DROP DEFAULT", "wrong default"),
        ("ALTER TABLE things DISABLE ROW LEVEL SECURITY", "row-level security is off"),
        ("DROP POLICY client_isolation ON things", "wrong policy"),
        ("CREATE POLICY extra ON things USING (true)", "wrong policy"),
        ("ALTER POLICY client_isolation ON things WITH CHECK (true)", "wrong policy"),
        ("ALTER TABLE things DROP CONSTRAINT uq_things_org_id_id", "no UNIQUE"),
        ("ALTER TABLE things DROP CONSTRAINT fk_things_org_id_orgs", "not linked to orgs"),
    ],
)
def test_the_table_check_notices_each_missing_step(
    owner_engine: Engine, break_it: str, problem: str
) -> None:
    with owner_engine.connect() as conn:  # never committed, so nothing is left behind
        with Operations.context(MigrationContext.configure(conn)) as op:
            op.create_table("things", sa.Column("id", sa.Uuid(), primary_key=True))
            isolate("things")
        assert isolation_problems(conn, "things") == []
        conn.execute(text(break_it))
        assert problem in " ".join(isolation_problems(conn, "things"))


def test_the_link_check_notices_a_plain_link(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        conn.execute(text("CREATE TABLE things (org_id uuid, owner_id uuid REFERENCES users (id))"))
        assert links_without_org(conn) == ["things: FOREIGN KEY (owner_id) REFERENCES users(id)"]


# ---- A client-owned table, as later migrations will make them ----


@pytest.fixture
def rows(owner_engine: Engine, org_a: UUID, org_b: UUID) -> Iterator[dict[UUID, UUID]]:
    """Test-only parents and children tables. Gives each client's parent row."""
    with owner_engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS children, parents"))
        with Operations.context(MigrationContext.configure(conn)) as op:
            for table in ("parents", "children"):
                op.create_table(
                    table,
                    sa.Column("id", sa.Uuid(), primary_key=True),
                    sa.Column("parent_id", sa.Uuid()),
                    sa.Column("note", sa.Text()),
                )
                isolate(table)
            op.create_foreign_key(
                "fk_children_parents",
                "children",
                "parents",
                ["org_id", "parent_id"],
                ["org_id", "id"],
            )
        conn.execute(text("GRANT SELECT, INSERT, UPDATE, DELETE ON parents, children TO mizan_app"))
        ids = {org_a: uuid4(), org_b: uuid4()}
        for org_id, row_id in ids.items():
            conn.execute(
                text("INSERT INTO parents (id, org_id, note) VALUES (:id, :org, 'original')"),
                {"id": row_id, "org": org_id},
            )
    yield ids
    with owner_engine.begin() as conn:
        conn.execute(text("DROP TABLE children, parents"))


VISIBLE = text("SELECT id FROM parents")
ADD_PARENT = text("INSERT INTO parents (id, org_id) VALUES (gen_random_uuid(), :org)")


def test_with_no_client_set_reads_are_empty_and_writes_refused(
    queue: Engine, rows: dict[UUID, UUID], org_a: UUID
) -> None:
    with Session(queue) as db:
        assert db.scalars(VISIBLE).all() == []
        assert db.execute(text("UPDATE parents SET note = 'x' RETURNING id")).all() == []
        assert db.execute(text("DELETE FROM parents RETURNING id")).all() == []
        with pytest.raises(ProgrammingError, match=REFUSED):
            db.execute(ADD_PARENT, {"org": org_a})
        db.rollback()
        with pytest.raises(ProgrammingError, match=REFUSED):
            db.execute(text("INSERT INTO parents (id) VALUES (gen_random_uuid())"))


def test_a_new_row_gets_the_current_client(
    queue: Engine, rows: dict[UUID, UUID], org_b: UUID
) -> None:
    with Session(queue) as db:
        scope_to_org(db, org_b)
        added = text("INSERT INTO parents (id) VALUES (gen_random_uuid()) RETURNING org_id")
        assert db.scalar(added) == org_b


def test_client_b_cannot_read_change_or_link_to_client_as_row(
    queue: Engine, owner_engine: Engine, rows: dict[UUID, UUID], org_a: UUID, org_b: UUID
) -> None:
    theirs = {"id": rows[org_a]}
    with Session(queue) as db:
        scope_to_org(db, org_b)
        for _ in range(2):  # the second time is after a commit
            assert db.scalars(VISIBLE).all() == [rows[org_b]]
            for statement in (
                "SELECT id FROM parents WHERE id = :id",
                "UPDATE parents SET note = 'x' WHERE id = :id RETURNING id",
                "DELETE FROM parents WHERE id = :id RETURNING id",
            ):
                assert db.execute(text(statement), theirs).all() == []
            db.commit()

        for refused, values in (
            (ADD_PARENT, {"org": org_a}),
            (text("UPDATE parents SET org_id = :org"), {"org": org_a}),  # give our row away
        ):
            with pytest.raises(ProgrammingError, match=REFUSED):
                db.execute(refused, values)
            db.rollback()

        link = text("INSERT INTO children (id, parent_id) VALUES (gen_random_uuid(), :id)")
        db.execute(link, {"id": rows[org_b]})
        with pytest.raises(IntegrityError, match="fk_children_parents"):
            db.execute(link, theirs)
    with owner_engine.connect() as conn:
        note = conn.scalar(text("SELECT note FROM parents WHERE id = :id"), theirs)
    assert note == "original"


# ---- Setting the client ----


@pytest.fixture
def one_connection(app_url: str) -> Iterator[Engine]:
    """A pool of one, so every session reuses the same connection."""
    engine = create_engine(app_url, pool_size=1, max_overflow=0)
    yield engine
    engine.dispose()


def current(db: Session) -> str | None:
    value: str | None = db.scalar(text("SELECT NULLIF(current_setting('app.org_id', true), '')"))
    return value


def test_client_survives_commit_and_rollback_but_not_the_session(
    one_connection: Engine, org_a: UUID, org_b: UUID
) -> None:
    pids = set()
    with Session(one_connection) as db:
        scope_to_org(db, org_a)
        assert current(db) == str(org_a)
        db.commit()
        assert current(db) == str(org_a)
        db.rollback()
        assert current(db) == str(org_a)
        pids.add(db.scalar(text("SELECT pg_backend_pid()")))
    with Session(one_connection) as db:
        assert current(db) is None
        pids.add(db.scalar(text("SELECT pg_backend_pid()")))
    with pytest.raises(ProgrammingError), Session(one_connection) as db:
        scope_to_org(db, org_a)
        db.execute(text("SELECT * FROM missing_table"))
    with Session(one_connection) as db:
        assert current(db) is None
        scope_to_org(db, org_b)
        assert current(db) == str(org_b)
        pids.add(db.scalar(text("SELECT pg_backend_pid()")))
    assert len(pids) == 1  # it really was one connection


def test_client_set_in_the_middle_of_a_transaction_applies_at_once(
    queue: Engine, rows: dict[UUID, UUID], org_a: UUID
) -> None:
    with Session(queue) as db:
        assert db.scalars(VISIBLE).all() == []  # like the login check, before the client is known
        scope_to_org(db, org_a)
        assert db.scalars(VISIBLE).all() == [rows[org_a]]


def test_setting_the_client_does_not_open_a_transaction(queue: Engine, org_a: UUID) -> None:
    with Session(queue) as db:
        scope_to_org(db, org_a)
        assert not db.in_transaction()  # a job may make a slow outbound call next


def test_a_session_cannot_switch_to_another_client(queue: Engine, org_a: UUID, org_b: UUID) -> None:
    with Session(queue) as db:
        scope_to_org(db, org_a)
        scope_to_org(db, org_a)
        with pytest.raises(RuntimeError, match="another client"):
            scope_to_org(db, org_b)
        assert current(db) == str(org_a)


# ---- Audit and error rows ----

ADD_EVENT = {
    "audit_events": "INSERT INTO audit_events (org_id, action, entity_type)"
    " VALUES (:org, 'x', 'y')",
    "error_events": "INSERT INTO error_events (org_id, source, category, error_type)"
    " VALUES (:org, 'api', 'unhandled', 'X')",
}


@pytest.mark.parametrize("table", ADD_EVENT)
def test_a_client_cannot_add_event_rows_for_another(
    queue: Engine, org_a: UUID, org_b: UUID, table: str
) -> None:
    add = text(ADD_EVENT[table])
    with Session(queue) as db:
        scope_to_org(db, org_b)
        for org in (org_a, None):
            with pytest.raises(ProgrammingError, match=REFUSED):
                db.execute(add, {"org": org})
            db.rollback()
        db.execute(add, {"org": org_b})


@pytest.mark.parametrize("table", ADD_EVENT)
def test_event_rows_added_before_login_are_read_only_by_their_client(
    queue: Engine, org_a: UUID, org_b: UUID, table: str
) -> None:
    with Session(queue) as db, db.begin():  # no client set
        db.execute(text(ADD_EVENT[table]), {"org": org_a})
        db.execute(text(ADD_EVENT[table]), {"org": None})
    count = text(f"SELECT count(*) FROM {table}")  # noqa: S608 - a fixed table name
    seen = {}
    for org in (org_a, org_b, None):
        with Session(queue) as db:
            if org:
                scope_to_org(db, org)
            seen[org] = db.scalar(count)
    assert seen == {org_a: 1, org_b: 0, None: 0}


def test_an_audit_row_cannot_name_another_clients_user(
    queue: Engine, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    user_b = add_user(owner_engine, org_b, "user-b")
    add = text(
        "INSERT INTO audit_events (org_id, actor_user_id, action, entity_type)"
        " VALUES (:org, :user, 'x', 'user')"
    )
    with Session(queue) as db:
        with pytest.raises(IntegrityError, match="fk_audit_events_org_id_actor_user_id_users"):
            db.execute(add, {"org": org_a, "user": user_b})
        db.rollback()
        with pytest.raises(IntegrityError, match="ck_audit_events_actor_has_org"):
            db.execute(add, {"org": None, "user": user_b})
        db.rollback()
        db.execute(add, {"org": org_b, "user": user_b})


def test_audit_record_works_with_and_without_a_client(
    queue: Engine, owner_engine: Engine, org_a: UUID
) -> None:
    with Session(queue) as db, db.begin():
        audit.record(db, "before.login", entity_type="user")
    with Session(queue) as db, db.begin():
        scope_to_org(db, org_a)
        audit.record(db, "after.login", entity_type="user", org_id=org_a, after={"role": "clerk"})
        assert db.scalars(select(AuditEvent.action)).all() == ["after.login"]
    with owner_engine.connect() as conn:
        found = conn.execute(text("SELECT action, before IS NULL, after FROM audit_events"))
        assert {row[0]: tuple(row[1:]) for row in found} == {
            "before.login": (True, None),
            "after.login": (True, {"role": "clerk"}),
        }


# ---- The API ----


@pytest.fixture
def broken_app(app: FastAPI) -> FastAPI:
    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError

    @app.get("/boom-for-users")
    def boom_for_users(user: CurrentUser) -> None:
        raise RuntimeError

    return app


def test_an_unhandled_api_error_is_saved_logged_in_or_out(
    broken_app: FastAPI, queue: Engine, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    add_user(owner_engine, org_a, "user-a")
    with TestClient(broken_app) as client:
        assert client.get("/boom").status_code == 500
        log_in(client, "user-a")
        assert client.get("/boom-for-users").status_code == 500
    with owner_engine.connect() as conn:
        found = conn.execute(text("SELECT route, org_id FROM error_events"))
        assert {tuple(row) for row in found} == {("/boom", None), ("/boom-for-users", org_a)}
    for org, expected in ((org_a, ["/boom-for-users"]), (org_b, [])):
        with Session(queue) as db:
            scope_to_org(db, org)
            assert db.scalars(select(ErrorEvent.route)).all() == expected


def test_failed_login_for_an_unknown_user_is_401_and_audited(
    client: TestClient, queue: Engine, owner_engine: Engine
) -> None:
    body = {"username": "nobody", "password": "wrong"}
    assert client.post("/api/v1/auth/login", json=body).status_code == 401
    with owner_engine.connect() as conn:
        row = conn.execute(text("SELECT action, org_id, actor_user_id FROM audit_events")).one()
    assert tuple(row) == ("auth.login_failed", None, None)


def test_user_list_shows_only_the_callers_client(
    client: TestClient, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    add_user(owner_engine, org_a, "user-a")
    add_user(owner_engine, org_b, "user-b")
    log_in(client, "user-b")
    assert [u["username"] for u in client.get("/api/v1/users").json()] == ["user-b"]


def test_each_request_runs_as_the_logged_in_users_client(
    app: FastAPI, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    """The user list filters by client itself, so it can't show that this step is missing."""

    @app.get("/current-client")
    def current_client(user: CurrentUser, db: Db) -> str | None:
        org_id: str | None = db.scalar(text("SELECT current_setting('app.org_id', true)"))
        return org_id

    add_user(owner_engine, org_a, "user-a")
    add_user(owner_engine, org_b, "user-b")
    with TestClient(app) as client:
        for username, org_id in (("user-a", org_a), ("user-b", org_b)):
            log_in(client, username)
            assert client.get("/current-client").json() == str(org_id)


def test_another_clients_google_connection_is_never_seen_or_used(
    app: FastAPI, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    fake = FakeGoogle()
    app.state.google = fake.google
    user_a = add_user(owner_engine, org_a, "admin-a")
    add_user(owner_engine, org_b, "admin-b")
    with Session(owner_engine) as db, db.begin():
        db.add(
            OauthCredential(
                org_id=org_a, status="connected", account_id="1", account_email=ACCOUNT,
                refresh_token_encrypted=fake.google.encrypt(REFRESH_TOKEN), connected_by=user_a,
            )
        )  # fmt: skip
    google = "/api/v1/integrations/google"
    with TestClient(app) as client:
        log_in(client, "admin-b")
        found = client.get(google).json()
        assert (found["state"], found["account"]) == ("not_connected", None)
        assert client.get("/api/v1/integrations/tracker").json() is None
        link = client.post("/api/v1/integrations/tracker/link", headers=csrf(client))
        assert link.status_code == 409
        done = client.post(f"{google}/disconnect", headers=csrf(client))
        assert done.status_code == 409
        log_in(client, "admin-a")
        assert client.get(google).json()["account"] == ACCOUNT
    assert fake.calls == []


def test_a_section_or_embedding_cannot_belong_to_another_clients_document(
    queue: Engine, org_a: UUID, org_b: UUID
) -> None:
    add_document = text(
        "INSERT INTO documents (doc_type, sha256, file_name, byte_size, page_count)"
        " VALUES ('policy', 'x', 'x', 1, 1) RETURNING id"
    )
    add_chunk = text(
        "INSERT INTO text_chunks (document_id, chunker_version, position, page_no, title, heading,"
        " text, document_version, valid_from, vendor_id)"
        " VALUES (:document, 'x', 1, 1, 'x', 'x', 'x', 1, '2026-04-01', :vendor) RETURNING id"
    )
    add_embedding = text(
        "INSERT INTO chunk_embeddings (chunk_id, model, dimensions, text_format, text_hash,"
        " embedding) VALUES (:chunk, 'x', 1024, 'x', 'x', array_fill(1, ARRAY[1024])::vector)"
    )
    add_vendor = text("INSERT INTO vendors (name) VALUES ('x') RETURNING id")
    add_call = text(
        "INSERT INTO embedding_calls (document_id, purpose, provider, model, text_format, texts,"
        " status, cost_usd, is_worst_case, price_version)"
        " VALUES (:document, 'document', 'x', 'x', 'x', 1, 'ok', 0, false, 'x')"
    )
    with Session(queue) as db, db.begin():
        scope_to_org(db, org_a)
        document, vendor = db.scalar(add_document), db.scalar(add_vendor)
        chunk = db.scalar(add_chunk, {"document": document, "vendor": vendor})
        db.execute(add_embedding, {"chunk": chunk})
        db.execute(add_call, {"document": document})
    with Session(queue) as db:
        scope_to_org(db, org_b)
        for table in ("text_chunks", "chunk_embeddings", "embedding_calls"):
            assert db.scalar(text(f"SELECT count(*) FROM {table}")) == 0  # noqa: S608
        own = db.scalar(add_document)
        db.commit()
        for link, values in (
            (add_chunk, {"document": document, "vendor": None}),
            (add_chunk, {"document": own, "vendor": vendor}),
            (add_embedding, {"chunk": chunk}),
            (add_call, {"document": document}),
        ):
            with pytest.raises(IntegrityError, match="fk_"):
                db.execute(link, values)
            db.rollback()


def test_an_explanation_cannot_belong_to_another_clients_result(
    queue: Engine, org_a: UUID, org_b: UUID
) -> None:
    ours = add_read(queue, "D19/invoice", org_a), add_read(queue, "D19/invoice", org_b)
    for org in (org_a, org_b):
        with Session(queue) as db, db.begin():
            scope_to_org(db, org)
            add_default_policy(db)
    check_all(queue)
    ids = []
    for org, document in zip((org_a, org_b), ours, strict=True):
        with Session(queue) as db:
            scope_to_org(db, org)
            ids.append(
                db.execute(
                    select(Invoice.id, ReconciliationRun.id)
                    .join(ReconciliationRun, ReconciliationRun.invoice_id == Invoice.id)
                    .where(Invoice.document_id == document)
                ).one()
            )
    (invoice_a, run_a), (invoice_b, run_b) = ids
    with Session(queue) as db, db.begin():
        scope_to_org(db, org_a)
        db.add(Investigation(invoice_id=invoice_a, run_id=run_a, state="waiting"))
    with Session(queue) as db:
        scope_to_org(db, org_b)
        assert db.scalars(select(Investigation)).all() == []
        for invoice, run in ((invoice_a, run_b), (invoice_b, run_a)):
            db.add(Investigation(invoice_id=invoice, run_id=run, state="waiting"))
            with pytest.raises(IntegrityError, match="fk_"):
                db.flush()
            db.rollback()


# ---- The queue and the worker ----


def test_the_same_job_key_works_for_two_clients(queue: Engine, org_a: UUID, org_b: UUID) -> None:
    with Session(queue) as db, db.begin():
        added = [
            jobs.enqueue(db, "extract", {}, org_id=org, key="k") for org in (org_a, org_b, org_a)
        ]
    assert added == [True, True, False]
    with Session(queue) as db:
        assert set(db.scalars(select(Job.org_id))) == {org_a, org_b}


def test_one_clients_crashed_job_does_not_stop_another_clients_job(
    queue: Engine, owner_engine: Engine, org_a: UUID, org_b: UUID
) -> None:
    job_a, job_b = uuid4(), uuid4()
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO jobs (id, org_id, type, payload, idempotency_key, status, attempts,"
                " max_attempts, locked_until) VALUES"
                " (:a, :org_a, 'extract', '{}', 'k', 'running', 5, 5, now() - interval '1 min'),"
                " (:b, :org_b, 'extract', '{}', 'k', 'queued', 0, 5, NULL)"
            ),
            {"a": job_a, "org_a": org_a, "b": job_b, "org_b": org_b},
        )

    claimed = jobs.claim(queue, LEASES)

    assert claimed is not None
    assert (claimed.id, claimed.org_id) == (job_b, org_b)
    with owner_engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM jobs WHERE id = :a"), {"a": job_a}) == "failed"
        event = conn.execute(text("SELECT org_id, error_type FROM error_events")).one()
    assert tuple(event) == (org_a, "WorkerCrashed")


def test_a_handler_that_raises_leaves_the_job_failed_with_one_error_row(
    queue: Engine, owner_engine: Engine, org_a: UUID
) -> None:
    def broken(db: Session, job: ClaimedJob) -> None:
        raise ValueError

    add_job(queue, org_id=org_a)
    worker.run_once(queue, {"extract": JobType(broken, timedelta(minutes=5))})
    with owner_engine.connect() as conn:
        assert conn.scalars(text("SELECT status FROM jobs")).all() == ["failed"]
        event = conn.execute(text("SELECT org_id, error_type FROM error_events")).one()
    assert tuple(event) == (org_a, "ValueError")


def test_the_worker_runs_each_job_as_its_own_client(
    queue: Engine, rows: dict[UUID, UUID], org_a: UUID, org_b: UUID
) -> None:
    order = [org_a, org_b, org_a, org_b]
    seen = []

    def handler(db: Session, job: ClaimedJob) -> None:
        visible = list(db.scalars(VISIBLE))
        db.commit()  # and still the right client afterwards
        seen.append((job.org_id, visible, list(db.scalars(VISIBLE))))

    for n, org in enumerate(order):
        add_job(queue, f"k{n}", org_id=org)
    while worker.run_once(queue, {"extract": JobType(handler, timedelta(minutes=5))}):
        pass
    assert seen == [(org, [rows[org]], [rows[org]]) for org in order]
