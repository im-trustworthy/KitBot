import base64
import json

import httpx
import pytest

from kitbot.providers import build_provider
from kitbot.providers.base import ChatRequest, Pricing, ProviderError, ProviderRefusal, Turn
from kitbot.providers.openai_compat import OpenAICompatProvider
from kitbot.providers.xai import XAIProvider, read_output, reported_cost

PNG = b"\x89PNG\r\n fake"


def mock_client(handler, base_url="https://api.test/v1") -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base_url, transport=httpx.MockTransport(handler))


def request(**kwargs) -> ChatRequest:
    base = {"system": "Be brief.", "turns": [Turn("user", "Sam: hi")], "max_output_tokens": 200}
    base.update(kwargs)
    return ChatRequest(**base)


XAI_OK = {
    "status": "completed",
    "output": [
        {"type": "web_search_call", "id": "ws_1"},
        {"type": "reasoning", "id": "rs_1", "summary": []},
        {
            "type": "message",
            "role": "assistant",
            "content": [
                {
                    "type": "output_text",
                    "text": "It's sunny in Lima.",
                    "annotations": [
                        {"type": "url_citation", "url": "https://weather.example/lima"}
                    ],
                }
            ],
        },
    ],
    "usage": {"input_tokens": 120, "output_tokens": 9, "cost_in_usd_ticks": 52_000_000},
}


async def test_xai_chat_request_and_response():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=XAI_OK)

    provider = XAIProvider(model="grok-test", client=mock_client(handler))
    result = await provider.chat(request(web_search=True, x_search=True, temperature=1.4))

    assert seen["path"] == "/v1/responses"
    body = seen["body"]
    assert body["model"] == "grok-test"
    assert body["instructions"] == "Be brief."
    assert body["input"] == [{"role": "user", "content": "Sam: hi"}]
    assert body["store"] is False
    assert body["temperature"] == 1.0
    assert body["max_output_tokens"] == 200
    assert body["tools"] == [{"type": "web_search"}, {"type": "x_search"}]
    assert body["max_turns"] == 3
    assert "search_parameters" not in body

    assert result.text == "It's sunny in Lima."
    assert result.sources == ("https://weather.example/lima",)
    assert result.cost_usd == pytest.approx(0.0052)
    assert (result.input_tokens, result.output_tokens) == (120, 9)


async def test_xai_without_search_sends_no_tools():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=XAI_OK)

    await XAIProvider(model="m", client=mock_client(handler)).chat(request())
    assert "tools" not in seen["body"]
    assert "max_turns" not in seen["body"]


async def test_xai_falls_back_to_configured_prices():
    body = dict(
        XAI_OK,
        usage={
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "num_server_side_tools_used": 2,
        },
    )
    provider = XAIProvider(
        model="m",
        pricing=Pricing(input_usd_per_mtok=1.0, output_usd_per_mtok=2.0, usd_per_search_call=0.005),
        client=mock_client(lambda req: httpx.Response(200, json=body)),
    )
    result = await provider.chat(request())
    assert result.cost_usd == pytest.approx(3.01)


@pytest.mark.parametrize(
    "status, payload, error",
    [
        (400, {"error": "Content violates usage guidelines (moderation)"}, ProviderRefusal),
        (422, {"error": {"message": "blocked by safety filter"}}, ProviderRefusal),
        (401, {"error": "Incorrect API key"}, ProviderError),
        (429, {"error": "rate limited"}, ProviderError),
        (500, "upstream exploded", ProviderError),
    ],
)
async def test_xai_errors(status, payload, error):
    def handler(req):
        if isinstance(payload, str):
            return httpx.Response(status, text=payload)
        return httpx.Response(status, json=payload)

    provider = XAIProvider(model="m", client=mock_client(handler))
    with pytest.raises(error) as caught:
        await provider.chat(request(turns=[Turn("user", "Sam: my private words")]))
    assert "private words" not in str(caught.value)
    if error is ProviderError:
        assert not isinstance(caught.value, ProviderRefusal)


async def test_xai_refusal_content_part():
    body = {"output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}
    provider = XAIProvider(model="m", client=mock_client(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ProviderRefusal):
        await provider.chat(request())


async def test_xai_empty_output_is_an_error():
    body = {
        "status": "incomplete",
        "incomplete_details": {"reason": "max_output_tokens"},
        "output": [],
    }
    provider = XAIProvider(model="m", client=mock_client(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ProviderError, match="max_output_tokens"):
        await provider.chat(request())


async def test_xai_network_error():
    def handler(req):
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(ProviderError, match="ConnectTimeout"):
        await XAIProvider(model="m", client=mock_client(handler)).chat(request())


async def test_xai_image():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "data": [{"b64_json": base64.b64encode(PNG).decode(), "mime_type": "image/png"}],
                "usage": {"cost_in_usd_ticks": 400_000_000},
            },
        )

    provider = XAIProvider(model="m", image_model="img-test", client=mock_client(handler))
    result = await provider.image("a cat")
    assert seen["path"] == "/v1/images/generations"
    assert seen["body"] == {
        "model": "img-test",
        "prompt": "a cat",
        "n": 1,
        "response_format": "b64_json",
    }
    assert result.image.data == PNG
    assert result.image.mime_type == "image/png"
    assert result.cost_usd == pytest.approx(0.04)


async def test_image_url_is_downloaded():
    def handler(req):
        if req.url.path.endswith("/images/generations"):
            return httpx.Response(200, json={"data": [{"url": "https://cdn.test/x.jpg"}]})
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    downloads = []

    def cdn(req):
        downloads.append(req)
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    provider = XAIProvider(
        model="m",
        image_model="i",
        api_key="xai-secret",
        pricing=Pricing(usd_per_image=0.02),
        client=mock_client(handler),
        download_transport=httpx.MockTransport(cdn),
    )
    result = await provider.image("a dog")
    assert result.image.data == PNG
    assert result.cost_usd == 0.02
    assert downloads[0].url.host == "cdn.test"
    assert "authorization" not in downloads[0].headers


def test_read_output_ignores_non_message_items():
    text, refused, sources = read_output([{"type": "reasoning"}, "junk", None])
    assert (text, refused, sources) == ("", False, [])


def test_reported_cost():
    assert reported_cost({"cost_in_usd_ticks": 10_000_000_000}) == 1.0
    assert reported_cost({"cost_in_nano_usd": 500_000_000}) == 0.5
    assert reported_cost({}) is None


async def test_openai_compat_chat():
    seen = {}

    def handler(req):
        seen["path"] = req.url.path
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": " Hi there. "}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
        )

    provider = OpenAICompatProvider(
        model="gpt-test",
        pricing=Pricing(input_usd_per_mtok=1, output_usd_per_mtok=4),
        max_tokens_param="max_completion_tokens",
        client=mock_client(handler),
    )
    result = await provider.chat(request(web_search=True))
    assert seen["path"] == "/v1/chat/completions"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "Be brief."}
    assert seen["body"]["max_completion_tokens"] == 200
    assert "tools" not in seen["body"]
    assert result.text == "Hi there."
    assert result.cost_usd == pytest.approx(0.003)
    assert not provider.supports_search


async def test_openai_compat_content_filter():
    def handler(req):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]}
        )

    provider = OpenAICompatProvider(model="m", client=mock_client(handler))
    with pytest.raises(ProviderRefusal):
        await provider.chat(request())


def test_build_provider(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    provider = build_provider(
        {"kind": "xai", "model": "m", "api_key_env": "XAI_API_KEY", "image_model": "i"}
    )
    assert isinstance(provider, XAIProvider)
    assert provider.client.headers["authorization"] == "Bearer test-key"
    assert provider.supports_images


def test_build_provider_needs_a_key(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="XAI_API_KEY"):
        build_provider({"kind": "xai", "model": "m", "api_key_env": "XAI_API_KEY"})


def test_build_openai_compat_needs_base_url():
    with pytest.raises(ProviderError, match="base_url"):
        build_provider({"kind": "openai_compat", "model": "m", "api_key_env": "NONE"})
    provider = build_provider(
        {
            "kind": "openai_compat",
            "model": "m",
            "api_key_env": "NONE",
            "base_url": "http://localhost:11434/v1",
        }
    )
    assert isinstance(provider, OpenAICompatProvider)
    assert not provider.supports_images


async def test_xai_turns_off_inline_citations_and_strips_any_left():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "It is sunny.[[1]](https://w.test/a) Warm too. [[2]](https://w.test/b)",
                            }
                        ],
                    }
                ],
                "usage": {"cost_in_usd_ticks": 10_000_000},
            },
        )

    provider = XAIProvider(model="m", client=mock_client(handler))
    result = await provider.chat(request(web_search=True))
    assert seen["include"] == ["no_inline_citations"]
    assert result.text == "It is sunny. Warm too."


async def test_xai_blocked_request_is_charged_the_refusal_fee():
    def handler(req):
        return httpx.Response(403, json={"error": "Content violates usage guidelines"})

    provider = XAIProvider(
        model="m", pricing=Pricing(usd_per_refusal=0.05), client=mock_client(handler)
    )
    with pytest.raises(ProviderRefusal) as caught:
        await provider.chat(request())
    assert caught.value.cost_usd == 0.05


async def test_xai_empty_reply_still_reports_its_cost():
    def handler(req):
        return httpx.Response(
            200,
            json={
                "output": [],
                "status": "incomplete",
                "usage": {"cost_in_usd_ticks": 900_000_000},
            },
        )

    provider = XAIProvider(model="m", client=mock_client(handler))
    with pytest.raises(ProviderError) as caught:
        await provider.chat(request())
    assert caught.value.cost_usd == pytest.approx(0.09)


async def test_openai_compat_empty_reply_is_an_error():
    def handler(req):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": None}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 200, "cost": 0.003},
            },
        )

    provider = OpenAICompatProvider(model="m", client=mock_client(handler))
    with pytest.raises(ProviderError, match="finish_reason=length") as caught:
        await provider.chat(request())
    assert caught.value.cost_usd == 0.003


async def test_openai_compat_can_leave_out_temperature_and_uses_reported_cost():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.0004},
            },
        )

    provider = OpenAICompatProvider(model="m", send_temperature=False, client=mock_client(handler))
    result = await provider.chat(request())
    assert "temperature" not in seen
    assert result.cost_usd == 0.0004
    assert provider.cost_blind
