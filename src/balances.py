"""Account balances.

A bank only tells us movements, never the running balance, so the balance of an account is
derived from a *reference*: a balance known at a point in time (typed by the user, or taken
from the bank's monthly balance email). The balance at any later moment is the latest
reference plus the movements received after it. The bank's figure always wins: recording a
new reference replaces whatever the movements had accumulated.
"""

SOURCE_MANUAL = "manual"
SOURCE_BANK_EMAIL = "bank_email"


def balance_at(conn, account_id, at_ms):
    """Balance of the account at ``at_ms`` (epoch ms), or None without a reference before it."""
    reference = conn.execute(
        "SELECT balance_cents, at_ms FROM balance_snapshots "
        "WHERE account_id = ? AND at_ms <= ? ORDER BY at_ms DESC, id DESC LIMIT 1",
        (account_id, at_ms),
    ).fetchone()
    if reference is None:
        return None
    moved = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM movements "
        "WHERE account_id = ? AND received_at > ? AND received_at <= ?",
        (account_id, reference[1], at_ms),
    ).fetchone()[0]
    return reference[0] + moved


def record_balance(conn, account_id, balance_cents, at_ms, source):
    """Store a reference balance and return how far the calculated balance was from it.

    Returns ``None`` if there was nothing to compare with (first reference), otherwise
    ``balance_cents - expected``: 0 means the movements added up exactly, anything else is
    the drift the bank's figure just corrected. The calculated value is kept in
    ``expected_cents`` so past corrections can be audited.
    """
    expected = balance_at(conn, account_id, at_ms)
    conn.execute(
        "INSERT INTO balance_snapshots (account_id, balance_cents, at_ms, source, expected_cents) "
        "VALUES (?, ?, ?, ?, ?)",
        (account_id, balance_cents, at_ms, source, expected),
    )
    return None if expected is None else balance_cents - expected
