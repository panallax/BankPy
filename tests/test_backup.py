import sqlite3
from datetime import date

from src.backup import backup
from src.database import BankDatabase


def test_backup_is_a_consistent_copy_and_old_ones_are_pruned(tmp_path):
    db_path = str(tmp_path / "bank.db")
    BankDatabase(db_path).insert_movement(-860, "SHOP", "CARREC", "2027-01-01", "<a>", 1, "015")

    for day in range(1, 6):
        target = backup(db_path, keep=3, today=date(2027, 1, day))

    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert names == ["bankpy-2027-01-03.db", "bankpy-2027-01-04.db", "bankpy-2027-01-05.db"]
    with sqlite3.connect(target) as copy:
        assert copy.execute("SELECT amount_cents, subject FROM movements").fetchall() == [
            (-860, "SHOP")
        ]
