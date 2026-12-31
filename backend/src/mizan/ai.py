"""What the worker needs to use AI: a provider, a model and the budgets."""

from dataclasses import dataclass
from decimal import Decimal

from mizan.config import AiSettings
from mizan.llm import AnthropicProvider, Effort, LLMProvider


@dataclass(frozen=True)
class Ai:
    provider: LLMProvider | None = None  # None: no API key
    model: str | None = None
    effort: Effort = "low"
    daily_budget: Decimal = Decimal("2.00")  # US dollars, per client and Indian calendar day
    document_budget: Decimal = Decimal("0.10")
    ask_daily_calls: int = 150  # for Ask Mizan, per client and Indian calendar day
    fault: str | None = None


def _provider(settings: AiSettings) -> LLMProvider | None:
    if settings.api_key is None:
        return None
    key = settings.api_key.get_secret_value()
    if settings.llm_provider == "gemini":
        from mizan.gemini import GeminiProvider  # slow to import, so only when it is used

        return GeminiProvider(key)
    return AnthropicProvider(key)


def ai_from(settings: AiSettings, fault: str | None = None) -> Ai:
    return Ai(
        provider=_provider(settings),
        model=settings.llm_model,
        daily_budget=settings.llm_daily_budget_usd,
        document_budget=settings.llm_per_document_budget_usd,
        ask_daily_calls=settings.ask_daily_calls,
        fault=fault,
    )
