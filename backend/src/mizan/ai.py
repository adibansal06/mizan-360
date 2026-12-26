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
    fault: str | None = None


def ai_from(settings: AiSettings, fault: str | None = None) -> Ai:
    key = settings.anthropic_api_key
    return Ai(
        provider=AnthropicProvider(key.get_secret_value()) if key else None,
        model=settings.llm_model,
        daily_budget=settings.llm_daily_budget_usd,
        document_budget=settings.llm_per_document_budget_usd,
        fault=fault,
    )
