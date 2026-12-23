import sqlite3

import pytest

from src.database import BankDatabase

MIN = 60 * 1000  # one minute in epoch milliseconds
T0 = 1_800_000_000_000


@pytest.fixture
def db(tmp_path):
    return BankDatabase(str(tmp_path / "sub" / "test.db"), dedupe_window=600)


def count(db):
    with sqlite3.connect(db.db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM movements").fetchone()[0]


def test_insert_movement(db):
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT date, amount, subject, operation FROM movements").fetchone()
    assert row == ("2026-01-01", -12.5, "TIENDA", "CARREC")


def test_same_message_id_is_ignored(db):
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert not db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.message_exists("m1")
    assert not db.message_exists("m2")
    assert count(db) == 1


def test_duplicate_email_from_bank_within_window_is_ignored(db):
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert not db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + 2 * MIN)
    assert count(db) == 1


def test_same_content_outside_window_is_a_new_movement(db):
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + 60 * MIN)
    assert count(db) == 2


def test_different_amount_or_subject_is_not_a_duplicate(db):
    assert db.insert_movement(-12.5, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.insert_movement(-13.0, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + MIN)
    assert db.insert_movement(-12.5, "OTRA", "CARREC", "2026-01-01", "m3", T0 + MIN)
    assert count(db) == 3


def test_migrates_existing_database(tmp_path):
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE movements (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL,"
            " amount REAL NOT NULL, subject TEXT, operation TEXT,"
            " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute("INSERT INTO movements (date, amount) VALUES ('2025-12-31', 1.0)")
    db = BankDatabase(path)
    assert db.insert_movement(-5.0, "X", "CARREC", "2026-01-01", "m1", T0)
    assert count(db) == 2
