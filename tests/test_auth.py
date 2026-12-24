import sqlite3

import pytest

from src import auth
from tests.conftest import add_movement, ms


def test_password_hash_roundtrip():
    stored = auth.hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert auth.verify_password("correct horse battery", stored)
    assert not auth.verify_password("wrong password!!", stored)
    assert not auth.verify_password("x", "not-a-hash")


def test_same_password_gets_different_hashes():
    assert auth.hash_password("correct horse battery") != auth.hash_password(
        "correct horse battery"
    )


@pytest.mark.parametrize("username", ["ab", "has space", "UPPER!", "x" * 40, ""])
def test_rejects_bad_usernames(db_path, username):
    with pytest.raises(auth.AuthError):
        auth.create_user(db_path, username, "a-long-enough-password")


def test_rejects_short_password_and_duplicate_user(db_path):
    with pytest.raises(auth.AuthError):
        auth.create_user(db_path, "alex", "short")
    auth.create_user(db_path, "alex", "a-long-enough-password")
    with pytest.raises(auth.AuthError):
        auth.create_user(db_path, "ALEX", "another-long-password")


def test_authenticate(db_path):
    user_id = auth.create_user(db_path, "alex", "a-long-enough-password")
    assert auth.authenticate(db_path, "alex", "a-long-enough-password") == user_id
    assert auth.authenticate(db_path, " Alex ", "a-long-enough-password") == user_id
    assert auth.authenticate(db_path, "alex", "wrong-password-here") is None
    assert auth.authenticate(db_path, "nobody", "a-long-enough-password") is None


def test_session_lifecycle(db_path):
    user_id = auth.create_user(db_path, "alex", "a-long-enough-password")
    token = auth.create_session(db_path, user_id, now=1000)
    assert auth.get_session_user(db_path, token, now=1001) == {"id": user_id, "username": "alex"}
    assert auth.get_session_user(db_path, "wrong-token", now=1001) is None
    assert auth.get_session_user(db_path, None) is None
    assert auth.get_session_user(db_path, token, now=1000 + auth.SESSION_TTL_SECONDS + 1) is None
    auth.delete_session(db_path, token)
    assert auth.get_session_user(db_path, token, now=1001) is None


def test_token_is_not_stored_in_clear(db_path):
    user_id = auth.create_user(db_path, "alex", "a-long-enough-password")
    token = auth.create_session(db_path, user_id)
    with sqlite3.connect(db_path) as conn:
        stored = [row[0] for row in conn.execute("SELECT token_hash FROM sessions")]
    assert token not in stored


def test_first_user_takes_over_existing_accounts_but_not_the_second(db_path):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))  # account created before any user
    first = auth.create_user(db_path, "alex", "a-long-enough-password")
    auth.create_user(db_path, "other", "a-long-enough-password")
    with sqlite3.connect(db_path) as conn:
        owners = [row[0] for row in conn.execute("SELECT user_id FROM accounts")]
    assert owners == [first]
