"""HTTP helpers shared by the providers."""

from __future__ import annotations

import base64

import httpx

from ..core.message import Image, Video
from .base import ProviderError, ProviderRefusal, looks_like_refusal, summarize_http_error


def parse_response(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = response.text[:300]
    if response.status_code >= 400:
        reason = summarize_http_error(response.status_code, data)
        if looks_like_refusal(response.status_code, data):
            raise ProviderRefusal(reason)
        raise ProviderError(reason)
    if not isinstance(data, dict):
        raise ProviderError("response was not a JSON object")
    return data


async def image_from_response(
    data: dict, transport: httpx.AsyncBaseTransport | None = None
) -> Image:
    """Read the first image from an image API response.

    A URL is downloaded with a fresh client that has no Authorization header, because image URLs
    often point at a CDN or storage host that must never see the provider's API key.
    """
    try:
        item = data["data"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError("unexpected image response shape") from exc
    mime = item.get("mime_type") or "image/png"
    if item.get("b64_json"):
        return Image(data=base64.b64decode(item["b64_json"]), mime_type=mime)
    url = item.get("url")
    if not url:
        raise ProviderError("image response had neither b64_json nor url")
    if not str(url).startswith("https://"):
        return Image(url=url, mime_type=mime)
    try:
        async with httpx.AsyncClient(
            timeout=30, follow_redirects=True, transport=transport
        ) as plain:
            download = await plain.get(url)
            download.raise_for_status()
    except httpx.HTTPError:
        return Image(url=url, mime_type=mime)
    content_type = download.headers.get("content-type", mime).split(";")[0]
    return Image(data=download.content, url=url, mime_type=content_type)


async def download(
    url: str, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 60
) -> tuple[bytes, str]:
    """Fetch a file the provider made, with a fresh client that never sends the API key."""
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=True, transport=transport
    ) as plain:
        response = await plain.get(url)
        response.raise_for_status()
    return response.content, response.headers.get("content-type", "").split(";")[0]


async def video_from_url(url: str, transport: httpx.AsyncBaseTransport | None = None) -> Video:
    """Download a finished video so adapters can upload it; fall back to the link."""
    if not str(url).startswith("https://"):
        return Video(url=url)
    try:
        data, content_type = await download(url, transport, timeout=120)
    except httpx.HTTPError:
        return Video(url=url)
    return Video(data=data, url=url, mime_type=content_type or "video/mp4")
