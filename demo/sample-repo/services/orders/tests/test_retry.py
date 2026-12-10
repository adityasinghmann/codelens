import pytest

from app.net.retry import retry_with_backoff


def test_retries_until_success():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("down")
        return "ok"

    assert retry_with_backoff(flaky, sleep=lambda s: None) == "ok"
    assert len(calls) == 3


def test_gives_up_after_the_last_attempt():
    with pytest.raises(TimeoutError):
        retry_with_backoff(lambda: (_ for _ in ()).throw(TimeoutError()), attempts=2, sleep=lambda s: None)
