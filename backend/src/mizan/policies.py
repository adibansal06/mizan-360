"""The customer's policy documents: loaded once, cut into sections, and embedded by a job.

Run with: uv run python -m mizan.policies (safe to run again)
"""

import argparse
import hashlib
import json
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from mizan import audit, embedding_calls, jobs, pdf, vendors
from mizan.chunks import CHUNKER_VERSION, Section, cut
from mizan.config import REPO_ROOT, Settings, get_settings
from mizan.db import make_engine, scope_to_org
from mizan.embedding_calls import NotConfigured
from mizan.embeddings import KIND, MAX_TOKENS, Embedder, as_document, most_tokens, text_hash
from mizan.external import CallFailed
from mizan.extraction.parse import Unreadable, pan_of, to_value
from mizan.jobs import ClaimedJob, JobFailed
from mizan.llm_calls import BudgetExceeded
from mizan.models import ChunkEmbedding, Document, Job, Org, TextChunk, Vendor
from mizan.seed import CLIENTS
from mizan.storage import blobs

JOB = "embed_policy"
WAIT = timedelta(minutes=15)  # after five attempts in a row have failed

# ---- The files ----


@dataclass(frozen=True)
class PolicyFile:
    file_name: str
    title: str
    version: int
    valid_from: date
    valid_to: date | None
    is_for_one_vendor: bool
    sha256: str
    content: bytes


def read_folder(folder: Path) -> list[PolicyFile]:
    """The documents of manifest.json. Stops if one of them isn't exactly the file it names."""
    listed = json.loads((folder / "manifest.json").read_text("utf-8"))["documents"]
    files = []
    for entry in listed:
        path = folder / entry["file"]
        if path.parent != folder or not path.is_file():
            raise SystemExit(f"{entry['file']} is missing. Nothing was loaded")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise SystemExit(f"{entry['file']} isn't the file in manifest.json. Nothing was loaded")
        until = entry["effective_to"]
        files.append(
            PolicyFile(
                file_name=entry["file"],
                title=entry["title"],
                version=entry["version"],
                valid_from=date.fromisoformat(entry["effective_from"]),
                valid_to=date.fromisoformat(until) if until else None,
                is_for_one_vendor=entry["vendor"] is not None,
                sha256=entry["sha256"],
                content=content,
            )
        )
    return files


# ---- Saving one ----


def job_key(document_id: UUID) -> str:
    """Another model, size, text format or way of cutting is new work."""
    return ":".join([JOB, str(document_id), CHUNKER_VERSION, *map(str, KIND)])


def add(db: Session, org_id: UUID, file: PolicyFile) -> bool:
    """In the caller's transaction. False: it is already there."""
    lines = pdf.read_lines(file.content)
    sections = cut(lines)
    if not sections:
        raise SystemExit(f"{file.file_name} has no numbered headings, or no text of its own")
    if any(most_tokens(_sent(file.title, each)) > MAX_TOKENS for each in sections):
        raise SystemExit(f"{file.file_name} has a section that is too long to embed whole")
    document_id = db.scalar(
        insert(Document)
        .values(
            doc_type="policy",
            status="extracted",
            sha256=file.sha256,
            file_name=file.file_name,
            byte_size=len(file.content),
            page_count=pdf.count_pages(file.content),
        )
        .on_conflict_do_nothing(index_elements=[Document.org_id, Document.sha256])
        .returning(Document.id)
    )
    is_new = document_id is not None
    if document_id is None:
        known = db.scalars(select(Document).where(Document.sha256 == file.sha256)).one()
        if known.doc_type != "policy":
            raise SystemExit(f"{file.file_name} was uploaded before as another type of document")
        document_id = known.id
    else:
        blobs.put(db, document_id, file.content)
        audit.record(
            db, "policy.loaded", entity_type="document", entity_id=document_id, org_id=org_id,
            after={"title": file.title, "version": file.version},
        )  # fmt: skip
    already_cut = exists().where(
        TextChunk.document_id == document_id, TextChunk.chunker_version == CHUNKER_VERSION
    )
    if not db.scalar(select(already_cut)):
        vendor_id = _vendor(db, org_id, file, sections) if file.is_for_one_vendor else None
        for position, section in enumerate(sections, start=1):
            db.add(
                TextChunk(
                    document_id=document_id, chunker_version=CHUNKER_VERSION, position=position,
                    page_no=section.page_no, title=file.title, heading=section.heading,
                    text=section.text, document_version=file.version, valid_from=file.valid_from,
                    valid_to=file.valid_to, vendor_id=vendor_id,
                )
            )  # fmt: skip
        db.flush()
    key = job_key(document_id)
    if not jobs.enqueue(db, JOB, {"document_id": str(document_id)}, org_id=org_id, key=key):
        jobs.retry(db, org_id=org_id, key=key)  # only if it failed
    return is_new


def _vendor(db: Session, org_id: UUID, file: PolicyFile, sections: list[Section]) -> UUID:
    """The vendor whose GSTIN the agreement prints. An unknown one is added as unverified, as for
    any other document, so its first invoice finds it. It stays for a person to confirm."""
    gstins = set()
    for word in re.findall(r"\b[0-9A-Z]{15}\b", " ".join(section.text for section in sections)):
        with suppress(Unreadable):
            gstins.add(to_value("gstin", word))
    if len(gstins) != 1:
        raise SystemExit(f"{file.file_name} is for one vendor, but doesn't print exactly one GSTIN")
    [gstin] = gstins
    vendors.lock(db, org_id)
    known = vendors.by_identifier(db, "gstin", gstin)
    known = known or vendors.by_identifier(db, "pan", pan_of(gstin))
    if known is not None:
        return known.id
    # "Supply Agreement: Example Pvt. Ltd."
    vendor = Vendor(name=file.title.partition(": ")[2] or None)
    db.add(vendor)
    db.flush()
    vendors.add_identifier(db, vendor, "pan", pan_of(gstin))
    vendors.add_identifier(db, vendor, "gstin", gstin)
    audit.record(
        db, "vendor.created", entity_type="vendor", entity_id=vendor.id, org_id=org_id,
        after={"from": "policy"},
    )  # fmt: skip
    return vendor.id


# ---- The job ----


def of_this_kind() -> ColumnElement[bool]:
    """Only these embeddings may be compared with one another."""
    return (
        (ChunkEmbedding.model == KIND.model)
        & (ChunkEmbedding.dimensions == KIND.dimensions)
        & (ChunkEmbedding.text_format == KIND.text_format)
    )


def is_embedded() -> ColumnElement[bool]:
    return exists().where(ChunkEmbedding.chunk_id == TextChunk.id, of_this_kind())


def _sent(title: str, section: Section | TextChunk) -> str:
    return as_document(title, section.heading, section.text)


def embed_sections(db: Session, job: ClaimedJob, embedder: Embedder) -> None:
    """Every section of one document that has no embedding yet, in one call."""
    document_id = UUID(job.payload["document_id"])
    missing = {
        chunk.id: _sent(chunk.title, chunk)
        for chunk in db.scalars(
            select(TextChunk)
            .where(
                TextChunk.document_id == document_id,
                TextChunk.chunker_version == CHUNKER_VERSION,
                ~is_embedded(),
            )
            .order_by(TextChunk.position)
        )
    }
    hashes = {text_hash(text): text for text in missing.values()}
    # The same words in another document, such as the next version of a policy.
    known = dict(
        db.execute(
            select(ChunkEmbedding.text_hash, ChunkEmbedding.id).where(
                ChunkEmbedding.text_hash.in_(hashes), of_this_kind()
            )
        ).all()
    )
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - for the type checker
    db.commit()  # no transaction stays open during the call

    new = {hashed: text for hashed, text in hashes.items() if hashed not in known}
    vectors = {}
    if new:
        try:
            answer = embedding_calls.embed(
                engine, job.org_id, embedder, list(new.values()), "document", document_id
            )
        except NotConfigured:
            raise JobFailed("ai_not_configured") from None
        except BudgetExceeded:
            raise JobFailed("budget_exceeded") from None
        except CallFailed:
            raise JobFailed("ai_unavailable") from None
        vectors = dict(zip(new, answer, strict=True))

    jobs.hold(db, job)
    for chunk_id, text in missing.items():
        hashed = text_hash(text)
        embedding = vectors.get(hashed) or (
            select(ChunkEmbedding.embedding)
            .where(ChunkEmbedding.id == known[hashed])
            .scalar_subquery()
        )
        db.execute(
            insert(ChunkEmbedding)
            .values(chunk_id=chunk_id, **KIND._asdict(), text_hash=hashed, embedding=embedding)
            .on_conflict_do_nothing()
        )


def try_again_later(db: Session, job: ClaimedJob, reason: str) -> None:
    """After the last attempt. The search by words works meanwhile. A missing key needs a restart
    of the worker, which queues it too, and a fault of ours needs a person."""
    if reason in ("ai_unavailable", "budget_exceeded"):
        key = job_key(UUID(job.payload["document_id"]))
        jobs.retry(db, org_id=job.org_id, key=key, wait=WAIT)


def retry_failed(engine: Engine) -> int:
    """When the worker starts, perhaps with a key that was missing before."""
    with Session(engine) as db, db.begin():
        failed = db.execute(
            select(Job.org_id, Job.idempotency_key).where(Job.type == JOB, Job.status == "failed")
        ).all()
        return sum(jobs.retry(db, org_id=org_id, key=key) for org_id, key in failed)


# ---- The command ----


def load(settings: Settings, folder: Path, client: str) -> list[str]:
    """The names of the files it added. All of them are saved, or none."""
    files = read_folder(folder)
    engine = make_engine(settings)
    try:
        with Session(engine) as db:
            org_id = db.scalar(select(Org.id).where(Org.name == client))
        if org_id is None:
            raise SystemExit("There is no such client. Create the demo users first: mizan.seed")
        with Session(engine) as db, db.begin():
            scope_to_org(db, org_id)
            return [file.file_name for file in files if add(db, org_id, file)]
    finally:
        engine.dispose()


def main() -> None:
    default = REPO_ROOT / "eval" / "datasets" / "policies" if REPO_ROOT else None
    parser = argparse.ArgumentParser(prog="mizan.policies")
    parser.add_argument("--folder", type=Path, default=default, required=default is None)
    parser.add_argument("--client", default=next(iter(CLIENTS)))
    args = parser.parse_args()
    added = load(get_settings(), args.folder, args.client)
    print("Loaded:", ", ".join(added) or "nothing new (they are already there)")
    if added:
        print("The worker makes the embeddings. Until then the search finds by words only")


if __name__ == "__main__":
    main()
