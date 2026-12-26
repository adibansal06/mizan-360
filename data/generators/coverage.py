"""Which edge cases the dataset covers. Fails if the rules in docs/edge-cases.md aren't met.

From data/: uv run --project ../backend python -m generators.coverage
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
NOT_YET = {"DOC-02", "DOC-03", "DOC-04", "DOC-05"}  # scans and photos come on Day 4

# Labels that leave the outcome as it is. (EXT-17 changes it only together with EXT-08.)
NEUTRAL = {
    *("DOC-01", "DOC-06", "DOC-12", "M2-01", "M3-01", "TAX-05", "TAX-06", "REL-07", "REL-10"),
    *("EXT-01", "EXT-03", "EXT-04", "EXT-07", "EXT-11", "EXT-12", "EXT-13", "EXT-15"),
    *("EXT-16", "EXT-17"),
}
# These can only be shown together: the receipt arrives late; the reference is missing.
TOGETHER = {"M3-06": {"M3-05"}, "REL-08": {"EXT-06"}, "REL-09": {"EXT-06"}}
NO_OUTCOME = {"REL-10"}  # a credit note has no outcome of its own (policy section 4)


def dataset_ids() -> set[str]:
    """The IDs marked DS in the catalogue."""
    text = (REPO / "docs" / "edge-cases.md").read_text("utf-8")
    rows = re.findall(r"^\| ([A-Z]+\d?-\d\d) \|.*\| ([^|]+) \|$", text, re.M)
    return {edge_case for edge_case, where in rows if where.startswith("DS")}


def count(manifest: dict[str, Any], split: str) -> Counter[str]:
    cases = [case for case in manifest["cases"] if case.get("split") == split]
    return Counter(edge_case for case in cases for edge_case in set(case["edge_cases"]))


def decides_alone(edge_case: str, manifest: dict[str, Any]) -> list[str]:
    """The eval sets where nothing else could have caused the outcome."""
    allowed = NEUTRAL | {edge_case} | TOGETHER.get(edge_case, set())
    return [
        case["id"]
        for case in manifest["cases"]
        if case["split"] == "eval"
        and edge_case in case["edge_cases"]
        and set(case["edge_cases"]) <= allowed
    ]


def check(manifest: dict[str, Any]) -> list[str]:
    """What is missing. An empty list means that the coverage is complete."""
    evaluation, missing = count(manifest, "eval"), []
    for edge_case in sorted(dataset_ids() - NOT_YET):
        needed = 2 if edge_case.startswith("EXT-") else 1
        if evaluation[edge_case] < needed:
            missing.append(f"{edge_case}: {evaluation[edge_case]} eval sets, needs {needed}")
        elif (
            edge_case.startswith(("M2-", "M3-", "TAX-", "REL-"))
            and edge_case not in NO_OUTCOME
            and not decides_alone(edge_case, manifest)
        ):
            missing.append(f"{edge_case}: never decides the outcome by itself in eval")
    return missing


def main() -> int:
    path = REPO / "eval" / "datasets" / "ap_cases" / "manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    dev, evaluation = count(manifest, "dev"), count(manifest, "eval")
    print("| Edge case | Dev | Eval |\n|---|---|---|")
    for edge_case in sorted(dataset_ids()):
        note = " (Day 4)" if edge_case in NOT_YET else ""
        print(f"| {edge_case}{note} | {dev[edge_case]} | {evaluation[edge_case]} |")
    missing = check(manifest)
    print("\n" + ("\n".join(f"MISSING {line}" for line in missing) or "Coverage is complete."))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
