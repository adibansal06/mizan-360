import pytest
from alembic import command
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import ProgrammingError

from mizan.migrations.config import alembic_config
from mizan.policy_config import DEFAULT_POLICY


def test_upgrade_from_empty_creates_extensions_and_tables(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        extensions = set(conn.scalars(text("SELECT extname FROM pg_extension")))
    assert {"vector", "pg_trgm"} <= extensions
    assert {
        "orgs",
        "users",
        "sessions",
        "login_attempts",
        "audit_events",
        "error_events",
        "jobs",
        "documents",
        "document_blobs",
        "document_pages",
    } <= set(inspect(owner_engine).get_table_names())


def test_models_and_migrations_agree(owner_url: str) -> None:
    command.check(alembic_config(owner_url))  # raises if a migration is missing


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
        "UPDATE users SET role = 'admin'",
        "DELETE FROM users",
        "UPDATE error_events SET error_type = 'x'",
        "DELETE FROM error_events",
        "TRUNCATE error_events",
        "DELETE FROM jobs",
        "TRUNCATE jobs",
        "DELETE FROM documents",
        "UPDATE document_blobs SET content = 'x'",
        "DELETE FROM document_blobs",
        "UPDATE document_pages SET text = 'x'",
        "DELETE FROM document_pages",
        "DROP TABLE error_events",
        "CREATE TABLE sneaky (id int)",
    ],
)
def test_app_role_cannot_rewrite_history_or_change_tables(app_url: str, statement: str) -> None:
    engine = create_engine(app_url)
    with engine.connect() as conn, pytest.raises(ProgrammingError, match=r"permission|must be own"):
        conn.execute(text(statement))
    engine.dispose()


def test_0005_can_be_undone_and_applied_again(second_database: str) -> None:
    config = alembic_config(second_database)
    command.upgrade(config, "head")
    command.downgrade(config, "0004")
    engine = create_engine(second_database)
    assert not {"documents", "document_pages"} & set(inspect(engine).get_table_names())
    engine.dispose()
    command.upgrade(config, "head")


def test_0006_has_pages_saved_without_words_read_again(second_database: str) -> None:
    """The app can't change a saved page, so the migration removes it and queues its document."""
    config = alembic_config(second_database)
    command.upgrade(config, "0005")
    engine = create_engine(second_database)
    with engine.begin() as conn:
        org = conn.scalar(text("INSERT INTO orgs (name) VALUES ('A') RETURNING id"))
        for status, reason, job in (
            ("processing", None, "done"),
            ("failed", "damaged_file", "failed"),
        ):
            document = conn.scalar(
                text(
                    "INSERT INTO documents (org_id, doc_type, status, failure_reason, sha256,"
                    " file_name, byte_size, page_count)"
                    " VALUES (:org, 'invoice', :status, :reason, :status, 'x.pdf', 1, 1)"
                    " RETURNING id"
                ),
                {"org": org, "status": status, "reason": reason},
            )
            conn.execute(
                text(
                    "INSERT INTO document_pages (org_id, document_id, page_no, text, image)"
                    " VALUES (:org, :document, 1, 'x', 'x')"
                ),
                {"org": org, "document": document},
            )
            conn.execute(
                text(
                    "INSERT INTO jobs (org_id, type, payload, idempotency_key, status, attempts)"
                    " VALUES (:org, 'ingest', '{}', :key, :job, 5)"
                ),
                {"org": org, "key": f"ingest:{document}", "job": job},
            )
    command.upgrade(config, "0006")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM document_pages")) == 0
        assert conn.execute(text("SELECT status FROM documents ORDER BY 1")).scalars().all() == [
            "failed",  # waits for someone to press Retry, as before
            "uploaded",
        ]
        jobs = conn.execute(text("SELECT status, max_attempts > attempts FROM jobs ORDER BY 1"))
        assert [tuple(row) for row in jobs] == [("failed", False), ("queued", True)]
    engine.dispose()
    command.downgrade(config, "0005")
    command.upgrade(config, "head")


def test_0007_continues_documents_that_stopped_before_the_ai_step(second_database: str) -> None:
    config = alembic_config(second_database)
    command.upgrade(config, "0006")
    engine = create_engine(second_database)
    with engine.begin() as conn:
        org = conn.scalar(text("INSERT INTO orgs (name) VALUES ('A') RETURNING id"))
        conn.execute(
            text(
                "INSERT INTO documents (org_id, doc_type, status, sha256, file_name, byte_size,"
                " page_count) VALUES (:org, 'invoice', 'processing', 'x', 'x.pdf', 1, 1)"
            ),
            {"org": org},
        )
        conn.execute(
            text(
                "INSERT INTO jobs (org_id, type, payload, idempotency_key, status, attempts)"
                " VALUES (:org, 'ingest', '{}', 'k', 'done', 5)"
            ),
            {"org": org},
        )
    command.upgrade(config, "0007")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM documents")) == "uploaded"
        job = conn.execute(text("SELECT status, max_attempts > attempts FROM jobs")).one()
        assert tuple(job) == ("queued", True)
    engine.dispose()


def test_0008_gives_every_existing_client_the_default_policy(second_database: str) -> None:
    config = alembic_config(second_database)
    command.upgrade(config, "0007")
    engine = create_engine(second_database)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO orgs (name) VALUES ('A'), ('B')"))
    command.upgrade(config, "head")
    with engine.connect() as conn:
        found = conn.execute(
            text("SELECT version, is_system_default, created_by, params FROM rule_configs")
        ).all()
    # Today a new client gets the same. If the defaults change later, only the seed's change.
    assert [tuple(row) for row in found] == [(1, True, None, DEFAULT_POLICY)] * 2
    command.downgrade(config, "0007")
    command.upgrade(config, "head")
    engine.dispose()


# ---- 0004 on a database that already has jobs ----


def _upgrade_with_jobs(url: str, org_count: int) -> Engine:
    """Stop at 0003, add clients and two jobs, then upgrade to 0004."""
    config = alembic_config(url)
    command.upgrade(config, "0003")
    engine = create_engine(url)
    with engine.begin() as conn:
        for n in range(org_count):
            conn.execute(text("INSERT INTO orgs (name) VALUES (:name)"), {"name": f"Client {n}"})
        conn.execute(
            text(
                "INSERT INTO jobs (type, payload, idempotency_key)"
                " VALUES ('x', '{}', '1'), ('x', '{}', '2')"
            )
        )
    command.upgrade(config, "0004")
    return engine


def test_0004_gives_existing_jobs_to_the_only_client(second_database: str) -> None:
    engine = _upgrade_with_jobs(second_database, org_count=1)
    with engine.connect() as conn:
        filled = "SELECT count(*) FROM jobs JOIN orgs ON orgs.id = jobs.org_id"
        assert conn.scalar(text(filled)) == 2
    engine.dispose()
    command.downgrade(alembic_config(second_database), "0003")  # and back again
    command.upgrade(alembic_config(second_database), "head")


@pytest.mark.parametrize("org_count", [0, 2])
def test_0004_stops_if_it_cannot_tell_whose_jobs_they_are(
    second_database: str, org_count: int
) -> None:
    with pytest.raises(RuntimeError, match=f"found {org_count}"):
        _upgrade_with_jobs(second_database, org_count)
    engine = create_engine(second_database)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0003"
        assert conn.scalar(text("SELECT count(*) FROM jobs")) == 2
    assert "org_id" not in {c["name"] for c in inspect(engine).get_columns("jobs")}
    engine.dispose()


def test_0011_says_that_older_pages_have_their_text_from_the_file(second_database: str) -> None:
    config = alembic_config(second_database)
    command.upgrade(config, "0010")
    engine = create_engine(second_database)
    with engine.begin() as conn:
        org = conn.scalar(text("INSERT INTO orgs (name) VALUES ('A') RETURNING id"))
        document = conn.scalar(
            text(
                "INSERT INTO documents (org_id, doc_type, sha256, file_name, byte_size, page_count)"
                " VALUES (:org, 'invoice', 'x', 'x.pdf', 1, 1) RETURNING id"
            ),
            {"org": org},
        )
        conn.execute(
            text(
                "INSERT INTO document_pages (org_id, document_id, page_no, text, words, image)"
                " VALUES (:org, :document, 1, 'x', '[]', 'x')"
            ),
            {"org": org, "document": document},
        )
    command.upgrade(config, "0011")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT text_source FROM document_pages")) == "file"
    engine.dispose()
    command.downgrade(config, "0010")
    command.upgrade(config, "head")


def test_0020_reads_refused_scans_again_and_nothing_else(second_database: str) -> None:
    """Uploading the same file again only finds the refused document, and Retry isn't offered."""
    config = alembic_config(second_database)
    command.upgrade(config, "0019")
    engine = create_engine(second_database)
    reasons = {"refused": "unreadable_scan", "crashed": "scan_failed", "read": None}
    with engine.begin() as conn:
        org = conn.scalar(text("INSERT INTO orgs (name) VALUES ('A') RETURNING id"))
        for name, reason in reasons.items():
            values = {"org": org, "name": name, "reason": reason}
            values["status"] = "failed" if reason else "needs_review"
            values["job"] = "failed" if reason else "done"
            values["id"] = conn.scalar(
                text(
                    "INSERT INTO documents (org_id, doc_type, sha256, file_name, byte_size,"
                    " page_count, status, failure_reason)"
                    " VALUES (:org, 'invoice', :name, :name, 1, 1, :status, :reason) RETURNING id"
                ),
                values,
            )
            conn.execute(
                text(
                    "INSERT INTO document_pages (org_id, document_id, page_no, text, text_source,"
                    " words, image) VALUES (:org, :id, 1, '', 'file', '[]', 'x')"
                ),
                values,
            )
            conn.execute(
                text(
                    "INSERT INTO jobs (org_id, type, payload, idempotency_key, status, attempts,"
                    " max_attempts) VALUES (:org, 'ingest', jsonb_build_object('document_id',"
                    " CAST(:id AS text)), 'ingest:' || :id, :job, 1, 5)"
                ),
                values | {"id": str(values["id"])},
            )
    command.upgrade(config, "0020")
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT d.file_name, d.status, d.failure_reason, j.status, count(p.id)"
                " FROM documents d JOIN jobs j ON j.payload->>'document_id' = d.id::text"
                " LEFT JOIN document_pages p ON p.document_id = d.id"
                " GROUP BY 1, 2, 3, 4 ORDER BY 1"
            )
        )
        assert [tuple(row) for row in found] == [
            ("crashed", "failed", "scan_failed", "failed", 1),
            ("read", "needs_review", None, "done", 1),
            ("refused", "uploaded", None, "queued", 0),
        ]
    engine.dispose()
    command.downgrade(config, "0019")
    command.upgrade(config, "head")
