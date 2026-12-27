"""Regenerate eval/datasets/ap_cases, and the PDFs of eval/datasets/timing and policies.

From data/: uv run --project ../backend python -m generators
"""

import shutil
from pathlib import Path

from .build import build, build_timing
from .policies import build_policies

DATASETS = Path(__file__).resolve().parents[2] / "eval" / "datasets"
DATASET, TIMING = DATASETS / "ap_cases", DATASETS / "timing"
POLICIES = DATASETS / "policies"

# Only generated files live here. timing/answers.json and policies/questions.json are written by
# hand and are not touched.
for folder in (DATASET, TIMING / "set-a", TIMING / "set-b"):
    if folder.exists():
        shutil.rmtree(folder)
build(DATASET)
build_timing(TIMING)
for old in POLICIES.glob("*.pdf"):
    old.unlink()
build_policies(POLICIES)
print(f"Wrote {DATASET}, {TIMING} and {POLICIES}")
