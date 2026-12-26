"""Regenerate eval/datasets/ap_cases and the PDFs of eval/datasets/timing.

From data/: uv run --project ../backend python -m generators
"""

import shutil
from pathlib import Path

from .build import build, build_timing

DATASETS = Path(__file__).resolve().parents[2] / "eval" / "datasets"
DATASET, TIMING = DATASETS / "ap_cases", DATASETS / "timing"

# Only generated files live here. timing/answers.json is written by hand and is not touched.
for folder in (DATASET, TIMING / "set-a", TIMING / "set-b"):
    if folder.exists():
        shutil.rmtree(folder)
build(DATASET)
build_timing(TIMING)
print(f"Wrote {DATASET} and {TIMING}")
