"""Retrying transient failures."""

import random
import time
from typing import Callable, Tuple, Type, TypeVar

T = TypeVar("T")


def backoff_delay(attempt: int, base: float = 0.2, cap: float = 10.0) -> float:
    """Exponential backoff with full jitter: a random delay up to base * 2**attempt."""
    return random.uniform(0, min(cap, base * (2 ** attempt)))


def retry_with_backoff(
    fn: Callable[[], T],
    attempts: int = 5,
    retry_on: Tuple[Type[BaseException], ...] = (ConnectionError, TimeoutError),
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """
    Call fn, retrying failed attempts that raise a transient error.

    Waits longer after each failure so a struggling dependency gets room to
    recover, and re-raises the last error once the attempts are used up.
    """
    for attempt in range(attempts):
        try:
            return fn()
        except retry_on:
            if attempt == attempts - 1:
                raise
            sleep(backoff_delay(attempt))
    raise RuntimeError("unreachable")
