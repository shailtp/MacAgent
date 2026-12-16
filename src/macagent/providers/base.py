from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user"]
    content: str


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # "finish" is terminal, and "clarify" requests a narrower diagnostic question.
    tool: str = Field(min_length=1, max_length=40)
    arguments: dict[str, str] = Field(max_length=0)


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Chunk:
    text: str = ""
    usage: Usage | None = None
    done: bool = False


class ProviderError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class Provider(Protocol):
    @property
    def is_cloud(self) -> bool: ...

    def stream(
        self, messages: tuple[Message, ...], max_tokens: int
    ) -> AsyncGenerator[Chunk, None]: ...
