"""Daily backup of the SQLite database (safe while main.py and the dashboard are running).

python -m src.backup            # writes <data dir>/backups/bankpy-YYYY-MM-DD.db, keeps 14
"""

import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

KEEP = 14


def backup(db_path, keep=KEEP, today=None):
    """Copy the database to ``backups/`` next to it and delete the oldest copies."""
    folder = Path(db_path).parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"bankpy-{(today or date.today()).isoformat()}.db"
    # SQLite's backup API gives a consistent copy even while other processes write.
    with closing(sqlite3.connect(db_path)) as source, closing(sqlite3.connect(target)) as dest:
        source.backup(dest)
    for old in sorted(folder.glob("bankpy-*.db"))[:-keep]:
        old.unlink()
    return target


def main():
    db_path = os.environ.get("DB_PATH", "config/openbankflow.db")
    if not os.path.exists(db_path):
        raise SystemExit(f"No database at {db_path}")
    print(f"Backup written to {backup(db_path)}")


if __name__ == "__main__":
    main()
