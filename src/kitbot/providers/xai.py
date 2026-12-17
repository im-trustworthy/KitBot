"""xAI: the Responses API with server-side web and X search and picture input, plus image
generation, image editing and video generation."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field

import httpx

from ..core.message import Image
from .base import (
    ChatRequest,
    ChatResult,
    ImageResult,
    Provider,
    ProviderError,
    ProviderRefusal,
    ProviderUnsupported,
    VideoResult,
)
from .http import image_from_response, parse_response, video_from_url

USD_TICKS = 10_000_000_000
NANO_USD = 1_000_000_000
INLINE_CITATION = re.compile(r"\s?\[\[\d+\]\]\([^)\s]*\)")


@dataclass
class XAIProvider(Provider):
    base_url: str = "https://api.x.ai/v1"
    api_key: str | None = None
    timeout_seconds: float = 90.0
    max_tool_turns: int = 3
    reasoning_effort: str | None = None
    video_model: str | None = None
    video_seconds: int = 6
    video_resolution: str = "480p"
    video_timeout_seconds: float = 600.0
    video_poll_seconds: float = 5.0
    client: httpx.AsyncClient | None = field(default=None, repr=False)
    download_transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)

    name = "xai"
    supports_search = True
    supports_vision = True

    @property
    def supports_edits(self) -> bool:
        return bool(self.image_model)

    @property
    def supports_video(self) -> bool:
        return bool(self.video_model)

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = httpx.AsyncClient(
                base_url=self.base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=self.timeout_seconds,
            )

    async def chat(self, request: ChatRequest) -> ChatResult:
        turns: list[dict] = [{"role": t.role, "content": t.text} for t in request.turns]
        if request.images and turns:
            last = turns[-1]
            last["content"] = [{"type": "input_text", "text": last["content"]}] + [
                {"type": "input_image", "image_url": image.data_uri()}
                for image in request.images
                if image.data
            ]
        body: dict = {
            "model": self.model,
            "instructions": request.system,
            "input": turns,
            "temperature": min(request.temperature, 1.0),
            "max_output_tokens": request.max_output_tokens,
            "store": False,
        }
        if request.top_p is not None:
            body["top_p"] = request.top_p
        tools = []
        if request.web_search:
            tools.append({"type": "web_search"})
        if request.x_search:
            tools.append({"type": "x_search"})
        if tools:
            body["tools"] = tools
            body["max_turns"] = self.max_tool_turns
            # Sources are listed after the reply instead of as [[1]](url) links inside it.
            body["include"] = ["no_inline_citations"]
        if self.reasoning_effort:
            body["reasoning"] = {"effort": self.reasoning_effort}

        data = await self._post("/responses", body)
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        cost = reported_cost(usage)
        if cost is None:
            tool_calls = int(usage.get("num_server_side_tools_used") or 0)
            cost = self.pricing.chat_cost(input_tokens, output_tokens, tool_calls)

        text, refusal, sources = read_output(data.get("output"))
        text = INLINE_CITATION.sub("", text).strip()
        if refusal and not text:
            raise ProviderRefusal("model refused", cost_usd=cost or self.pricing.usd_per_refusal)
        if not text:
            reason = (data.get("incomplete_details") or {}).get("reason") or data.get("status")
            if reason and any(w in str(reason).lower() for w in ("filter", "moderation", "safety")):
                raise ProviderRefusal(
                    f"incomplete: {reason}", cost_usd=cost or self.pricing.usd_per_refusal
                )
            raise ProviderError(
                f"empty response (status={data.get('status')}, reason={reason})", cost_usd=cost
            )
        for url in data.get("citations") or []:
            if isinstance(url, str) and url not in sources:
                sources.append(url)

        return ChatResult(
            text=text,
            cost_usd=cost,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            sources=tuple(sources),
        )

    async def image(self, prompt: str) -> ImageResult:
        if not self.image_model:
            raise ProviderUnsupported("no image_model configured")
        data = await self._post(
            "/images/generations",
            {"model": self.image_model, "prompt": prompt, "n": 1, "response_format": "b64_json"},
        )
        image = await image_from_response(data, self.download_transport)
        cost = reported_cost(data.get("usage") or {})
        return ImageResult(
            image=image, cost_usd=self.pricing.usd_per_image if cost is None else cost
        )

    async def edit_image(self, prompt: str, image: Image) -> ImageResult:
        if not self.image_model:
            raise ProviderUnsupported("no image_model configured")
        if not image.data:
            raise ProviderError("the picture could not be read")
        data = await self._post(
            "/images/edits",
            {
                "model": self.image_model,
                "prompt": prompt,
                "image": {"url": image.data_uri(), "type": "image_url"},
            },
        )
        edited = await image_from_response(data, self.download_transport)
        cost = reported_cost(data.get("usage") or {})
        # Edits are billed for the picture in and the picture out.
        return ImageResult(
            image=edited, cost_usd=2 * self.pricing.usd_per_image if cost is None else cost
        )

    async def video(self, prompt: str, image: Image | None = None) -> VideoResult:
        """Start a clip, wait for it, and download it. Takes from seconds to a few minutes."""
        if not self.video_model:
            raise ProviderUnsupported("no video_model configured")
        body: dict = {
            "model": self.video_model,
            "duration": self.video_seconds,
            "resolution": self.video_resolution,
        }
        if prompt:
            body["prompt"] = prompt
        if image is not None and image.data:
            body["image"] = {"url": image.data_uri()}
        started = await self._post("/videos/generations", body)
        request_id = started.get("request_id")
        if not request_id:
            raise ProviderError("video request returned no request_id")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.video_timeout_seconds
        while True:
            await asyncio.sleep(self.video_poll_seconds)
            data = await self._get(f"/videos/{request_id}")
            status = data.get("status")
            if status == "done":
                break
            if status in ("failed", "expired"):
                error = data.get("error") or {}
                code = error.get("code") if isinstance(error, dict) else None
                reason = f"video {status}" + (f": {code}" if code else "")
                if "moderat" in str(error).lower():
                    raise ProviderRefusal(reason, cost_usd=reported_cost(data.get("usage") or {}))
                raise ProviderError(reason)
            if loop.time() > deadline:
                raise ProviderError("video took too long")

        clip = data.get("video") or {}
        seconds = clip.get("duration") or self.video_seconds
        cost = reported_cost(data.get("usage") or {})
        if cost is None:
            cost = float(seconds) * self.pricing.usd_per_video_second
        if clip.get("respect_moderation") is False:
            raise ProviderRefusal("video filtered by moderation", cost_usd=cost)
        if not clip.get("url"):
            raise ProviderError("finished video has no url", cost_usd=cost)
        return VideoResult(
            video=await video_from_url(clip["url"], self.download_transport), cost_usd=cost
        )

    async def _get(self, path: str) -> dict:
        try:
            response = await self.client.get(path)
        except httpx.HTTPError as exc:
            raise ProviderError(f"request failed: {type(exc).__name__}") from exc
        return parse_response(response)

    async def _post(self, path: str, body: dict) -> dict:
        try:
            response = await self.client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"request failed: {type(exc).__name__}") from exc
        try:
            return parse_response(response)
        except ProviderRefusal as exc:
            # xAI bills a fee for a request its usage policy blocks before generating.
            if exc.cost_usd is None:
                exc.cost_usd = self.pricing.usd_per_refusal
            raise

    async def aclose(self) -> None:
        await self.client.aclose()


def read_output(output: object) -> tuple[str, bool, list[str]]:
    """Collect the assistant text, whether it refused, and any cited URLs."""
    parts: list[str] = []
    refused = False
    sources: list[str] = []
    for item in output if isinstance(output, list) else []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "output_text" and part.get("text"):
                parts.append(part["text"])
                for note in part.get("annotations") or []:
                    url = note.get("url") if isinstance(note, dict) else None
                    if url and url not in sources:
                        sources.append(url)
            elif part.get("type") == "refusal":
                refused = True
    return "\n".join(parts).strip(), refused, sources


def reported_cost(usage: dict) -> float | None:
    """The billed cost the API reports, in USD, or None when it reports none."""
    ticks = usage.get("cost_in_usd_ticks")
    if isinstance(ticks, int | float):
        return ticks / USD_TICKS
    nano = usage.get("cost_in_nano_usd")
    if isinstance(nano, int | float):
        return nano / NANO_USD
    return None
