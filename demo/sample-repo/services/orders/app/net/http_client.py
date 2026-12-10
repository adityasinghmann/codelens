import json
import urllib.request
from typing import Any, Dict, Optional

from .retry import retry_with_backoff


class HttpClient:
    """Small JSON-over-HTTP client with timeouts and retries for outbound calls."""

    def __init__(self, base_url: str, timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get(self, path: str, headers: Optional[Dict[str, str]] = None) -> Any:
        return retry_with_backoff(lambda: self._send("GET", path, None, headers))

    def post(self, path: str, body: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> Any:
        return retry_with_backoff(lambda: self._send("POST", path, body, headers))

    def _send(self, method: str, path: str, body, headers) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read() or b"null")
