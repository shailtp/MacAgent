import asyncio
import json

import httpx
import pytest

from macagent.config import ProviderName
from macagent.providers.base import Chunk, Message, Provider, ProviderError
from macagent.providers.http import HTTPProvider

MESSAGES = (Message("system", "policy"), Message("user", "minimized"))
ACTION = '{"tool":"finish","arguments":{}}'


def collect(provider: Provider) -> list[Chunk]:
    async def read() -> list[Chunk]:
        return [chunk async for chunk in provider.stream(MESSAGES, 100)]

    return asyncio.run(read())


def test_ollama_streams_json_and_reports_usage() -> None:
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        paths.append(request.url.path)
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"cloud": {"disabled": True}})
        body = json.loads(request.content)
        assert body["stream"] is True and body["options"]["num_predict"] == 100
        frames = [
            {"message": {"content": ACTION}, "done": False},
            {"message": {}, "done": True, "eval_count": 12, "prompt_eval_count": 20},
        ]
        return httpx.Response(200, content="\n".join(json.dumps(frame) for frame in frames))

    chunks = collect(HTTPProvider("ollama", "test", transport=httpx.MockTransport(respond)))
    assert paths == ["/api/status", "/api/chat"]
    assert len(chunks) == 2 and chunks[0].text == ACTION and chunks[1].done
    assert chunks[1].usage is not None and chunks[1].usage.output_tokens == 12


@pytest.mark.parametrize("status", [200, 302, 404])
def test_ollama_refuses_unverified_cloud_policy_and_redirect(status: int) -> None:
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(
            status,
            json={"cloud": {"disabled": False}},
            headers={"Location": "https://example.invalid"},
        )

    with pytest.raises(ProviderError):
        collect(HTTPProvider("ollama", "test", transport=httpx.MockTransport(respond)))
    assert paths == ["/api/status"]


@pytest.mark.parametrize("name", ["openai", "anthropic"])
def test_optional_cloud_wire_shapes(name: ProviderName) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.scheme == "https"
        assert "fixture-key" not in str(body)
        if name == "openai":
            assert (
                request.url.host == "api.openai.com" and request.url.path == "/v1/chat/completions"
            )
            assert request.headers["Authorization"] == "Bearer fixture-key"
            assert body["response_format"]["json_schema"]["strict"] is True
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": ACTION}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 12},
                },
            )
        assert request.url.host == "api.anthropic.com" and request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "fixture-key"
        assert (
            body["system"] == "policy" and body["output_config"]["format"]["type"] == "json_schema"
        )
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": ACTION}],
                "usage": {"input_tokens": 20, "output_tokens": 12},
            },
        )

    provider = HTTPProvider(name, "test", "fixture-key", httpx.MockTransport(respond))
    reply = collect(provider)[0]
    assert reply.done and reply.text == ACTION
    assert reply.usage is not None and reply.usage.input_tokens == 20
    assert "fixture-key" not in repr(provider)


def test_provider_errors_skip_response_bodies_and_redact() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(503, text="fixture-secret"))
    with pytest.raises(ProviderError) as exc:
        collect(HTTPProvider("ollama", "test", transport=transport))
    assert exc.value.retryable
    assert "fixture-secret" not in str(exc.value)
