import os
import sqlite3
import threading
from datetime import datetime

# Two emails with the same content received within this window are treated as the
# bank sending the same transaction twice.
DEFAULT_DEDUPE_WINDOW_SECONDS = 600


class BankDatabase:
    def __init__(
        self,
        db_path="config/openbankflow.db",
        dedupe_window=DEFAULT_DEDUPE_WINDOW_SECONDS,
    ):
        self.db_path = db_path
        self.dedupe_window = dedupe_window
        # Pub/Sub runs callbacks in several threads: serialize check + insert.
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._create_table()

    def _create_table(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS movements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    amount REAL NOT NULL,
                    subject TEXT,
                    operation TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # Lightweight migration for databases created before dedupe existed.
            columns = {row[1] for row in conn.execute("PRAGMA table_info(movements)")}
            if "message_id" not in columns:
                conn.execute("ALTER TABLE movements ADD COLUMN message_id TEXT")
            if "received_at" not in columns:
                conn.execute("ALTER TABLE movements ADD COLUMN received_at INTEGER")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_movements_message_id "
                "ON movements(message_id)"
            )

    def message_exists(self, message_id):
        """True if the Gmail message was already stored (lets callers skip downloading it)."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT 1 FROM movements WHERE message_id = ?", (message_id,)
            ).fetchone()
        return row is not None

    def insert_movement(
        self,
        amount,
        subject,
        operation,
        date=None,
        message_id=None,
        received_at=None,
    ):
        """Insert a movement unless it is a duplicate. Returns True if it was inserted.

        Duplicates are detected in two ways:
        - same Gmail ``message_id`` (the same email processed twice);
        - same date/amount/subject/operation received within ``dedupe_window`` seconds of
          each other (the bank sending the same transaction in two emails).
          ``received_at`` is the email timestamp in epoch milliseconds.
        """
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with self._lock, sqlite3.connect(self.db_path) as conn:
            if (
                message_id is not None
                and conn.execute(
                    "SELECT 1 FROM movements WHERE message_id = ?", (message_id,)
                ).fetchone()
            ):
                return False

            if received_at is not None:
                margin = self.dedupe_window * 1000
                near_duplicate = conn.execute(
                    """
                    SELECT 1 FROM movements
                    WHERE date = ? AND amount = ? AND subject IS ? AND operation IS ?
                      AND received_at BETWEEN ? AND ?
                    """,
                    (date, amount, subject, operation, received_at - margin, received_at + margin),
                ).fetchone()
                if near_duplicate:
                    return False

            try:
                conn.execute(
                    """
                    INSERT INTO movements
                        (date, amount, subject, operation, message_id, received_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (date, amount, subject, operation, message_id, received_at),
                )
            except sqlite3.IntegrityError:
                return False
            return True
