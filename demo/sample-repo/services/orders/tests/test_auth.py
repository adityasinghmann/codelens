import pytest

from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import InvalidToken, issue_token, validate_token


def test_validate_token_round_trip():
    token = issue_token("alice", "s3cret")
    assert validate_token(token, "s3cret")["sub"] == "alice"


def test_validate_token_rejects_a_wrong_secret():
    with pytest.raises(InvalidToken):
        validate_token(issue_token("alice", "a"), "b")


def test_password_hashing():
    stored = hash_password("hunter2")
    assert verify_password("hunter2", stored)
    assert not verify_password("hunter3", stored)
