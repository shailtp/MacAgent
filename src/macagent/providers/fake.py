import json
from collections import deque
from collections.abc import AsyncGenerator, Iterable

from macagent.providers.base import Chunk, Message, Proposal, ProviderError, Usage


class FakeProvider:
    """Script streamed replies and capture requests without contacting a model."""

    def __init__(
        self, replies: Iterable[str | Proposal | ProviderError], *, is_cloud: bool = False
    ) -> None:
        self.replies = deque(replies)
        self.requests: list[tuple[Message, ...]] = []
        self.is_cloud = is_cloud

    async def stream(
        self, messages: tuple[Message, ...], max_tokens: int
    ) -> AsyncGenerator[Chunk, None]:
        self.requests.append(messages)
        if not self.replies:
            raise ProviderError("provider_unavailable", "No fake response is available.")
        reply = self.replies.popleft()
        if isinstance(reply, ProviderError):
            raise reply
        text = json.dumps(reply.model_dump()) if isinstance(reply, Proposal) else reply
        middle = len(text) // 2
        yield Chunk(text=text[:middle])
        yield Chunk(text=text[middle:], usage=Usage(1, min(len(text), max_tokens)), done=True)
