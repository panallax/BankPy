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
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute(
            "SELECT date, amount_cents, subject, operation FROM movements"
        ).fetchone()
    assert row == ("2026-01-01", -1250, "TIENDA", "CARREC")


def test_same_message_id_is_ignored(db):
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert not db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.message_exists("m1")
    assert not db.message_exists("m2")
    assert count(db) == 1


def test_duplicate_email_from_bank_within_window_is_ignored(db):
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert not db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + 2 * MIN)
    assert count(db) == 1


def test_same_content_outside_window_is_a_new_movement(db):
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + 60 * MIN)
    assert count(db) == 2


def test_different_amount_or_subject_is_not_a_duplicate(db):
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0)
    assert db.insert_movement(-1300, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + MIN)
    assert db.insert_movement(-1250, "OTRA", "CARREC", "2026-01-01", "m3", T0 + MIN)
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
        conn.execute("INSERT INTO movements (date, amount) VALUES ('2025-12-30', 8.6)")
    db = BankDatabase(path)
    assert db.insert_movement(-500, "X", "CARREC", "2026-01-01", "m1", T0)
    assert count(db) == 3
    with sqlite3.connect(path) as conn:
        cents = [r[0] for r in conn.execute("SELECT amount_cents FROM movements ORDER BY id")]
        columns = [r[1] for r in conn.execute("PRAGMA table_info(movements)")]
    assert cents == [100, 860, -500]  # 8.6 euros must become exactly 860 cents
    assert "amount" not in columns


def test_stores_account_and_concept(db):
    db.insert_movement(785, "BIZUM REBUT", "ABONAMENT", "2026-11-22", "m1", T0, "015", "BIZUM")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT account, concept FROM movements").fetchone()
    assert row == ("015", "BIZUM")


def test_same_movement_in_different_accounts_is_not_a_duplicate(db):
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0, "015")
    assert db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + MIN, "999")
    assert count(db) == 2


def test_update_concept_is_editable_and_does_not_affect_dedupe(db):
    db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m1", T0, "015")
    assert db.update_concept(1, "  Comida  ")
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT concept FROM movements").fetchone()[0] == "Comida"
    # The bank's duplicate email is still detected after the concept was edited.
    assert not db.insert_movement(-1250, "TIENDA", "CARREC", "2026-01-01", "m2", T0 + MIN, "015")
    assert db.update_concept(1, "")
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT concept FROM movements").fetchone()[0] is None


def test_update_concept_unknown_movement(db):
    assert not db.update_concept(999, "x")


def test_init_db_creates_file_and_schema(tmp_path):
    from src.database import init_db

    path = str(tmp_path / "new" / "fresh.db")
    assert init_db(path) == path
    with sqlite3.connect(path) as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(movements)")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"amount_cents", "subject", "operation", "account", "concept", "message_id"} <= columns
    assert "sync_state" in tables


def test_two_identical_payments_minutes_apart_are_both_kept(tmp_path):
    """Two 1 EUR Bizum payments made a few minutes apart look identical in the bank's emails."""
    db = BankDatabase(str(tmp_path / "t.db"))  # default window
    first = T0
    assert db.insert_movement(-100, "BIZUM ENVIAT", "CARREC", "2026-12-24", "m1", first, "015")
    assert db.insert_movement(
        -100, "BIZUM ENVIAT", "CARREC", "2026-12-24", "m2", first + 4 * MIN, "015"
    )
    # ...while the bank's own duplicate, which arrives within seconds, is still discarded.
    assert not db.insert_movement(
        -100, "BIZUM ENVIAT", "CARREC", "2026-12-24", "m3", first + 4 * MIN + 5000, "015"
    )
    assert count(db) == 2
