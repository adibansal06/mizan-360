"""Regenerate eval/datasets/ap_cases.

From data/: uv run --project ../backend python -m generators
"""

import shutil
from pathlib import Path

from .build import build

DATASET = Path(__file__).resolve().parents[2] / "eval" / "datasets" / "ap_cases"

if DATASET.exists():
    shutil.rmtree(DATASET)  # only generated files live here
build(DATASET)
print(f"Wrote {DATASET}")
