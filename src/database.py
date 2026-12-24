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
        # The sync loop and the future web API may use this object from several threads:
        # serialize check + insert.
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._create_table()

    def _create_table(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS movements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    subject TEXT,
                    operation TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # Lightweight migration for databases created before dedupe existed.
            columns = {row[1] for row in conn.execute("PRAGMA table_info(movements)")}
            if "amount" in columns and "amount_cents" not in columns:
                # Legacy schema stored euros as REAL: convert to integer cents.
                conn.execute("ALTER TABLE movements ADD COLUMN amount_cents INTEGER")
                conn.execute(
                    "UPDATE movements SET amount_cents = CAST(ROUND(amount * 100) AS INTEGER)"
                )
                conn.execute("ALTER TABLE movements DROP COLUMN amount")
            for name, sql_type in (
                ("message_id", "TEXT"),
                ("received_at", "INTEGER"),
                ("account", "TEXT"),
                ("concept", "TEXT"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE movements ADD COLUMN {name} {sql_type}")
            conn.execute("CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT)")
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
        amount_cents,
        subject,
        operation,
        date=None,
        message_id=None,
        received_at=None,
        account=None,
        concept=None,
    ):
        """Insert a movement unless it is a duplicate. Returns True if it was inserted.

        ``amount_cents`` is an integer (negative for charges), so no floating point error
        ever reaches the database.

        Duplicates are detected in two ways:
        - same Gmail ``message_id`` (the same email processed twice);
        - same date/amount_cents/subject/operation/account received within ``dedupe_window``
          seconds of each other (the bank sending the same transaction in two emails).
          ``received_at`` is the email timestamp in epoch milliseconds.

        ``concept`` is the user-editable description (see ``update_concept``); it is not part
        of the duplicate check, so editing it never affects deduplication.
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
                    WHERE date = ? AND amount_cents = ? AND subject IS ? AND operation IS ?
                      AND account IS ? AND received_at BETWEEN ? AND ?
                    """,
                    (
                        date,
                        amount_cents,
                        subject,
                        operation,
                        account,
                        received_at - margin,
                        received_at + margin,
                    ),
                ).fetchone()
                if near_duplicate:
                    return False

            try:
                conn.execute(
                    """
                    INSERT INTO movements
                        (date, amount_cents, subject, operation, message_id, received_at,
                         account, concept)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        date,
                        amount_cents,
                        subject,
                        operation,
                        message_id,
                        received_at,
                        account,
                        concept,
                    ),
                )
            except sqlite3.IntegrityError:
                return False
            return True

    def update_concept(self, movement_id, concept):
        """Set the user-editable concept of a movement. Returns True if the movement exists.

        An empty string is stored as NULL (no concept).
        """
        with self._lock, sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "UPDATE movements SET concept = ? WHERE id = ?",
                (concept.strip() or None if concept is not None else None, movement_id),
            )
            return cursor.rowcount > 0

    def get_state(self, key):
        """Read a persisted sync value (e.g. the last processed IMAP UID)."""
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key, value):
        with self._lock, sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO sync_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


def init_db(db_path=None):
    """Create the database file and schema if they do not exist. Returns the path used."""
    db_path = db_path or os.environ.get("DB_PATH", "config/openbankflow.db")
    BankDatabase(db_path)
    return db_path


if __name__ == "__main__":
    print(f"Database ready at {init_db()}")
