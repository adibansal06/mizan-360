"""The extraction suite: every document of a split through the worker's own reading code."""

import hashlib
import json
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from eval.score import RESULTS, Score, score_document
from mizan import pdf
from mizan.ai import Ai
from mizan.external import CallFailed, Outcome
from mizan.extraction.check import check
from mizan.extraction.evidence import Page
from mizan.extraction.fields import SPECS
from mizan.extraction.read import (
    Reader,
    SavedAnswer,
    SchemaFailed,
    first_request,
    page_input,
    prompt_version,
)
from mizan.jobs import MAX_ATTEMPTS, TransientError, backoff
from mizan.llm import LLMRequest, LLMResult, worst_cost
from mizan.llm_calls import BudgetExceeded
from mizan.prices import PRICES_VERSION, cost

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "eval" / "datasets" / "ap_cases"
PRACTICE = ROOT / "eval" / "datasets" / "practice"
SCANS = PRACTICE / "scans"  # S01-S08
PRACTICE_SPLITS = ("practice", "practice-exam", "practice-sums")  # H01-H04, H05-H06, H07


@dataclass(frozen=True)
class Upload:
    case: str
    file: str  # invoice.pdf
    doc_type: str  # what the uploader says
    truth: dict[str, Any] = field(repr=False)

    @property
    def where(self) -> str:
        return f"{self.case}/{Path(self.file).stem}"

    @property
    def right_type(self) -> bool:
        return bool(self.truth["doc_type"] == self.doc_type)


def manifest(root: Path = CASES) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((root / "manifest.json").read_text("utf-8"))
    return result


def folder_of(case: str) -> Path:
    return {"H": PRACTICE, "S": SCANS}.get(case[0], CASES) / case


def dataset_hash(cases: Iterable[dict[str, Any]]) -> str:
    listed = sorted(f"{c['id']}/{f['name']}:{f['sha256']}" for c in cases for f in c["files"])
    return hashlib.sha256("\n".join(listed).encode()).hexdigest()


def gold_hash(cases: Iterable[dict[str, Any]]) -> str:
    """Over the answer files as they are now. dataset_hash covers the documents and the answers
    together, so it can't tell which of them changed."""
    names = sorted(
        (case["id"], file["name"])
        for case in cases
        for file in case["files"]
        if file["name"].endswith(".gold.json")
    )
    listed = [
        f"{case}/{name}:{hashlib.sha256((folder_of(case) / name).read_bytes()).hexdigest()}"
        for case, name in names
    ]
    return hashlib.sha256("\n".join(listed).encode()).hexdigest()


def cases_of(split: str, only: tuple[str, str] | None = None) -> list[dict[str, Any]]:
    root = CASES
    if split in PRACTICE_SPLITS:
        root = PRACTICE
    elif split == "practice-scans":
        root = SCANS
    return [
        case for case in manifest(root)["cases"]
        if case["split"] == split and (only is None or only[0] <= case["id"] <= only[1])
    ]  # fmt: skip


def uploads_of(cases: Iterable[dict[str, Any]]) -> Iterator[Upload]:
    """Each file as its own type, plus those that the case uploads as another type. Files of a
    type that can't be uploaded yet (credit notes) are left out."""
    for case in cases:
        folder = folder_of(case["id"])
        for file in case["files"]:
            if file["name"].endswith((".pdf", ".jpg")):
                truth = _gold(folder, file["name"])
                if truth["doc_type"] in SPECS:
                    yield Upload(case["id"], file["name"], truth["doc_type"], truth)
        for extra in case.get("extra_uploads", []):
            truth = _gold(folder, extra["document"])
            if extra["uploaded_as"] in SPECS:
                yield Upload(case["id"], extra["document"], extra["uploaded_as"], truth)


def _gold(folder: Path, name: str) -> dict[str, Any]:
    path = folder / f"{Path(name).stem}.gold.json"
    result: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return result


class MemoryLedger:
    """The worker's budget rules without a database. The day's limit is the run's --max-cost."""

    def __init__(
        self,
        document_budget: Decimal,
        max_cost: Decimal,
        pause: float = 0,
        sleep: Callable[[float], None] = time.sleep,
        max_calls: int | None = None,
    ) -> None:
        self._max_calls = max_calls
        self._pause, self._sleep = pause, sleep
        self._next_call = time.monotonic()
        self._document_budget, self._max_cost = document_budget, max_cost
        self.spent = Decimal(0)
        self.calls: list[dict[str, Any]] = []
        self._document = Decimal(0)

    def next_document(self) -> None:
        self._document = Decimal(0)

    def reserve(self, request: LLMRequest, worst: Decimal) -> Decimal:
        asked = sum(not call["stored"] for call in self.calls)  # a failed call counts too
        if self._max_calls is not None and asked >= self._max_calls:
            raise MaxCallsReached
        if self.spent + worst > self._max_cost:
            raise MaxCostReached
        if self._document + worst > self._document_budget:
            raise BudgetExceeded
        if (wait := self._next_call - time.monotonic()) > 0:
            self._sleep(wait)
        return worst

    def finish(self, call: Decimal, request: LLMRequest, outcome: Outcome[LLMResult]) -> None:
        paid = Decimal(0)
        tokens = (0, 0)
        if outcome.result:
            tokens = outcome.result.input_tokens, outcome.result.output_tokens
            paid = cost(request.model, *tokens)
        elif outcome.billed:
            paid = call
        stored = outcome.result is not None and outcome.result.stored
        if not stored:
            self._next_call = time.monotonic() + self._pause
        self.spent += paid
        self._document += paid
        self.calls.append(
            {"status": outcome.status, "latency_ms": outcome.latency_ms, "cost_usd": paid,
             "input_tokens": tokens[0], "output_tokens": tokens[1],
             "max_tokens": request.max_tokens, "stored": stored}
        )  # fmt: skip

    def answers(self, key: str) -> Sequence[SavedAnswer]:
        return []

    def save(self, call: Decimal, key: str, answer: SavedAnswer) -> None:
        return None


class LimitReached(Exception):
    """The provider's limit didn't pass in a few minutes, so the next document would meet it too."""


class MaxCostReached(Exception):
    """The run stops before a call that could go over --max-cost."""


class MaxCallsReached(Exception):
    """The run stops before a call that would go over --max-calls."""


@dataclass
class DocumentResult:
    where: str
    uploaded_as: str
    status: str  # extracted, needs_review, or why it failed
    type_mismatch: bool | None
    cost_usd: Decimal
    seconds: float
    calls: list[dict[str, Any]]


@dataclass
class Run:
    score: Score = field(default_factory=Score)
    documents: list[DocumentResult] = field(default_factory=list)
    wrong_type: Counter[str] = field(default_factory=Counter)
    stopped: str | None = None


Pages = Callable[[Upload], list[tuple[pdf.PageText, bytes]]]


def pages_of(upload: Upload) -> list[tuple[pdf.PageText, bytes]]:
    data = (folder_of(upload.case) / upload.file).read_bytes()
    pages = []
    for number, page in enumerate(pdf.read_pages(data), start=1):
        is_scan = not pdf.has_usable_text([page.text])  # as in mizan.ingest
        if is_scan:
            page = pdf.read_scan(data, number) or page
        kind: Literal["png", "jpeg"] = "jpeg" if is_scan else "png"
        pages.append((page, pdf.page_image(data, number, kind, page.turned)))
    return pages


def run(
    uploads: Iterable[Upload],
    ai: Ai,
    max_cost: Decimal,
    *,
    pages_of: Pages = pages_of,
    sleep: Callable[[float], None] = time.sleep,
    pause: float = 0,
    max_calls: int | None = None,
    progress: Callable[[DocumentResult], None] = lambda _: None,
) -> Run:
    """`pause`: seconds between real calls, to stay under a limit per minute."""
    ledger = MemoryLedger(ai.document_budget, max_cost, pause, sleep, max_calls)
    result = Run()
    for upload in uploads:
        ledger.next_document()
        first_call, before = len(ledger.calls), ledger.spent
        try:
            status, mismatch = _one(upload, ai, ledger, pages_of(upload), result, sleep)
        except MaxCostReached:
            result.stopped = f"--max-cost reached at {upload.where}"
            break
        except MaxCallsReached:
            result.stopped = f"--max-calls reached at {upload.where}"
            break
        except LimitReached:
            result.stopped = f"rate_limited at {upload.where}"
            break
        except CallFailed as exc:  # a wrong key or request would fail for every document
            result.stopped = f"{exc.kind} at {upload.where}"
            break
        calls = ledger.calls[first_call:]
        seconds = sum(call["latency_ms"] for call in calls) / 1000
        document = DocumentResult(
            upload.where, upload.doc_type, status, mismatch, ledger.spent - before, seconds, calls
        )
        result.documents.append(document)
        progress(document)
    return result


def _one(
    upload: Upload,
    ai: Ai,
    ledger: MemoryLedger,
    pages: list[tuple[pdf.PageText, bytes]],
    result: Run,
    sleep: Callable[[float], None],
) -> tuple[str, bool | None]:
    if not pdf.has_usable_text([page.text for page, _ in pages]):
        return "unreadable_scan", None
    inputs = [page_input(page, image) for page, image in pages]
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            answer = Reader(ai, ledger).read(upload.doc_type, inputs)
            break
        except TransientError as exc:
            limited = ledger.calls[-1]["status"] == "rate_limited"
            if attempt == MAX_ATTEMPTS:
                if limited:
                    raise LimitReached from None
                return exc.reason, None
            sleep(60 if limited else backoff(attempt).total_seconds())
        except SchemaFailed:
            return "schema", None
        except BudgetExceeded:
            return "budget_exceeded", None
    checked = [
        Page(page.text, page.words, readable=pdf.has_usable_text([page.text])) for page, _ in pages
    ]
    reading = check(answer, checked, upload.doc_type)
    mismatch = reading.detected_type != upload.doc_type
    if upload.right_type:
        result.score.add(score_document(upload.where, reading, upload.truth))
        result.wrong_type["right_type"] += 1
        result.wrong_type["wrongly_questioned"] += mismatch
    else:  # asked about the wrong type, so only noticing that counts
        result.wrong_type["wrong_type"] += 1
        result.wrong_type["noticed"] += mismatch
    return "needs_review" if reading.needs_review or mismatch else "extracted", mismatch


def estimate(uploads: Iterable[Upload], ai: Ai, pages_of: Pages = pages_of) -> Decimal:
    """The most that a run can cost if every document needs one call."""
    total = Decimal(0)
    for upload in uploads:
        inputs = [page_input(page, image) for page, image in pages_of(upload)]
        total += worst_cost(first_request(ai, upload.doc_type, inputs))
    return total


# ---- Report ----


def _git(*args: str) -> str:
    command = ["git", *args]
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout  # noqa: S603


def _percentile(values: Sequence[float], part: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(part * len(ordered)))] if ordered else 0.0


def report(result: Run, ai: Ai, cases: list[dict[str, Any]], tag: str) -> dict[str, Any]:
    score, documents = result.score, result.documents
    spent = sum((d.cost_usd for d in documents), Decimal(0))
    calls = [call for d in documents for call in d.calls]
    new = [d for d in documents if not any(call["stored"] for call in d.calls)]
    may_show = all(case["split"] in ("dev", "practice", "practice-scans") for case in cases)
    return {
        "suite": "extraction",
        "tag": tag,
        "tier": sorted({case["tier"] for case in cases}),
        "cases": [case["id"] for case in cases],
        "git_sha": _git("rev-parse", "HEAD").strip(),
        "uncommitted_changes": bool(
            _git("status", "--porcelain", "--", "backend/src", "eval/*.py")
        ),
        "dataset_hash": dataset_hash(cases),
        "gold_hash": gold_hash(cases),
        "model": ai.model,
        "effort": ai.effort,
        "prompt_version": prompt_version(),
        "price_version": PRICES_VERSION,
        "stopped": result.stopped,
        "documents": len(documents),
        "statuses": dict(Counter(d.status for d in documents)),
        "cost_usd": str(spent),
        "cost_per_document_usd": str(spent / len(documents)) if documents else None,
        "seconds_p50": _percentile([d.seconds for d in new], 0.5),
        "seconds_p95": _percentile([d.seconds for d in new], 0.95),
        "calls": len(calls),
        "new_calls": sum(not call["stored"] for call in calls),  # the others were stored
        "input_tokens": sum(call["input_tokens"] for call in calls),
        "output_tokens": sum(call["output_tokens"] for call in calls),
        "values": {name: score.total(name) for name in (*RESULTS, "printed")},
        "rows": dict(score.rows),
        "flags": dict(score.flagged),
        "types": dict(result.wrong_type),
        "fields": {name: dict(counts) for name, counts in sorted(score.fields.items())},
        # On the scoring half and the exam only totals:
        # their mistakes must not steer the prompt or the rules.
        "failures": score.failures if may_show else None,
        "per_document": [asdict(d) for d in documents] if may_show else None,
    }


def as_text(found: dict[str, Any]) -> str:
    values, rows, flags = found["values"], found["rows"], found["flags"]
    known = values["right"] + values["wrong"] + values["missed"] + values["invented"]
    lines = [
        f"{found['model']} · {found['prompt_version']} · {found['documents']} documents"
        f" · {found['statuses']}",
        f"values right {values['right']}/{known} · wrong {values['wrong']} · missed"
        f" {values['missed']} · invented {values['invented']}",
        f"table rows found {rows.get('found', 0)}/{rows.get('printed', 0)}, extra"
        f" {rows.get('extra', 0)}",
        f"flags {flags.get('flagged', 0)}, of which on right values"
        f" {flags.get('flagged_but_right', 0)} · verified but wrong"
        f" {flags.get('verified_but_wrong', 0)}, of which critical"
        f" {flags.get('critical_verified_but_wrong', 0)}, in rows that aren't printed"
        f" {flags.get('verified_in_extra_rows', 0)}",
        f"types {found['types']}",
        f"cost ${found['cost_usd']} · seconds p50 {found['seconds_p50']:.1f}, p95"
        f" {found['seconds_p95']:.1f} · tokens in {found['input_tokens']}, out"
        f" {found['output_tokens']}",
        "",
        f"{'field':24}{'right':>7}{'wrong':>7}{'missed':>7}{'invented':>9}{'printed':>9}",
    ]
    for name, counts in found["fields"].items():
        numbers = "".join(
            f"{counts.get(key, 0):>{width}}"
            for key, width in zip((*RESULTS, "printed"), (7, 7, 7, 9, 9), strict=True)
        )
        lines.append(f"{name:24}{numbers}")
    if found["failures"]:
        lines += ["", *found["failures"]]
    if found["stopped"]:
        lines += ["", f"STOPPED EARLY: {found['stopped']}"]
    return "\n".join(lines)
