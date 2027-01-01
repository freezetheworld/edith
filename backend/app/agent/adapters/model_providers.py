"""Model port over app.providers (routing, failover and usage accounting stay inside it)."""

import httpx

from app.core import ModelError
from app.providers import client as providers


class ProviderModel:
    def __init__(self, provider_id: int | None, model: str, session_id: int, prefer: str = "paid", reasoning: str = "", temperature: float | None = None, soft: bool = False) -> None:
        self.provider_id, self.model, self.session_id, self.prefer, self.reasoning, self.temperature = provider_id, model, session_id, prefer, reasoning, temperature
        self.soft = soft  # a provider asked for first by a rule (browser_model), not pinned by the person: failover stays on

    async def stream(self, messages: list[dict], tools: list[dict]):
        extra = (
            {} if self.prefer == "paid" else {"prefer": self.prefer}
        )  # paid first is the default; say so only when it differs
        if self.provider_id and not self.soft:
            extra["strict"] = True  # a chat pinned to a model (Auto off) stays on it and reports its errors
        if self.reasoning:
            extra["reasoning"] = self.reasoning
        if self.temperature is not None and self.temperature != 0.2:
            extra["temperature"] = self.temperature
        try:
            async for item in providers.stream(
                messages, self.provider_id, self.model, tools=tools, session_id=self.session_id, **extra
            ):
                yield item
        except (providers.ProviderError, httpx.HTTPError) as exc:
            raise ModelError(str(exc)) from exc
