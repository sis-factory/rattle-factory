"""Check that a webhook really came from the sender that shares our secret."""

import hashlib
import hmac
from collections.abc import Sequence


def signed_by(secrets: Sequence[str], body: bytes, header: str | None) -> bool:
    """True if any current secret made this signature. Two secrets allow a safe rotation."""
    if not header or not header.startswith("sha256="):
        return False
    given = header.removeprefix("sha256=").encode()
    matches = [
        hmac.compare_digest(hmac.new(s.encode(), body, hashlib.sha256).hexdigest().encode(), given)
        for s in secrets
        if s
    ]
    return any(matches)


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
