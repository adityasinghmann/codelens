from functools import wraps

from ..auth.tokens import InvalidToken, validate_token
from ..config import load_settings


def require_bearer_token(handler):
    """Reject requests without a valid Authorization: Bearer token (401)."""
    @wraps(handler)
    def wrapper(request, *args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return {"error": "missing token"}, 401
        try:
            request.user = validate_token(header[len("Bearer "):], load_settings().jwt_secret)
        except InvalidToken as e:
            return {"error": str(e)}, 401
        return handler(request, *args, **kwargs)
    return wrapper


def log_requests(handler):
    """Log method, path and duration of every request."""
    import time

    @wraps(handler)
    def wrapper(request, *args, **kwargs):
        start = time.perf_counter()
        try:
            return handler(request, *args, **kwargs)
        finally:
            print(f"{request.method} {request.path} {(time.perf_counter() - start) * 1000:.1f}ms")
    return wrapper
