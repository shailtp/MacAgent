import json
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from macagent.config import ProviderName
from macagent.providers.base import Chunk, Message, ProviderError, Usage

HOSTS: dict[ProviderName, str] = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
}
SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"type": "string"},
        "arguments": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    "required": ["tool", "arguments"],
    "additionalProperties": False,
}


def _protocol_error() -> ProviderError:
    return ProviderError("provider_protocol", "The provider returned an unexpected response.")


def _object(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise _protocol_error()
    return value


def _string(value: object) -> str:
    if not isinstance(value, str):
        raise _protocol_error()
    return value


def _tokens(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 10**9:
        raise _protocol_error()
    return value


async def _body(response: httpx.Response) -> AsyncIterator[bytes]:
    status = response.status_code
    if status >= 400 or 300 <= status < 400:
        if status in {408, 429, 500, 502, 503, 504, 529}:
            raise ProviderError(
                "provider_unavailable", "The provider is temporarily unavailable.", retryable=True
            )
        raise ProviderError(
            "provider_rejected", f"The provider rejected the request (HTTP {status})."
        )
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise _protocol_error()
    size = 0
    # Mock transports may supply a buffered response instead of a live body.
    iterator = response.aiter_bytes() if response.is_stream_consumed else response.aiter_raw()
    async for block in iterator:
        size += len(block)
        if size > 65_536:
            raise ProviderError("provider_output_limit", "The provider response exceeded 64 KiB.")
        yield block


async def _json(response: httpx.Response) -> dict[str, Any]:
    return _object(b"".join([block async for block in _body(response)]))


async def _lines(response: httpx.Response) -> AsyncIterator[bytes]:
    pending = b""
    async for block in _body(response):
        lines = (pending + block).split(b"\n")
        pending = lines.pop()
        for line in lines:
            if line.strip():
                yield line.strip()
    if pending.strip():
        yield pending.strip()


@dataclass(frozen=True)
class HTTPProvider:
    name: ProviderName
    model: str
    key: str | None = field(default=None, repr=False)
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)

    @property
    def is_cloud(self) -> bool:
        return self.name != "ollama"

    async def stream(
        self, messages: tuple[Message, ...], max_tokens: int
    ) -> AsyncGenerator[Chunk, None]:
        try:
            async with httpx.AsyncClient(
                base_url=HOSTS[self.name],
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(45, connect=3),
                headers={"Accept-Encoding": "identity"},
                transport=self.transport,
            ) as client:
                if self.name == "ollama":
                    async for chunk in self._ollama(client, messages, max_tokens):
                        yield chunk
                else:
                    yield await self._cloud(client, messages, max_tokens)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            raise ProviderError(
                "provider_unavailable", "Could not reach the selected provider.", retryable=True
            ) from None
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
            raise _protocol_error() from None

    async def _ollama(
        self, client: httpx.AsyncClient, messages: tuple[Message, ...], max_tokens: int
    ) -> AsyncGenerator[Chunk, None]:
        # A loopback Ollama server can relay cloud models. Require a server-side opt-out.
        async with client.stream("GET", "/api/status") as response:
            if response.status_code == 404:
                raise ProviderError(
                    "local_policy", "Ollama must support the /api/status cloud check."
                )
            status = await _json(response)
        if not isinstance(status.get("cloud"), dict) or status["cloud"].get("disabled") is not True:
            raise ProviderError(
                "local_policy", "Disable cloud features on the Ollama server first."
            )
        payload = {
            "model": self.model,
            "stream": True,
            "format": SCHEMA,
            "think": False,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
            "options": {"num_ctx": 2048, "num_predict": max_tokens, "temperature": 0},
        }
        async with client.stream("POST", "/api/chat", json=payload) as response:
            async for line in _lines(response):
                data = _object(line)
                if "error" in data:
                    raise _protocol_error()
                content = _string(data["message"].get("content", ""))
                if data.get("done") is True:
                    usage = Usage(_tokens(data["prompt_eval_count"]), _tokens(data["eval_count"]))
                    yield Chunk(content, usage, done=True)
                    return
                if content:
                    yield Chunk(content)

    async def _cloud(
        self, client: httpx.AsyncClient, messages: tuple[Message, ...], max_tokens: int
    ) -> Chunk:
        if self.key is None:
            raise ProviderError("provider_credentials", "The selected cloud provider needs a key.")
        wire = [{"role": message.role, "content": message.content} for message in messages]
        if self.name == "openai":
            payload = {
                "model": self.model,
                "messages": wire,
                "max_completion_tokens": max_tokens,
                "store": False,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "action",
                        "strict": True,
                        "schema": SCHEMA,
                    },
                },
            }
            headers = {"Authorization": f"Bearer {self.key}"}
            async with client.stream(
                "POST", "/v1/chat/completions", json=payload, headers=headers
            ) as response:
                data = await _json(response)
            message = data["choices"][0]["message"]
            usage = data["usage"]
            return Chunk(
                _string(message["content"]),
                Usage(_tokens(usage["prompt_tokens"]), _tokens(usage["completion_tokens"])),
                done=True,
            )
        payload = {
            "model": self.model,
            "system": wire[0]["content"],
            "messages": wire[1:],
            "max_tokens": max_tokens,
            "output_config": {
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
        }
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        async with client.stream("POST", "/v1/messages", json=payload, headers=headers) as response:
            data = await _json(response)
        content = data["content"]
        if len(content) != 1 or content[0].get("type") != "text":
            raise _protocol_error()
        usage = data["usage"]
        return Chunk(
            _string(content[0]["text"]),
            Usage(_tokens(usage["input_tokens"]), _tokens(usage["output_tokens"])),
            done=True,
        )
