"""All case sets, and the seed for the details that no rule looks at."""

from .cases_dev import DEV_CASES
from .cases_eval import EVAL_CASES

SEED = 20261226
CASES = (*DEV_CASES, *EVAL_CASES)
