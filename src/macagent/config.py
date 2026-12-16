import os
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

ProviderName = Literal["ollama", "openai", "anthropic"]
DEFAULT_MODELS: dict[ProviderName, str] = {
    "ollama": "qwen2.5:7b",
    "openai": "gpt-4.1-mini",
    "anthropic": "claude-haiku-4-5",
}
CLOUD_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


class ConfigError(Exception):
    pass


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: ProviderName = "ollama"
    model: str | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}", value):
            raise ValueError("Use a model identifier without a URL or path.")
        return value


def load_config(path: Path | None = None) -> Configuration:
    path = path if path is not None else Path.home() / ".config/macagent/config.toml"
    try:
        with path.open("rb") as stream:
            data = stream.read(8193)
    except FileNotFoundError:
        return Configuration()
    except OSError:
        raise ConfigError("Could not read the MacAgent configuration.") from None
    if len(data) > 8192:
        raise ConfigError("The MacAgent configuration exceeds 8 KiB.")
    try:
        return Configuration.model_validate(tomllib.loads(data.decode("utf-8")))
    except (UnicodeError, ValueError, ValidationError):
        raise ConfigError("Invalid configuration. Only provider and model are accepted.") from None


def credential(provider: ProviderName, local_only: bool, allow_cloud: bool) -> str | None:
    if provider == "ollama":
        return None
    if local_only or not allow_cloud:
        raise ConfigError("Cloud providers require --allow-cloud and cannot run with --local-only.")
    variable = CLOUD_KEYS[provider]
    key = os.environ.get(variable, "")
    if not re.fullmatch(r"[!-~]{1,1024}", key):
        raise ConfigError(f"Set {variable} in your environment before using this provider.")
    return key
