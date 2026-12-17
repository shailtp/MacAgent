import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from macagent.security.paths import PolicyError


@dataclass(frozen=True)
class Challenge:
    code: str
    digest: bytes
    expires: float


class Approval:
    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self._pending: Challenge | None = None

    def offer(self, canonical: bytes) -> Challenge:
        code = secrets.token_hex(4)
        challenge = Challenge(code, self._digest(code, canonical), time.monotonic() + 60)
        self._pending = challenge
        return challenge

    def consume(self, canonical: bytes, response: str, *, interactive: bool) -> None:
        challenge, self._pending = self._pending, None
        if not interactive or challenge is None or time.monotonic() >= challenge.expires:
            raise PolicyError("Interactive approval is missing, expired, or already used.")
        if response != f"approve {challenge.code}" or not hmac.compare_digest(
            challenge.digest, self._digest(challenge.code, canonical)
        ):
            raise PolicyError("Approval does not match this exact action and target.")

    def _digest(self, code: str, canonical: bytes) -> bytes:
        return hmac.digest(self._key, code.encode() + canonical, hashlib.sha256)
