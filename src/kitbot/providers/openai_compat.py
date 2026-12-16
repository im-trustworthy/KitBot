"""Any OpenAI-compatible Chat Completions API: OpenAI, OpenRouter, Ollama, LM Studio, vLLM."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from .base import (
    ChatRequest,
    ChatResult,
    ImageResult,
    Provider,
    ProviderError,
    ProviderRefusal,
    ProviderUnsupported,
)
from .http import image_from_response, parse_response


@dataclass
class OpenAICompatProvider(Provider):
    base_url: str = "https://api.openai.com/v1"
    api_key: str | None = None
    timeout_seconds: float = 60.0
    max_tokens_param: str = "max_tokens"
    client: httpx.AsyncClient | None = field(default=None, repr=False)

    name = "openai_compat"

    def __post_init__(self) -> None:
        if self.client is None:
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            self.client = httpx.AsyncClient(
                base_url=self.base_url.rstrip("/"), headers=headers, timeout=self.timeout_seconds
            )

    async def chat(self, request: ChatRequest) -> ChatResult:
        messages = [{"role": "system", "content": request.system}]
        messages += [{"role": t.role, "content": t.text} for t in request.turns]
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": request.temperature,
            self.max_tokens_param: request.max_output_tokens,
        }
        data = await self._post("/chat/completions", body)
        try:
            choice = data["choices"][0]
            text = (choice.get("message") or {}).get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("unexpected chat response shape") from exc
        if choice.get("finish_reason") == "content_filter" and not text.strip():
            raise ProviderRefusal("finish_reason=content_filter")
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        return ChatResult(
            text=text.strip(),
            cost_usd=self.pricing.chat_cost(input_tokens, output_tokens),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def image(self, prompt: str) -> ImageResult:
        if not self.image_model:
            raise ProviderUnsupported("no image_model configured")
        data = await self._post(
            "/images/generations", {"model": self.image_model, "prompt": prompt, "n": 1}
        )
        image = await image_from_response(data, self.client)
        return ImageResult(image=image, cost_usd=self.pricing.usd_per_image)

    async def _post(self, path: str, body: dict) -> dict:
        try:
            response = await self.client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"request failed: {type(exc).__name__}") from exc
        return parse_response(response)

    async def aclose(self) -> None:
        await self.client.aclose()
