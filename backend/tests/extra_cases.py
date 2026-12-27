"""More made-up documents, about vendors. They aren't part of the test dataset.

Drawn by the dataset's generator into a temporary folder. Each is D01 or D05 with other numbers,
and with another GSTIN or none on the invoice.
"""

import json
import sys
import tempfile
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from mizan.config import REPO_ROOT

assert REPO_ROOT is not None
sys.path.append(str(REPO_ROOT / "data"))  # pytest does this too; a plain `python -m` doesn't

NEW_REGISTRATION = "06ZQACK0000A1Z6"  # V01's PAN, in Haryana
OTHER_COMPANY = "03ZQZCK0000Z1Z8"  # nobody's PAN so far
WRONG_CHECK_DIGIT = "03ZQACK0000A1ZX"
DEMO_FILES = [
    "X01/grn-1", "X01/invoice", "X01/po", "X02/grn-1", "X02/grn-2", "X02/invoice", "X02/po",
]  # fmt: skip

# name -> (made from, GSTIN on the invoice, vendor's name on the invoice)
_CASES: dict[str, tuple[str, str, str | None]] = {
    "X01": ("D01", NEW_REGISTRATION, None),
    "X02": ("D05", "", "Chitrakatha Abrasives Private Limited"),
    "X03": ("D01", OTHER_COMPANY, None),  # the same name, but another company
    "X04": ("D01", WRONG_CHECK_DIGIT, None),
}


@lru_cache
def folder() -> Path:
    from generators.build import write_documents
    from generators.cases_dev import DEV_CASES
    from generators.render import register_fonts

    register_fonts()
    root = Path(tempfile.mkdtemp(prefix="mizan-extra-"))
    cases = {case.id: case for case in DEV_CASES}
    for name, (source, gstin, vendor_name) in _CASES.items():
        case = cases[source]
        new = replace(
            case,
            id=name,
            order=replace(case.order, number=f"NIS-PO-9{name[1:]}"),
            receipts=tuple(
                replace(r, number=f"GRN-9{name[1:]}{n}") for n, r in enumerate(case.receipts)
            ),
            invoice=replace(
                case.invoice, number=f"{name}/001", gstin=gstin, vendor_name=vendor_name
            ),
        )
        for file, gold in write_documents(new, root / name).items():
            path = root / name / file.replace(".pdf", ".gold.json")
            path.write_text(json.dumps(gold), encoding="utf-8")
    return root
