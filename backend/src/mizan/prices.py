"""What each AI model costs, in US dollars per million tokens.

Claude: https://platform.claude.com/docs/en/about-claude/pricing on 26 Dec 2026.
Gemini: https://ai.google.dev/gemini-api/docs/pricing on 27 Dec 2026, the paid standard price.
When a price changes, change the version too: it is saved with every call.

**On Gemini's free tier we pay nothing.** The cost is then an estimate: what the same call would
cost on the paid tier. It is still counted, so that the budgets keep working.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

PRICES_VERSION = "2026-12-27"

Provider = Literal["anthropic", "gemini"]


@dataclass(frozen=True)
class Price:
    provider: Provider
    input: Decimal
    output: Decimal
    long_from: int | None = None  # above this many input tokens, the whole call costs more
    long_input: Decimal = Decimal(0)
    long_output: Decimal = Decimal(0)


PRICES = {
    "claude-haiku-5-5": Price(
        "anthropic", Decimal("0.10"), Decimal("0.50"), 100_000, Decimal("0.50"), Decimal("2.50")
    ),
    "claude-sonnet-5-6": Price("anthropic", Decimal("2"), Decimal("10")),
    "gemini-3.5-flash-lite": Price("gemini", Decimal("0.30"), Decimal("2.50")),  # with thinking
}


def cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price = PRICES[model]
    rate_in, rate_out = price.input, price.output
    if price.long_from is not None and input_tokens > price.long_from:
        rate_in, rate_out = price.long_input, price.long_output
    return (rate_in * input_tokens + rate_out * output_tokens) / 1_000_000


# Embeddings: only the input costs something, per million tokens. The paid standard price for text
# on https://aistudio.google.com/docs/pricing, 29 Dec 2026. Free on the free tier.
EMBEDDING_PRICES_VERSION = "2026-12-29"
EMBEDDING_PRICES = {"gemini-embedding-2": Decimal("0.20")}


def embedding_cost(model: str, tokens: int) -> Decimal:
    return EMBEDDING_PRICES[model] * tokens / 1_000_000
