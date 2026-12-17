"""Model providers. ``build_provider`` picks one from config."""

from __future__ import annotations

import os

from .base import (
    ChatRequest,
    ChatResult,
    ImageResult,
    Pricing,
    Provider,
    ProviderError,
    ProviderRefusal,
    ProviderUnsupported,
    Turn,
    VideoResult,
)
from .openai_compat import OpenAICompatProvider
from .xai import XAIProvider

__all__ = [
    "ChatRequest",
    "ChatResult",
    "ImageResult",
    "OpenAICompatProvider",
    "Pricing",
    "Provider",
    "ProviderError",
    "ProviderRefusal",
    "ProviderUnsupported",
    "Turn",
    "VideoResult",
    "XAIProvider",
    "build_provider",
]


def build_provider(cfg: dict) -> Provider:
    kind = cfg.get("kind", "xai")
    api_key = os.environ.get(cfg.get("api_key_env") or "", "") or None
    pricing = Pricing(
        input_usd_per_mtok=float(cfg.get("input_usd_per_mtok") or 0),
        output_usd_per_mtok=float(cfg.get("output_usd_per_mtok") or 0),
        usd_per_image=float(cfg.get("usd_per_image") or 0),
        usd_per_search_call=float(cfg.get("usd_per_search_call") or 0),
        usd_per_refusal=float(cfg.get("usd_per_refusal") or 0),
        usd_per_video_second=float(cfg.get("usd_per_video_second") or 0),
    )
    common = {
        "model": cfg["model"],
        "image_model": cfg.get("image_model") or None,
        "pricing": pricing,
        "api_key": api_key,
        "timeout_seconds": float(cfg.get("timeout_seconds") or 90),
    }
    if kind == "xai":
        if not api_key:
            raise ProviderError(f"set {cfg.get('api_key_env')} in .env (get a key at console.x.ai)")
        return XAIProvider(
            **common,
            base_url=cfg.get("base_url") or "https://api.x.ai/v1",
            max_tool_turns=int(cfg.get("max_tool_turns") or 3),
            reasoning_effort=cfg.get("reasoning_effort") or None,
            video_model=cfg.get("video_model") or None,
            video_seconds=int(cfg.get("video_seconds") or 6),
            video_resolution=cfg.get("video_resolution") or "480p",
        )
    if kind == "openai_compat":
        if not cfg.get("base_url"):
            raise ProviderError("provider.base_url is required for openai_compat")
        return OpenAICompatProvider(
            **common,
            base_url=cfg["base_url"],
            max_tokens_param=cfg.get("max_tokens_param") or "max_tokens",
            send_temperature=cfg.get("send_temperature", True) is not False,
        )
    raise ProviderError(f"unknown provider kind '{kind}' (use xai or openai_compat)")
