"""The provider interface: one chat call and one image call, with search on or off."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..core.message import Image, Video


class ProviderError(Exception):
    """The provider failed. The message is safe to log: it never holds chat content.

    ``cost_usd`` is what the failed call was billed, when the provider bills for it, so the
    daily cap still counts it.
    """

    def __init__(self, message: str = "", cost_usd: float | None = None):
        super().__init__(message)
        self.cost_usd = cost_usd


class ProviderRefusal(ProviderError):
    """The provider's content filter declined the request."""


class ProviderUnsupported(ProviderError):
    """The provider has no such capability, such as image generation."""


@dataclass(frozen=True)
class Turn:
    role: str
    text: str


@dataclass(frozen=True)
class ChatRequest:
    system: str
    turns: list[Turn]
    temperature: float = 0.7
    max_output_tokens: int = 300
    web_search: bool = False
    x_search: bool = False
    top_p: float | None = None
    # Pictures that go with the last turn.
    images: tuple[Image, ...] = ()


@dataclass(frozen=True)
class ChatResult:
    text: str
    cost_usd: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImageResult:
    image: Image
    cost_usd: float | None = None


@dataclass(frozen=True)
class VideoResult:
    video: Video
    cost_usd: float | None = None


@dataclass(frozen=True)
class Pricing:
    """Prices from config, used when the provider does not report the cost itself."""

    input_usd_per_mtok: float = 0.0
    output_usd_per_mtok: float = 0.0
    usd_per_image: float = 0.0
    usd_per_search_call: float = 0.0
    usd_per_refusal: float = 0.0
    usd_per_video_second: float = 0.0

    def chat_cost(self, input_tokens: int, output_tokens: int, search_calls: int = 0) -> float:
        return (
            input_tokens * self.input_usd_per_mtok / 1_000_000
            + output_tokens * self.output_usd_per_mtok / 1_000_000
            + search_calls * self.usd_per_search_call
        )


@dataclass
class Provider(ABC):
    model: str
    image_model: str | None = None
    pricing: Pricing = field(default_factory=Pricing)

    name = "provider"
    supports_search = False
    supports_vision = False

    @property
    def supports_images(self) -> bool:
        return bool(self.image_model)

    @property
    def supports_edits(self) -> bool:
        return False

    @property
    def supports_video(self) -> bool:
        return False

    @property
    def cost_blind(self) -> bool:
        """True when this provider can't tell the daily cap what calls cost."""
        return False

    @abstractmethod
    async def chat(self, request: ChatRequest) -> ChatResult: ...

    async def image(self, prompt: str) -> ImageResult:
        raise ProviderUnsupported(f"{self.name} has no image model configured")

    async def edit_image(self, prompt: str, image: Image) -> ImageResult:
        raise ProviderUnsupported(f"{self.name} can't edit pictures")

    async def video(self, prompt: str, image: Image | None = None) -> VideoResult:
        raise ProviderUnsupported(f"{self.name} can't make videos")

    async def aclose(self) -> None:
        return None


def summarize_http_error(status: int, body: object) -> str:
    """Turn an error response into a short, loggable reason without echoing the prompt."""
    message = ""
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            message = str(err.get("message") or err.get("code") or err.get("type") or "")
        elif isinstance(err, str):
            message = err
    elif isinstance(body, str):
        message = body
    message = " ".join(message.split())[:160]
    return f"HTTP {status}" + (f": {message}" if message else "")


REFUSAL_HINTS = (
    "content policy",
    "content_policy",
    "content filter",
    "content_filter",
    "moderation",
    "safety",
    "violates",
    "not allowed to generate",
    "unsafe",
)


def looks_like_refusal(status: int, body: object) -> bool:
    if status not in (400, 403, 422):
        return False
    text = str(body).lower()
    return any(hint in text for hint in REFUSAL_HINTS)
