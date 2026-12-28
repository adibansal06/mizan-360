"""Compares one reading with its gold file, and adds up the counts."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from mizan.extraction.check import Checked, CheckedRow, Reading
from mizan.extraction.fields import critical_cells, critical_header

# right: the gold value, or rightly empty · wrong: another value · missed: printed, but we have
# nothing · invented: we have a value, the page has none.
RESULTS = ("right", "wrong", "missed", "invented")
MIN_SAME_CELLS = 2  # fewer, and it isn't the same row


def judge(checked: Checked, truth: Mapping[str, Any]) -> str:
    if truth["raw_text"] is None:
        return "right" if checked.raw_text is None else "invented"
    if truth["value"] is None:  # printed, but it can be read in two ways: we must not choose
        return "wrong" if checked.value is not None else "right" if checked.raw_text else "missed"
    if checked.value is None:
        return "missed"
    return "right" if checked.value == " ".join(truth["value"].split()) else "wrong"


@dataclass
class Score:
    """Counts only. `failures` say where, never what was printed or read."""

    fields: dict[str, Counter[str]] = field(default_factory=dict)
    rows: Counter[str] = field(default_factory=Counter)  # printed, found, missed, extra
    flagged: Counter[str] = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)

    def add(self, other: "Score") -> None:
        for name, counts in other.fields.items():
            self.fields.setdefault(name, Counter()).update(counts)
        self.rows.update(other.rows)
        self.flagged.update(other.flagged)
        self.failures += other.failures

    def total(self, result: str) -> int:
        return sum(counts[result] for counts in self.fields.values())

    def _count(
        self, name: str, where: str, checked: Checked, truth: Mapping[str, Any], is_critical: bool
    ) -> None:
        result = judge(checked, truth)
        counts = self.fields.setdefault(name, Counter())
        counts[result] += 1
        if truth["raw_text"] is not None:
            counts["printed"] += 1
        if result != "right":
            problem = f" ({checked.problem})" if checked.problem else ""
            dangerous = checked.confidence == "verified" and result in ("wrong", "invented")
            self.failures.append(
                f"{where} {name}: {result}" + (", but VERIFIED" if dangerous else problem)
            )
        if checked.needs_check:
            self.flagged["flagged"] += 1
            if result == "right" and truth["value"] is not None:
                self.flagged["flagged_but_right"] += 1
                self.failures.append(f"{where} {name}: right, but flagged ({checked.problem})")
        elif result in ("wrong", "invented") and checked.confidence == "verified":
            self.flagged["verified_but_wrong"] += 1
            self.flagged["critical_verified_but_wrong"] += is_critical


def score_document(where: str, reading: Reading, truth: Mapping[str, Any]) -> Score:
    score = Score()
    doc_type = truth["doc_type"]
    read = {name for name, checked in reading.header.items() if checked.raw_text is not None}
    printed = {name for name in reading.header if truth[name]["raw_text"] is not None}
    critical = critical_header(doc_type, read) | critical_header(doc_type, printed)
    for name, checked in reading.header.items():
        score._count(name, where, checked, truth[name], name in critical)
    _score_rows(
        score, where, "line", reading.lines, truth["lines"], critical_cells(doc_type, "line")
    )
    _score_rows(
        score,
        where,
        "charge",
        reading.charges,
        truth.get("extra_charges", []),
        critical_cells(doc_type, "charge"),
    )
    return score


def _same_cells(row: CheckedRow, truth: Mapping[str, Any]) -> int:
    return sum(
        judge(cell, truth[name]) == "right" and truth[name]["raw_text"] is not None
        for name, cell in row.cells.items()
    )


def _score_rows(
    score: Score,
    where: str,
    kind: str,
    rows: Sequence[CheckedRow],
    truths: Sequence[Any],
    critical: frozenset[str],
) -> None:
    """Pairs each printed row with the row we read that has the most cells in common."""
    pairs = sorted(
        ((_same_cells(row, truth), -abs(r - t), r, t)
         for r, row in enumerate(rows) for t, truth in enumerate(truths)),
        reverse=True,
    )  # fmt: skip
    read_as: dict[int, int] = {}
    for same, _, r, t in pairs:
        if same >= MIN_SAME_CELLS and t not in read_as and r not in read_as.values():
            read_as[t] = r
    score.rows.update(
        printed=len(truths), found=len(read_as), missed=len(truths) - len(read_as),
        extra=len(rows) - len(read_as),
    )  # fmt: skip
    for t, truth in enumerate(truths):
        if t in read_as:
            for name, cell in rows[read_as[t]].cells.items():
                score._count(
                    f"{kind}.{name}", f"{where} row {t + 1}", cell, truth[name], name in critical
                )
        else:
            score.failures.append(f"{where} {kind} {t + 1}: not found")
    for r in set(range(len(rows))) - set(read_as.values()):
        verified = sum(cell.confidence == "verified" for cell in rows[r].cells.values())
        score.flagged["verified_in_extra_rows"] += verified
        score.failures.append(
            f"{where} {kind} {r + 1} of ours isn't printed ({verified} values VERIFIED)"
        )
