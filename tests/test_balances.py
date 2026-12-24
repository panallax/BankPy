from src.balances import SOURCE_BANK_EMAIL, SOURCE_MANUAL, balance_at, record_balance
from tests.conftest import add_movement, ms


def record(conn, *args):
    """record_balance + commit, as every web request does when it finishes."""
    result = record_balance(conn, *args)
    conn.commit()
    return result


def account_id(conn):
    return conn.execute("SELECT id FROM accounts").fetchone()[0]


def test_no_balance_without_a_reference(db_path, conn):
    add_movement(db_path, -1000, "2027-01-10", ms(2027, 1, 10))
    assert balance_at(conn, account_id(conn), ms(2027, 1, 20)) is None


def test_balance_is_reference_plus_movements_after_it(db_path, conn):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))  # before the reference
    acc = account_id(conn)
    record(conn, acc, 100_000, ms(2027, 1, 10), SOURCE_MANUAL)
    add_movement(db_path, -1250, "2027-01-12", ms(2027, 1, 12))
    add_movement(db_path, 785, "2027-01-14", ms(2027, 1, 14))
    assert balance_at(conn, acc, ms(2027, 1, 10)) == 100_000
    assert balance_at(conn, acc, ms(2027, 1, 13)) == 100_000 - 1250
    assert balance_at(conn, acc, ms(2027, 1, 20)) == 100_000 - 1250 + 785


def test_first_reference_has_nothing_to_compare_with(db_path, conn):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))
    assert record(conn, account_id(conn), 100_000, ms(2027, 1, 10), SOURCE_MANUAL) is None


def test_bank_balance_that_matches_reports_no_drift(db_path, conn):
    add_movement(db_path, -500, "2026-12-30", ms(2026, 12, 30))
    acc = account_id(conn)
    record(conn, acc, 100_000, ms(2026, 12, 25), SOURCE_MANUAL)
    # 1000.00 - 5.00 = 995.00: the bank agrees.
    assert record(conn, acc, 99_500, ms(2027, 1, 1), SOURCE_BANK_EMAIL) == 0


def test_bank_balance_overrides_a_wrong_calculation(db_path, conn):
    add_movement(db_path, -500, "2026-12-30", ms(2026, 12, 30))
    acc = account_id(conn)
    record(conn, acc, 100_000, ms(2026, 12, 25), SOURCE_MANUAL)
    # A movement was missed (e.g. an email never arrived): the bank says 900.00, not 995.00.
    assert record(conn, acc, 90_000, ms(2027, 1, 1), SOURCE_BANK_EMAIL) == -9_500
    assert balance_at(conn, acc, ms(2027, 1, 1)) == 90_000
    add_movement(db_path, -1000, "2027-01-02", ms(2027, 1, 2))
    assert balance_at(conn, acc, ms(2027, 1, 3)) == 89_000
    # The calculated value is kept for auditing.
    row = conn.execute(
        "SELECT expected_cents, source FROM balance_snapshots ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert (row["expected_cents"], row["source"]) == (99_500, SOURCE_BANK_EMAIL)


def test_history_is_not_rewritten_by_a_later_reference(db_path, conn):
    add_movement(db_path, -500, "2026-12-30", ms(2026, 12, 30))
    acc = account_id(conn)
    record(conn, acc, 100_000, ms(2026, 12, 25), SOURCE_MANUAL)
    record(conn, acc, 90_000, ms(2027, 1, 1), SOURCE_BANK_EMAIL)
    assert balance_at(conn, acc, ms(2026, 12, 31)) == 99_500
