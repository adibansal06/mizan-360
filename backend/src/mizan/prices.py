"""What each AI model costs, in US dollars per million tokens.

From https://platform.claude.com/docs/en/about-claude/pricing on 26 Dec 2026. When a price
changes, change the version too: it is saved with every call.
"""

from dataclasses import dataclass
from decimal import Decimal

PRICES_VERSION = "2026-12-26"


@dataclass(frozen=True)
class Price:
    input: Decimal
    output: Decimal
    long_from: int | None = None  # above this many input tokens, the whole call costs more
    long_input: Decimal = Decimal(0)
    long_output: Decimal = Decimal(0)


PRICES = {
    "claude-haiku-5-5": Price(
        Decimal("0.10"), Decimal("0.50"), 100_000, Decimal("0.50"), Decimal("2.50")
    ),
    "claude-sonnet-5-6": Price(Decimal("2"), Decimal("10")),
}


def cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price = PRICES[model]
    rate_in, rate_out = price.input, price.output
    if price.long_from is not None and input_tokens > price.long_from:
        rate_in, rate_out = price.long_input, price.long_output
    return (rate_in * input_tokens + rate_out * output_tokens) / 1_000_000
