"""Draws the practice sets H01 to H07 into eval/datasets/practice/. Touches no other dataset.

From data/: uv run --project ../backend python -m generators.practice
"""

import hashlib
import shutil
from functools import partial
from pathlib import Path

from .build import Json, gold_extraction, write_json
from .cases_practice import PRACTICE_SETS
from .layouts_practice import story, values_of
from .render import register_fonts, write_pdf

PRACTICE = Path(__file__).resolve().parents[2] / "eval" / "datasets" / "practice"
FILES = {"po": "purchase_order", "grn-1": "goods_receipt", "invoice": "invoice"}
SPLITS = {"H05": "practice-exam", "H06": "practice-exam", "H07": "practice-sums"}


def build_practice(root: Path) -> None:
    register_fonts()
    cases: list[Json] = []
    for case in PRACTICE_SETS:
        folder = root / case.id
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for name, doc_type in FILES.items():
            values, count = values_of(case, doc_type)
            author = values["vendor_name" if doc_type == "invoice" else "buyer_name"]
            number = values["document_number"]
            log, pages = write_pdf(
                folder / f"{name}.pdf",
                number,
                author,
                partial(story, case, doc_type),
                f"{author}   {number}",
            )
            write_json(folder / f"{name}.gold.json", gold_extraction(doc_type, log, pages, count))
            for written in (f"{name}.pdf", f"{name}.gold.json"):
                digest = hashlib.sha256((folder / written).read_bytes()).hexdigest()
                files.append({"name": written, "sha256": digest})
        split = SPLITS.get(case.id, "practice")
        cases.append({"id": case.id, "split": split, "tier": "synthetic", "files": files})
    write_json(root / "manifest.json", {"cases": cases})


if __name__ == "__main__":
    for old in PRACTICE.glob("H*"):  # not the scans (generators/scans.py)
        shutil.rmtree(old)
    build_practice(PRACTICE)
    print(f"Wrote {PRACTICE}")
