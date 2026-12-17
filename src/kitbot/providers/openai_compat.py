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
    send_temperature: bool = True
    client: httpx.AsyncClient | None = field(default=None, repr=False)
    download_transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)

    name = "openai_compat"
    supports_vision = True

    def __post_init__(self) -> None:
        if self.client is None:
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            self.client = httpx.AsyncClient(
                base_url=self.base_url.rstrip("/"), headers=headers, timeout=self.timeout_seconds
            )

    async def chat(self, request: ChatRequest) -> ChatResult:
        messages: list[dict] = [{"role": "system", "content": request.system}]
        messages += [{"role": t.role, "content": t.text} for t in request.turns]
        if request.images and request.turns:
            last = messages[-1]
            last["content"] = [{"type": "text", "text": last["content"]}] + [
                {"type": "image_url", "image_url": {"url": image.data_uri()}}
                for image in request.images
                if image.data
            ]
        body = {
            "model": self.model,
            "messages": messages,
            self.max_tokens_param: request.max_output_tokens,
        }
        if self.send_temperature:
            body["temperature"] = request.temperature
            if request.top_p is not None:
                body["top_p"] = request.top_p
        data = await self._post("/chat/completions", body)
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        reported = usage.get("cost")
        cost = (
            float(reported)
            if isinstance(reported, int | float) and not isinstance(reported, bool)
            else self.pricing.chat_cost(input_tokens, output_tokens)
        )
        try:
            choice = data["choices"][0]
            text = ((choice.get("message") or {}).get("content") or "").strip()
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError("unexpected chat response shape", cost_usd=cost) from exc
        finish = choice.get("finish_reason")
        if not text and finish == "content_filter":
            raise ProviderRefusal("finish_reason=content_filter", cost_usd=cost)
        if not text:
            raise ProviderError(f"empty response (finish_reason={finish})", cost_usd=cost)
        return ChatResult(
            text=text,
            cost_usd=cost,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    async def image(self, prompt: str) -> ImageResult:
        if not self.image_model:
            raise ProviderUnsupported("no image_model configured")
        data = await self._post(
            "/images/generations", {"model": self.image_model, "prompt": prompt, "n": 1}
        )
        image = await image_from_response(data, self.download_transport)
        return ImageResult(image=image, cost_usd=self.pricing.usd_per_image)

    async def _post(self, path: str, body: dict) -> dict:
        try:
            response = await self.client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"request failed: {type(exc).__name__}") from exc
        try:
            return parse_response(response)
        except ProviderRefusal as exc:
            if exc.cost_usd is None and self.pricing.usd_per_refusal:
                exc.cost_usd = self.pricing.usd_per_refusal
            raise

    @property
    def cost_blind(self) -> bool:
        """True when no prices are set, so the daily cap can't see what calls cost."""
        p = self.pricing
        return not (p.input_usd_per_mtok or p.output_usd_per_mtok)

    async def aclose(self) -> None:
        await self.client.aclose()
