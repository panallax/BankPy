import os
import sqlite3
import threading
from datetime import datetime

from src import balances, categories

# Two emails with the same content received within this window are treated as the
# bank sending the same transaction twice. The emails carry no time or reference, so
# two identical payments made on purpose inside the window are indistinguishable from a
# duplicate: keep it short (configurable with DEDUPE_WINDOW_SECONDS).
DEFAULT_DEDUPE_WINDOW_SECONDS = 30

# Bank assumed for movements stored before accounts existed (and when no bank is given).
DEFAULT_BANK = "CaixaBank"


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
            # WAL lets the web server read while the mail sync writes. It cannot be changed
            # inside a transaction, so it must come before any write.
            conn.execute("PRAGMA journal_mode=WAL")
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
            self._create_account_tables(conn)
            if "account_id" not in columns:
                conn.execute("ALTER TABLE movements ADD COLUMN account_id INTEGER")
            if "is_transfer" not in columns:
                # 1 = transfer between the user's own accounts: not income nor expense.
                conn.execute(
                    "ALTER TABLE movements ADD COLUMN is_transfer INTEGER NOT NULL DEFAULT 0"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_movements_account ON movements(account_id)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_movements_date ON movements(date)")
            self._link_legacy_movements(conn)
            categories.ensure_schema(conn)
            categories.backfill(conn)

    @staticmethod
    def _create_account_tables(conn):
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                savings_goal_pct INTEGER NOT NULL DEFAULT 20,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                bank TEXT NOT NULL,
                suffix TEXT NOT NULL,
                name TEXT,
                UNIQUE (bank, suffix)
            )
        """)
        # Reference balances: the balance of an account at a point in time. The current
        # balance is the latest reference plus the movements received after it.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS balance_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER NOT NULL,
                balance_cents INTEGER NOT NULL,
                at_ms INTEGER NOT NULL,
                source TEXT NOT NULL,
                expected_cents INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_snapshots_account "
            "ON balance_snapshots(account_id, at_ms)"
        )
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )
        """)

    @staticmethod
    def _link_legacy_movements(conn):
        """Create accounts for movements stored before the accounts table existed."""
        conn.execute(
            "INSERT OR IGNORE INTO accounts (bank, suffix) "
            "SELECT DISTINCT ?, account FROM movements "
            "WHERE account IS NOT NULL AND account_id IS NULL",
            (DEFAULT_BANK,),
        )
        conn.execute(
            "UPDATE movements SET account_id = "
            "(SELECT id FROM accounts WHERE bank = ? AND suffix = movements.account) "
            "WHERE account_id IS NULL AND account IS NOT NULL",
            (DEFAULT_BANK,),
        )

    @staticmethod
    def _account_id(conn, bank, suffix):
        """Id of the account, created if needed. New accounts belong to the first user."""
        row = conn.execute(
            "SELECT id FROM accounts WHERE bank = ? AND suffix = ?", (bank, suffix)
        ).fetchone()
        if row:
            return row[0]
        owner = conn.execute("SELECT MIN(id) FROM users").fetchone()[0]
        cursor = conn.execute(
            "INSERT INTO accounts (user_id, bank, suffix) VALUES (?, ?, ?)", (owner, bank, suffix)
        )
        return cursor.lastrowid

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
        bank=DEFAULT_BANK,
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
                account_id = self._account_id(conn, bank, account) if account else None
                cursor = conn.execute(
                    """
                    INSERT INTO movements
                        (date, amount_cents, subject, operation, message_id, received_at,
                         account, concept, account_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        account_id,
                    ),
                )
            except sqlite3.IntegrityError:
                return False
            categories.classify(conn, cursor.lastrowid)
            return True

    def record_bank_balance(self, bank, suffix, balance_cents, at_ms):
        """Store the bank's own balance of an account as a reference. Returns True if stored.

        ``at_ms`` is when the email was received: movements received after it are added on
        top. Reading the same email again (same account and instant) stores nothing.
        """
        with self._lock, sqlite3.connect(self.db_path) as conn:
            account_id = self._account_id(conn, bank, suffix)
            if conn.execute(
                "SELECT 1 FROM balance_snapshots WHERE account_id = ? AND at_ms = ? AND source = ?",
                (account_id, at_ms, balances.SOURCE_BANK_EMAIL),
            ).fetchone():
                return False
            balances.record_balance(
                conn, account_id, balance_cents, at_ms, balances.SOURCE_BANK_EMAIL
            )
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
