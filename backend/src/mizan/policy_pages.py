"""The customer's policies over the API: see them, read them, and search them."""

from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from mizan import policies, search
from mizan.auth import Principal, require
from mizan.chunks import CHUNKER_VERSION
from mizan.db import Db
from mizan.errors import ApiError, error_responses
from mizan.models import TextChunk, Vendor
from mizan.policy import Permission
from mizan.search import MAX_QUESTION, Way

router = APIRouter(prefix="/api/v1/policies", tags=["policies"])

Reader = Annotated[Principal, Depends(require(Permission.READ_RECORDS))]


class PolicyState(StrEnum):
    VALID = "valid"
    OLD = "old"
    COMING = "coming"


class PolicyVendorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str | None


class PolicyOut(BaseModel):
    id: UUID
    title: str
    version: int
    valid_from: date
    valid_to: date | None = Field(description="The last day. Null: no end.")
    state: PolicyState = Field(
        description="Today, in India. An `old` one still counts for an invoice that was checked in"
        " its time."
    )
    vendor: PolicyVendorOut | None = Field(description="Null: it is for every vendor.")
    section_count: int
    found_by_meaning: bool = Field(
        description="False: the embeddings aren't there yet. Until they are, every search that"
        " covers this document is by words only."
    )


class PolicyList(BaseModel):
    items: list[PolicyOut]


class SectionOut(BaseModel):
    page: int
    heading: str
    text: str = Field(description="Exactly as in the document, one paragraph on each line.")


class PolicyDetail(PolicyOut):
    sections: list[SectionOut]


class SearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=MAX_QUESTION, pattern=r"^[^\x00]*$"
        ),
    ]
    vendor_id: UUID | None = Field(
        default=None,
        description="Also search this vendor's own documents. Null: only general ones.",
    )
    checked_on: date | None = Field(
        default=None,
        description="The day on which Mizan checked the invoice, not the date printed on it. The"
        " version that was valid on this day is searched. Null: today, in India.",
    )


class FoundOut(SectionOut):
    policy_id: UUID
    title: str
    version: int
    vendor: PolicyVendorOut | None
    found_by: Way


class SearchOut(BaseModel):
    sections: list[FoundOut] = Field(
        description="The best first, at most five. Empty: nothing suitable was found."
    )
    keyword_only: bool = Field(
        description="True: the search by meaning didn't work this time, so sections that say the"
        " same in other words may be missing."
    )
    checked_on: date = Field(description="The day that was used.")


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def _state(chunk: TextChunk) -> PolicyState:
    day = today()
    if chunk.valid_from > day:
        return PolicyState.COMING
    is_over = chunk.valid_to is not None and chunk.valid_to < day
    return PolicyState.OLD if is_over else PolicyState.VALID


def _vendor(db: Session, vendor_id: UUID | None) -> PolicyVendorOut | None:
    return PolicyVendorOut.model_validate(db.get_one(Vendor, vendor_id)) if vendor_id else None


def _policy(db: Session, chunks: Sequence[tuple[TextChunk, bool]]) -> PolicyOut:
    first = chunks[0][0]
    return PolicyOut(
        id=first.document_id,
        title=first.title,
        version=first.document_version,
        valid_from=first.valid_from,
        valid_to=first.valid_to,
        state=_state(first),
        vendor=_vendor(db, first.vendor_id),
        section_count=len(chunks),
        found_by_meaning=all(embedded for _, embedded in chunks),
    )


_SECTIONS = (
    select(TextChunk, policies.is_embedded())
    .where(TextChunk.chunker_version == CHUNKER_VERSION)
    .order_by(TextChunk.position)
)


@router.get("", summary="List the policies", responses=error_responses(401, 403))
def list_policies(db: Db, principal: Reader) -> PolicyList:
    """By title, the newest version first."""
    documents: dict[UUID, list[tuple[TextChunk, bool]]] = {}
    for chunk, embedded in db.execute(_SECTIONS):
        documents.setdefault(chunk.document_id, []).append((chunk, embedded))
    items = [_policy(db, chunks) for chunks in documents.values()]
    return PolicyList(items=sorted(items, key=lambda each: (each.title, -each.version)))


@router.get("/{policy_id}", summary="Read a policy", responses=error_responses(401, 403, 404, 422))
def get_policy(db: Db, principal: Reader, policy_id: UUID) -> PolicyDetail:
    rows = db.execute(_SECTIONS.where(TextChunk.document_id == policy_id)).all()
    if not rows:
        raise ApiError(404, "not_found", "Not found")
    chunks = [(chunk, embedded) for chunk, embedded in rows]
    return PolicyDetail(
        **_policy(db, chunks).model_dump(),
        sections=[SectionOut(page=c.page_no, heading=c.heading, text=c.text) for c, _ in chunks],
    )


@router.post(
    "/search", summary="Search the policies", responses=error_responses(401, 403, 404, 422)
)
def search_policies(request: Request, db: Db, principal: Reader, body: SearchIn) -> SearchOut:
    """The sections that answer a question, found by its words and by its meaning. The search only
    finds: it doesn't answer. A POST, so that the question is in no address and no server log.

    The question is sent to the embedding service, so don't put personal data in it.
    """
    if body.vendor_id and db.get(Vendor, body.vendor_id) is None:
        raise ApiError(404, "not_found", "Not found")
    db.commit()  # hands the connection back while we wait for the embedding
    on = body.checked_on or today()
    answer = search.search(
        request.app.state.engine, principal.org_id, request.app.state.embedder, body.question,
        vendor_id=body.vendor_id, on=on,
    )  # fmt: skip
    return SearchOut(
        sections=[
            FoundOut(
                page=found.page_no, heading=found.heading, text=found.text, title=found.title,
                policy_id=found.document_id, version=found.version, found_by=found.found_by,
                vendor=_vendor(db, found.vendor_id),
            )
            for found in answer.sections
        ],
        keyword_only=answer.keyword_only,
        checked_on=on,
    )  # fmt: skip
