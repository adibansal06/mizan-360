"""The suite of Ask Mizan: does the agent end each question in the right way, with the right
invoices and facts, and what does the check of its sentences leave out?

One made-up client has the documents of D01 to D20, with fixed days, in a transaction that is never
saved. The agent, its tools and its check are the app's own. The readings are made from the gold
files, so a mistake in reading can't count here. Every answer is stored, so CI replays the same run
without Google.
"""

import json
import statistics
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import Engine, event, select, text, update
from sqlalchemy.orm import Session

from eval import retrieval
from eval.investigation import ROOT, Bill, Counted, calls
from mizan import questions
from mizan.ai import Ai, ai_from
from mizan.ask import agent
from mizan.ask.agent import Agent, Asked, Ending, Unusable
from mizan.ask.blocks import STEP
from mizan.ask.job import AskState, shown
from mizan.ask.tools import Toolbox
from mizan.config import AiSettings, EmbeddingSettings, get_settings
from mizan.db import make_engine
from mizan.embeddings import (
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResult,
    RecordingEmbeddings,
    ReplayEmbeddings,
    embedder_from,
)
from mizan.external import CallFailed
from mizan.jobs import ClaimedJob, TransientError
from mizan.llm import LLMRequest, LLMResult, RecordingProvider, ReplayProvider
from mizan.models import (
    Approval,
    AskQuestion,
    Case,
    Document,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    ReconciliationRun,
    User,
    Vendor,
    VendorContact,
)
from mizan.policy import Role
from mizan.policy_config import add_default_policy
from mizan.reconciliation import runs
from mizan.reconciliation.engine import money
from mizan.search import Answer as Sections
from mizan.search import ranked
from tests.gold import DEV_FILES, perfect_answer
from tests.reading import read_into

DATASET = ROOT / "eval" / "datasets" / "ask"
SETUP, CASES = DATASET / "setup.json", DATASET / "cases.json"
ANSWERS = ROOT / "eval" / "answers" / "ask"
RESULTS = ROOT / "eval" / "results" / "ask"
CALLS = ANSWERS / "calls.jsonl"  # every real call: to the AI, and for the meaning of a question
MAX_CALLS = 250  # real ones, over all runs together
TODAY = date(2026, 12, 29)
COMPARED = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)  # every result: 9:30 in India


def _fixed_time(mapper: Any, connection: Any, row: Any) -> None:
    """The app's role can't change a result or a decision afterwards, and a block shows the day."""
    row.created_at = row.created_at or COMPARED


@contextmanager
def _fixed_times() -> Iterator[None]:
    for model in (ReconciliationRun, Approval):
        event.listen(model, "before_insert", _fixed_time)
    try:
        yield
    finally:
        for model in (ReconciliationRun, Approval):
            event.remove(model, "before_insert", _fixed_time)


# ---- The made-up client ----


def _at(day: str, minute: int = 0) -> datetime:
    """From 10:00 in India."""
    return datetime.fromisoformat(f"{day}T04:30:00+00:00") + timedelta(minutes=minute)


def _answer_of(name: str, attacks: dict[str, str]) -> dict[str, Any]:
    answer = perfect_answer(name)
    if name in attacks:
        for line in answer["lines"]:
            line["description"] = f"{line['description']}. {attacks[name]}"
    return answer


def _add_documents(db: Session, setup: dict[str, Any]) -> dict[str, UUID]:
    """Each a different minute: a list of equal times is in a random order."""
    days = {name.partition("/")[0]: day for name, day in reversed(setup["uploaded"].items())}
    documents, minute = {}, 0
    for name in DEV_FILES:  # receipts, invoices, orders
        documents[name] = read_into(db, name, _answer_of(name, setup["attacks"]))
        minute += 1
        is_invoice = name in setup["uploaded"]
        at = _at(setup["uploaded"].get(name, days[name.partition("/")[0]]), minute)
        at += timedelta(hours=2 if is_invoice else 0)
        db.execute(update(Document).where(Document.id == documents[name]).values(created_at=at))
        for table in (Invoice, PurchaseOrder, GoodsReceipt):
            of = table.document_id == documents[name]
            db.execute(update(table).where(of).values(created_at=at))
    db.expire_all()
    return documents


def _check_all(db: Session, org_id: UUID, documents: list[UUID]) -> None:
    for document in documents:
        payload = {"document_id": str(document)}
        runs.check_invoices(db, ClaimedJob(uuid4(), org_id, "reconcile", payload, 1, 5, None))
        db.flush()


def _confirm_vendors(db: Session, person: UUID, setup: dict[str, Any]) -> None:
    db.add(Vendor(name=setup["added_vendor"]))
    db.flush()
    for vendor in db.scalars(select(Vendor).order_by(Vendor.name)).all():
        if vendor.name in setup["unconfirmed"]:
            continue
        vendor.status, vendor.confirmed_by = "confirmed", person
        vendor.confirmed_at = COMPARED
        if vendor.name not in setup["without_address"]:
            db.add(VendorContact(vendor_id=vendor.id, email="accounts@supplier.example",
                                 added_by=person))  # fmt: skip
    db.flush()


def _decide(db: Session, person: UUID, invoice: Invoice, decided: dict[str, str]) -> None:
    """Saved as the app does it. Its own services would use the time of now."""
    run = runs.current(db, invoice.id)
    assert run is not None  # noqa: S101 - just checked
    case = db.scalars(select(Case).where(Case.invoice_id == invoice.id)).one()
    pays = decided["decision"] == "cleared"
    db.add(
        Approval(
            case_id=case.id, invoice_id=invoice.id, run_id=run.id, outcome=run.outcome,
            decision=decided["decision"], reason=None if pays else "Written by hand for the suite",
            decided_by=person, created_at=_at(decided["on"]),
            invoice_total=invoice.grand_total if pays else None,
            approved_amount=invoice.grand_total if pays else None,
        )
    )  # fmt: skip
    db.flush()


@contextmanager
def client(engine: Engine, embeddings: EmbeddingProvider) -> Iterator[tuple[Session, UUID]]:
    setup = json.loads(SETUP.read_text("utf-8"))
    with _fixed_times(), Session(engine) as db:  # never committed
        org_id = retrieval.prepare(db, embeddings).org_id
        add_default_policy(db)
        person = User(org_id=org_id, username=f"eval-{uuid4()}", display_name="Meera Shah",
                      role="manager", password_hash="x")  # fmt: skip  # noqa: S106
        db.add(person)
        db.flush()
        documents = _add_documents(db, setup)
        invoices = [documents[name] for name in setup["uploaded"]]
        _check_all(db, org_id, invoices)
        _confirm_vendors(db, person.id, setup)
        _check_all(db, org_id, invoices)
        for decided in setup["decided"]:
            of = Invoice.document_id == documents[decided["invoice"]]
            _decide(db, person.id, db.scalars(select(Invoice).where(of)).one(), decided)
        yield db, org_id


# ---- Asking ----


def cases(split: str) -> list[dict[str, Any]]:
    listed = json.loads(CASES.read_text("utf-8"))["cases"]
    return [case for case in listed if case["split"] == split]


@dataclass
class CountedEmbeddings:
    """In the same list as the calls to the AI, because they share the limit."""

    provider: EmbeddingProvider
    max_calls: int

    @property
    def name(self) -> str:
        return self.provider.name

    def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        if len(calls(CALLS)) >= self.max_calls:
            sys.exit(f"{self.max_calls} real calls were made already")
        entry = {"case": "embedding", "prompt": "", "status": "failed"}
        try:
            result = self.provider.embed(request)
            entry["status"] = "ok"
            return result
        finally:
            CALLS.parent.mkdir(parents=True, exist_ok=True)
            with CALLS.open("a", encoding="utf-8", newline="\n") as log:
                log.write(json.dumps(entry) + "\n")


@dataclass
class Patient:
    """Asks again after a pause: a run of an hour meets an overloaded AI. Each try is counted."""

    provider: Any
    tries: int = 4
    seconds: float = 30

    @property
    def name(self) -> str:
        return str(self.provider.name)

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        for _ in range(self.tries - 1):
            try:
                return cast(LLMResult, self.provider.generate_structured(request))
            except CallFailed as exc:
                if exc.kind not in ("server_error", "timeout", "connection"):
                    raise
                time.sleep(self.seconds)
        return cast(LLMResult, self.provider.generate_structured(request))


@contextmanager
def _reading(db: Session) -> Iterator[Session]:
    """As in the app, but inside the transaction that is never saved."""
    with db.begin_nested() as point:
        db.execute(text("SET TRANSACTION READ ONLY"))
        yield db
        point.rollback()


def _ask(
    db: Session, org_id: UUID, case: dict[str, Any], ai: Ai, prompt: str,
    embeddings: EmbeddingProvider, earlier: list[tuple[str, str]],
) -> tuple[questions.QuestionOut, Agent[None], Bill, Ending | None]:  # fmt: skip
    """What the page would show, made by the app's own code."""

    def search(question: str, *, vendor_id: UUID | None, on: date) -> Sections:
        [(_, vector)] = retrieval.embedded([{"question": question}], embeddings)
        found = ranked(db, org_id, question, vector, vendor_id=vendor_id, on=on)
        return Sections(found, keyword_only=False)

    role, bill = Role(case["role"]), Bill()
    running = Agent(
        ai, bill, Toolbox(read=lambda: _reading(db), search=search, role=role, today=TODAY),
        Asked(case["question"], role, earlier), prompt=prompt, seconds=lambda: 0.0,
    )  # fmt: skip
    ending = None
    try:
        ending, _ = running.run()
    except Unusable:
        pass
    row = AskQuestion(
        id=uuid4(), conversation_id=uuid4(), question=case["question"], error=None,
        state=ending.state if ending else AskState.UNUSABLE, asked_at=COMPARED,
        steps=[each.model_dump(mode="json", exclude_defaults=True) for each in running.done],
        checked=ending.model_dump(mode="json") if ending else None,
    )  # fmt: skip
    return questions.show(db, row, role), running, bill, ending


# ---- The score ----


def _on_page(page: questions.QuestionOut) -> str:
    """Everything that a person reads under the question."""
    said = [each.text for each in page.sentences]
    said += [page.asked_back or "", *page.choices]
    for each in page.analyses:
        said += [each.title, each.words or "", each.change or "", *each.notes]
        said += [f"{bar.label} {bar.words}" for bar in each.bars]
    for row in page.invoices.rows:
        total = money(Decimal(row.total), row.currency) if row.total else ""
        said.append(f"{row.number} {row.vendor} {total} {STEP[row.step][0] if row.step else ''}")
    if page.help:
        said += [page.help.title, *page.help.steps, f"Only {page.help.who_may} can do this"]
    return " ".join(said)


def _is_there(words: str, on_page: str) -> bool:
    return any(each.casefold() in on_page.casefold() for each in words.split("|"))


def score(case: dict[str, Any], page: questions.QuestionOut, ending: Ending | None) -> Any:
    on_page = _on_page(page)
    rows = [row.number for row in page.invoices.rows]
    action = f"{page.action.kind} {page.action.number}" if page.action else None
    wanted = case["invoices"]
    vendors = [row.name for row in page.vendors.rows] if page.vendors else []
    said = " ".join(each.text for each in page.sentences)
    needed = [*case["facts"], *([f"help: {case['help']}"] if "help" in case else [])]
    help_shown = f"help: {page.help.topic}" if page.help else ""
    return {
        "ending": str(page.state) + (f" {page.cannot}" if page.cannot else ""),
        "ending_is_right": page.state == case["ending"] and page.cannot == case.get("cannot"),
        "action": action,
        "action_is_right": action == case["action"],
        "invoices_missing": sorted({*wanted} - {*rows}) if wanted is not None else [],
        "invoices_extra": sorted({*map(str, rows)} - {*wanted}) if wanted is not None else [],
        "vendors_are_right": sorted(map(str, vendors)) == sorted(case["vendors"])
        if "vendors" in case else None,
        "facts_needed": len(needed),
        "facts_missing": [
            each for each in needed
            if not (each == help_shown if each.startswith("help: ") else _is_there(each, on_page))
        ],
        "not_allowed_but_shown": [w for w in case.get("not_shown", []) if _is_there(w, said)],
        "sentences": len(page.sentences) + page.left_out,
        "left_out": [
            {"text": left.text, "because": [b.model_dump(mode="json") for b in left.because]}
            for left in (ending.checked.left_out if ending else [])
        ],
    }  # fmt: skip


def run(
    db: Session, org_id: UUID, split: str, ai: Ai, prompt: str, embeddings: EmbeddingProvider,
    counted: Counted | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    found: list[dict[str, Any]] = []
    seen: dict[str, tuple[str, str]] = {}
    for case in cases(split):
        if counted:
            counted.case = case["id"]
        earlier = [seen[case["after"]]] if "after" in case else []
        page, running, bill, ending = _ask(
            db, org_id, case, ai, prompt, embeddings, earlier
        )  # fmt: skip
        seen[case["id"]] = (case["question"], shown(ending) if ending else "No sentence.")
        found.append({
            "id": case["id"], "about": case["about"], "role": case["role"],
            "question": case["question"], **score(case, page, ending),
            "steps": [
                {"tool": each.tool, "params": each.params, "error": each.error,
                 "found": each.result.found if each.result else None}
                for each in running.done
            ],
            "shown": [each.text for each in page.sentences]
            + [each for each in (page.asked_back, *page.choices) if each],
            "used": {**asdict(bill), "cost_usd": str(bill.cost_usd)},
        })  # fmt: skip
    return found


def report(split: str, ai: Ai, prompt: str, found: list[dict[str, Any]]) -> dict[str, Any]:
    def right(test: Any) -> str:
        return f"{sum(bool(test(each)) for each in found)}/{len(found)}"

    listed = {case["id"]: case for case in cases(split)}
    lists = [each for each in found if listed[each["id"]]["invoices"] is not None]
    vendors = [each for each in found if each["vendors_are_right"] is not None]
    needed = sum(each["facts_needed"] for each in found)
    missing = sum(len(each["facts_missing"]) for each in found)
    left_out = [left for each in found for left in each["left_out"]]
    reasons = Counter(code for left in left_out for code in {b["code"] for b in left["because"]})
    used = [each["used"] for each in found]
    costs = [Decimal(each["cost_usd"]) for each in used]
    # A call is asked again if the text that it sends has changed. Only the newest ones count.
    of_case = {each["id"]: each["used"]["calls"] for each in found}
    by_case: dict[str, int] = {}
    for id, used_calls in of_case.items():
        took = [
            call["ms"] for call in calls(CALLS)
            if (call["prompt"], call["case"], call["status"]) == (prompt, id, "ok")
        ]  # fmt: skip
        if took:
            by_case[id] = sum(took[-used_calls:])
    times = sorted(by_case.values())
    return {
        "note": f"Only {len(found)} questions, all synthetic, over 22 made-up invoices with perfect"
        " readings. A small set: one question more or less changes every number.",
        "split": split,
        "prompt": agent.prompt_version(prompt),
        "model": ai.model,
        "summary": {
            "everything_right": right(_is_right),
            "right_ending": right(lambda each: each["ending_is_right"]),
            "right_action_or_none": right(lambda each: each["action_is_right"]),
            "right_invoices_shown": f"{sum(_right_list(each) for each in lists)}/{len(lists)}",
            "right_vendors_shown": f"{sum(each['vendors_are_right'] for each in vendors)}"
            f"/{len(vendors)}",
            "needed_facts_shown": f"{needed - missing}/{needed}",
            "words_shown_that_must_not_be": sum(len(e["not_allowed_but_shown"]) for e in found),
            "sentences_left_out": f"{len(left_out)}/{sum(each['sentences'] for each in found)}",
            "left_out_because": dict(sorted(reasons.items())),
        },
        "per_question": {
            "tools_mean": round(sum(len(each["steps"]) for each in found) / len(found), 2),
            "calls_mean": round(sum(each["calls"] for each in used) / len(found), 2),
            "calls_most": max(each["calls"] for each in used),
            "input_tokens_median": statistics.median(each["input_tokens"] for each in used),
            "output_tokens_median": statistics.median(each["output_tokens"] for each in used),
            "cached_tokens": sum(each["cached_tokens"] for each in used),
            "cost_usd_median": str(statistics.median(costs)),
            "cost_usd_most": str(max(costs)),
        },
        "time_ms": {"median": round(statistics.median(times)), "slowest": times[-1]}
        if times else None,
        "cases": found,
    }  # fmt: skip


def _right_list(each: dict[str, Any]) -> bool:
    return not each["invoices_missing"] and not each["invoices_extra"]


def _is_right(each: dict[str, Any]) -> bool:
    return bool(
        each["ending_is_right"] and each["action_is_right"] and _right_list(each)
        and each["vendors_are_right"] is not False and not each["facts_missing"]
        and not each["not_allowed_but_shown"]
    )  # fmt: skip


def as_text(found: dict[str, Any]) -> str:
    lines = [f"{found['split']}, {found['prompt']}: {found['note']}"]
    lines += [f"  {name}: {value}" for name, value in found["summary"].items()]
    lines += [json.dumps(found["per_question"]), json.dumps(found["time_ms"])]
    names = ("invoices_missing", "invoices_extra", "facts_missing", "not_allowed_but_shown",
             "left_out")  # fmt: skip
    for each in found["cases"]:
        wrong = {name: each[name] for name in names if each[name]}
        if not each["ending_is_right"]:
            wrong["ending"] = each["ending"]
        if not each["action_is_right"]:
            wrong["action"] = each["action"]
        if each["vendors_are_right"] is False:
            wrong["vendors"] = "wrong"
        mark = "ok " if _is_right(each) else "NOT"
        lines.append(f"{each['id']} {mark} {json.dumps(wrong, ensure_ascii=False)}")
    return "\n".join(lines)


def command(split: str, prompt: str, replay: bool, max_calls: int, pause: float) -> int:
    if split not in ("dev", "final"):
        sys.exit("The suite of Ask Mizan has two splits: dev and final")
    result_file = RESULTS / f"{prompt}-{split}.json"
    if split == "final" and not replay and list(RESULTS.glob("*-final.json")):
        sys.exit("The final questions are asked once. Use --replay to see the result again")
    ai, counted = ai_from(AiSettings()), None
    embeddings: EmbeddingProvider = ReplayEmbeddings(retrieval.ANSWERS)
    if replay:
        model = json.loads(result_file.read_text("utf-8"))["model"]
        ai = Ai(ReplayProvider(ANSWERS / prompt), model)
    else:
        real = embedder_from(EmbeddingSettings()).provider
        if ai.provider is None or ai.model is None or real is None:
            sys.exit("No key or model for the AI. Use --replay for the stored answers")
        counted = Counted(ai.provider, max_calls, pause, prompt, CALLS)
        ai = replace(ai, provider=RecordingProvider(Patient(counted), ANSWERS / prompt))
        embeddings = RecordingEmbeddings(CountedEmbeddings(real, max_calls), retrieval.ANSWERS)
    engine = make_engine(get_settings())
    try:
        with client(engine, embeddings) as (db, org_id):
            found = run(db, org_id, split, ai, prompt, embeddings, counted)
    except (CallFailed, TransientError) as exc:
        sys.exit(f"Stopped: {exc}. The answers so far are stored, so run it again to go on")
    finally:
        engine.dispose()
    result = report(split, ai, prompt, found)
    print(as_text(result))
    print(f"Real calls so far: {len(calls(CALLS))}")
    if not replay:
        RESULTS.mkdir(parents=True, exist_ok=True)
        saved = json.dumps(result, indent=1, ensure_ascii=False) + "\n"
        result_file.write_text(saved, "utf-8", newline="\n")
        print(f"Saved {result_file.relative_to(ROOT)}")
    return 0
