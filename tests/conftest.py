from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from kitbot.core.bot import Bot, Features
from kitbot.core.limits import Limits
from kitbot.core.memory import Memory
from kitbot.core.message import Image, IncomingMessage, Picture, Video
from kitbot.core.persona import load_persona
from kitbot.providers.base import (
    ChatRequest,
    ChatResult,
    ImageResult,
    Provider,
    ProviderError,
    ProviderRefusal,
    VideoResult,
)


@dataclass
class FakeProvider(Provider):
    """Records every request and answers from a script."""

    model: str = "fake-model"
    image_model: str | None = "fake-image"
    replies: list[str] = field(default_factory=lambda: ["Hello from the fake."])
    cost: float = 0.01
    fail_with: Exception | None = None
    sources: tuple[str, ...] = ()
    requests: list[ChatRequest] = field(default_factory=list)
    image_prompts: list[str] = field(default_factory=list)
    edits: list[tuple[str, Image]] = field(default_factory=list)
    videos: list[tuple[str, Image | None]] = field(default_factory=list)
    video_model: str | None = "fake-video"

    name = "fake"
    supports_search = True
    supports_vision = True

    @property
    def supports_edits(self) -> bool:
        return bool(self.image_model)

    @property
    def supports_video(self) -> bool:
        return bool(self.video_model)

    async def chat(self, request: ChatRequest) -> ChatResult:
        self.requests.append(request)
        if self.fail_with:
            raise self.fail_with
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return ChatResult(
            text, cost_usd=self.cost, input_tokens=10, output_tokens=5, sources=self.sources
        )

    async def image(self, prompt: str) -> ImageResult:
        self.image_prompts.append(prompt)
        if self.fail_with:
            raise self.fail_with
        return ImageResult(Image(data=b"\x89PNG fake", mime_type="image/png"), cost_usd=0.04)

    async def edit_image(self, prompt: str, image: Image) -> ImageResult:
        self.edits.append((prompt, image))
        if self.fail_with:
            raise self.fail_with
        return ImageResult(Image(data=b"\x89PNG edited", mime_type="image/png"), cost_usd=0.08)

    async def video(self, prompt: str, image: Image | None = None) -> VideoResult:
        self.videos.append((prompt, image))
        if self.fail_with:
            raise self.fail_with
        return VideoResult(Video(data=b"fake mp4"), cost_usd=0.48)


def picture(data: bytes = b"\xff\xd8 jpeg", fail: bool = False) -> Picture:
    """A picture someone sent; records each download in ``picture.fetched``."""
    fetched: list[int] = []

    async def fetch() -> Image:
        fetched.append(1)
        if fail:
            raise OSError("download failed")
        return Image(data=data, mime_type="image/jpeg")

    made = Picture(fetch)
    object.__setattr__(made, "fetched", fetched)
    return made


def message(text: str, **kwargs) -> IncomingMessage:
    defaults = {
        "platform": "telegram",
        "chat_id": "-100",
        "user_id": "42",
        "user_name": "Sam",
        "message_id": "7",
    }
    defaults.update(kwargs)
    return IncomingMessage(text=text, **defaults)


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def make_bot(provider):
    def build(**kwargs) -> Bot:
        limits = kwargs.pop("limits", None) or Limits(allowed_chats=["telegram:-100"])
        return Bot(
            persona=kwargs.pop("persona", None) or load_persona("default"),
            provider=kwargs.pop("provider", provider),
            memory=kwargs.pop("memory", None) or Memory(4),
            limits=limits,
            features=kwargs.pop("features", None) or Features(),
            **kwargs,
        )

    return build


__all__ = ["FakeProvider", "ProviderError", "ProviderRefusal", "message"]
