"""Users, password hashing and login sessions (standard library only).

Create a user from the terminal, so the password never goes through the web:
    uv run --env-file .env python -m src.auth create-user <username>
"""

import getpass
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing

from src.database import BankDatabase

MIN_PASSWORD_LENGTH = 10
SESSION_TTL_SECONDS = 30 * 24 * 3600
USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,32}$")

# scrypt cost parameters (about 16 MiB of memory: fine for a Raspberry Pi).
_N, _R, _P = 2**14, 8, 1


class AuthError(Exception):
    pass


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        candidate = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, bytes.fromhex(digest))


# Verified against when the username does not exist, so a login attempt takes the same time
# either way and cannot be used to discover which usernames exist.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def _connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def create_user(db_path, username, password):
    """Create a user. The first user also takes over the accounts created before any user."""
    username = username.strip().lower()
    if not USERNAME_PATTERN.match(username):
        raise AuthError("Username must be 3-32 characters: letters, digits, '.', '_' or '-'")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must have at least {MIN_PASSWORD_LENGTH} characters")
    BankDatabase(db_path)  # make sure the schema exists
    with closing(_connect(db_path)) as conn, conn:
        first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        try:
            cursor = conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, hash_password(password)),
            )
        except sqlite3.IntegrityError as error:
            raise AuthError("That username already exists") from error
        if first:
            conn.execute(
                "UPDATE accounts SET user_id = ? WHERE user_id IS NULL", (cursor.lastrowid,)
            )
        return cursor.lastrowid


def authenticate(db_path, username, password):
    """Return the user id if the credentials are valid, otherwise None."""
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT id, password_hash FROM users WHERE username = ?", (username.strip().lower(),)
        ).fetchone()
    valid = verify_password(password, row["password_hash"] if row else _DUMMY_HASH)
    return row["id"] if row and valid else None


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db_path, user_id, now=None):
    """Create a login session and return its token. Only a hash of it is stored."""
    now = int(now if now is not None else time.time())
    token = secrets.token_urlsafe(32)
    with closing(_connect(db_path)) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), user_id, now + SESSION_TTL_SECONDS),
        )
    return token


def get_session_user(db_path, token, now=None):
    """The user (id, username) of a valid session token, or None."""
    if not token:
        return None
    now = int(now if now is not None else time.time())
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT users.id, users.username FROM sessions "
            "JOIN users ON users.id = sessions.user_id "
            "WHERE sessions.token_hash = ? AND sessions.expires_at >= ?",
            (_token_hash(token), now),
        ).fetchone()
    return dict(row) if row else None


def delete_session(db_path, token):
    with closing(_connect(db_path)) as conn, conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token or ""),))


def main(argv):
    if len(argv) != 3 or argv[1] != "create-user":
        raise SystemExit("Usage: python -m src.auth create-user <username>")
    db_path = os.environ.get("DB_PATH", "config/openbankflow.db")
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("The passwords do not match")
    try:
        create_user(db_path, argv[2], password)
    except AuthError as error:
        raise SystemExit(str(error)) from error
    print(f"User '{argv[2].strip().lower()}' created")


if __name__ == "__main__":
    main(sys.argv)
