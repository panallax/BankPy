import sqlite3

from src.database import BankDatabase


def test_insert_movement(tmp_path):
    path = str(tmp_path / "sub" / "test.db")
    db = BankDatabase(path)
    db.insert_movement(-12.5, "TIENDA EJEMPLO", "CARREC", "2026-01-01")
    with sqlite3.connect(path) as conn:
        row = conn.execute("SELECT date, amount, subject, operation FROM movements").fetchone()
    assert row == ("2026-01-01", -12.5, "TIENDA EJEMPLO", "CARREC")
