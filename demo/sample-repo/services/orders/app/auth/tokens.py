"""Issuing and checking signed bearer tokens (HMAC-SHA256 JWTs)."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional


class InvalidToken(Exception):
    pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def issue_token(subject: str, secret: str, ttl_seconds: int = 3600) -> str:
    """Create a signed token for a user that expires after ttl_seconds."""
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64(json.dumps({"sub": subject, "exp": int(time.time()) + ttl_seconds}).encode())
    signature = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64(signature)}"


def validate_token(token: str, secret: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Check a bearer token's signature and expiry and return its claims."""
    try:
        header, payload, signature = token.split(".")
    except ValueError:
        raise InvalidToken("malformed token")
    expected = hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(_b64(expected), signature):
        raise InvalidToken("bad signature")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    if claims.get("exp", 0) < (now or time.time()):
        raise InvalidToken("token expired")
    return claims
