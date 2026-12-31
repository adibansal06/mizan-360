"""The three groups of test files that CI runs at the same time, each with its own database.

    uv run pytest $(uv run python -m tests.ci_groups 1)

A new test file belongs in one group; without it every group stops. They should take about the same
time. Locally `uv run pytest` still runs everything.
"""

import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

TESTS = Path(__file__).parent

GROUPS: dict[str, tuple[str, ...]] = {
    "1": (
        "test_ask_agent.py",
        "test_questions.py",
        "test_ask_tools.py",
        "test_cases.py",
        "test_ci_groups.py",
        "test_config.py",
        "test_database_role.py",
        "test_decisions.py",
        "test_documents.py",
        "test_duplicates.py",
        "test_email_drafts.py",
        "test_engine.py",
        "test_eval.py",
        "test_gemini.py",
        "test_google_connection.py",
        "test_local_data.py",
        "test_logging.py",
        "test_history.py",
        "test_limits.py",
        "test_ops.py",
        "test_metrics.py",
        "test_password.py",
        "test_migrations.py",
        "test_openapi.py",
        "test_outcomes.py",
        "test_paying_twice.py",
        "test_policy.py",
        "test_practice.py",
        "test_search.py",
        "test_worker.py",
    ),
    "2": (
        "test_analysis.py",
        "test_ask_check.py",
        "test_ask_help.py",
        "test_blank_pages.py",
        "test_corrections.py",
        "test_damage.py",
        "test_damage_header.py",
        "test_dataset.py",
        "test_email_text.py",
        "test_email_eval.py",
        "test_embeddings.py",
        "test_every_rule.py",
        "test_external.py",
        "test_frontend.py",
        "test_ingest.py",
        "test_investigation_check.py",
        "test_investigation_questions.py",
        "test_isolation.py",
        "test_jobs.py",
        "test_parse.py",
        "test_photos.py",
        "test_policies.py",
        "test_policy_pages.py",
        "test_practice_scans.py",
        "test_reading.py",
        "test_retrieval_eval.py",
        "test_runs.py",
        "test_seed.py",
        "test_sync.py",
        "test_tracker.py",
    ),
    "3": (
        "test_api_base.py",
        "test_auth.py",
        "test_check.py",
        "test_clear_and_approve.py",
        "test_document_jobs.py",
        "test_document_type.py",
        "test_email_sending.py",
        "test_identity.py",
        "test_investigation_eval.py",
        "test_ask_eval.py",
        "test_investigation_evidence.py",
        "test_investigations.py",
        "test_pictures.py",
        "test_policy_documents.py",
        "test_row_proof.py",
        "test_scans.py",
        "test_sums.py",
        "test_timing_sets.py",
        "test_vendor_corrections.py",
        "test_vendors.py",
        "test_words.py",
    ),
}


def files_here() -> list[str]:
    """The files that pytest finds by itself."""
    found = {*TESTS.rglob("test_*.py"), *TESTS.rglob("*_test.py")}
    return sorted(path.relative_to(TESTS).as_posix() for path in found)


def problems(files: Iterable[str], groups: Mapping[str, tuple[str, ...]]) -> list[str]:
    listed = [name for names in groups.values() for name in names]
    found = []
    for name in sorted({*files, *listed}):
        if name not in files:
            found.append(f"{name} doesn't exist")
        elif name not in listed:
            found.append(f"{name} is in no group")
        elif listed.count(name) > 1:
            found.append(f"{name} is in {listed.count(name)} groups")
    return found


def main(arguments: list[str]) -> None:
    if wrong := problems(files_here(), GROUPS):
        sys.exit("tests/ci_groups.py: " + ", ".join(wrong))
    if len(arguments) != 1 or arguments[0] not in GROUPS:
        sys.exit(f"Name one group: {', '.join(GROUPS)}")
    print("\n".join(f"tests/{name}" for name in GROUPS[arguments[0]]))


if __name__ == "__main__":
    main(sys.argv[1:])
