from datetime import date, datetime

import pytest

from src import auth, queries
from src.balances import SOURCE_MANUAL, record_balance
from tests.conftest import TZ, add_movement, ms

NOW = ms(2027, 1, 15)


@pytest.fixture
def user_id(db_path):
    return auth.create_user(db_path, "alex", "a-long-enough-password")


def account(conn):
    return conn.execute("SELECT id FROM accounts WHERE bank = 'CaixaBank'").fetchone()[0]


def test_savings_history_and_goal(db_path, conn, user_id):
    add_movement(db_path, 200_000, "2026-12-01", ms(2026, 12, 1))  # salary
    add_movement(db_path, -100_000, "2026-12-10", ms(2026, 12, 10))
    add_movement(db_path, -50_000, "2026-12-20", ms(2026, 12, 20))
    add_movement(db_path, -1_000, "2027-01-03", ms(2027, 1, 3))
    history = queries.savings_history(conn, user_id, NOW, TZ, months=3)
    assert [h["month"] for h in history] == ["2026-11", "2026-12", "2027-01"]
    nov, dec, jan = history
    assert (nov["income_cents"], nov["savings_pct"], nov["goal_met"]) == (0, None, False)
    assert dec["income_cents"] == 200_000
    assert dec["expenses_cents"] == 150_000
    assert dec["savings_cents"] == 50_000
    assert dec["savings_pct"] == 25.0
    assert dec["goal_pct"] == 20 and dec["goal_met"]
    assert jan["savings_cents"] == -1_000 and jan["savings_pct"] is None


def test_goal_can_be_changed_and_validated(db_path, conn, user_id):
    add_movement(db_path, 200_000, "2026-12-01", ms(2026, 12, 1))
    add_movement(db_path, -150_000, "2026-12-10", ms(2026, 12, 10))
    queries.set_goal(conn, user_id, 30)
    dec = queries.savings_history(conn, user_id, NOW, TZ, months=2)[0]
    assert (dec["savings_pct"], dec["goal_pct"], dec["goal_met"]) == (25.0, 30, False)
    for bad in (-1, 101, "20", 20.5):
        with pytest.raises(ValueError):
            queries.set_goal(conn, user_id, bad)


def test_transfers_are_not_income_or_expenses(db_path, conn, user_id):
    add_movement(db_path, 200_000, "2026-12-01", ms(2026, 12, 1))
    add_movement(db_path, -50_000, "2026-12-05", ms(2026, 12, 5), subject="TO SAVINGS")
    transfer_id = conn.execute("SELECT id FROM movements WHERE subject = 'TO SAVINGS'").fetchone()[
        0
    ]
    queries.update_movement(conn, user_id, transfer_id, is_transfer=True)
    conn.commit()
    dec = queries.savings_history(conn, user_id, NOW, TZ, months=2)[0]
    assert (dec["income_cents"], dec["expenses_cents"], dec["savings_pct"]) == (200_000, 0, 100.0)


def test_balance_history_is_daily_and_starts_at_the_first_reference(db_path, conn, user_id):
    add_movement(db_path, -500, "2026-11-20", ms(2026, 11, 20))
    acc = account(conn)
    record_balance(conn, acc, 100_000, ms(2026, 12, 1), SOURCE_MANUAL)
    conn.commit()
    add_movement(db_path, -2_000, "2026-12-15", ms(2026, 12, 15))
    add_movement(db_path, -300, "2027-01-10", ms(2027, 1, 10))
    result = queries.balance_history(conn, user_id, NOW, TZ, date(2026, 11, 28), date(2027, 1, 12))
    points = {p["date"]: p["balance_cents"] for p in result["points"]}
    assert "2026-11-30" not in points  # before the first reference
    assert result["step_days"] == 1
    assert points["2026-12-01"] == 100_000
    assert points["2026-12-14"] == 100_000
    assert points["2026-12-15"] == 98_000
    assert points["2027-01-09"] == 98_000
    assert points["2027-01-10"] == 97_700
    assert result["end"] == "2027-01-12"  # not in the future: the test clock is on that day


def test_balance_history_defaults_to_this_month_until_today(db_path, conn, user_id):
    add_movement(db_path, -1, "2026-12-01", ms(2026, 12, 1))  # creates the account
    record_balance(conn, account(conn), 5_000, ms(2026, 12, 1), SOURCE_MANUAL)
    conn.commit()
    add_movement(db_path, -300, "2027-01-10", ms(2027, 1, 10))
    result = queries.balance_history(conn, user_id, NOW, TZ)
    assert result["start"] == "2027-01-01"
    assert result["end"] == datetime.fromtimestamp(NOW / 1000, TZ).date().isoformat()
    assert result["points"][0] == {"date": "2027-01-01", "balance_cents": 5_000}
    assert result["points"][-1]["balance_cents"] == 4_700


def test_balance_history_long_ranges_are_weekly_and_keep_the_last_day(db_path, conn, user_id):
    add_movement(db_path, -1, "2025-12-31", ms(2025, 12, 31))  # creates the account
    record_balance(conn, account(conn), 1_000, ms(2026, 1, 1), SOURCE_MANUAL)
    conn.commit()
    result = queries.balance_history(conn, user_id, NOW, TZ, date(2026, 1, 1), date(2027, 1, 12))
    dates = [p["date"] for p in result["points"]]
    assert result["step_days"] == 7
    assert dates[:2] == ["2026-01-01", "2026-01-08"]
    assert dates[-1] == "2027-01-12"


def test_balance_history_rejects_bad_ranges(conn, user_id):
    with pytest.raises(ValueError):
        queries.balance_history(conn, user_id, NOW, TZ, date(2027, 1, 5), date(2027, 1, 1))
    with pytest.raises(ValueError):
        queries.balance_history(conn, user_id, NOW, TZ, date(2015, 1, 1), date(2027, 1, 1))


def test_summary_combines_accounts(db_path, conn, user_id):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5), account="015")
    add_movement(db_path, 100, "2027-01-06", ms(2027, 1, 6), account="999")
    ids = [r[0] for r in conn.execute("SELECT id FROM accounts WHERE suffix = '015'")]
    record_balance(conn, ids[0], 10_000, ms(2027, 1, 1), SOURCE_MANUAL)
    conn.commit()
    result = queries.summary(conn, user_id, NOW, TZ)
    assert result["total_balance_cents"] == 9_500  # the account without reference is not counted
    assert result["accounts_without_reference"] == 1
    assert {a["suffix"]: a["balance_cents"] for a in result["accounts"]} == {
        "015": 9_500,
        "999": None,
    }


def test_movements_are_filtered_by_bank_and_paginated(db_path, conn, user_id):
    add_movement(db_path, -100, "2027-01-01", ms(2027, 1, 1), bank="CaixaBank", subject="A")
    add_movement(
        db_path, -200, "2027-01-02", ms(2027, 1, 2), bank="OtherBank", account="777", subject="B"
    )
    add_movement(db_path, -300, "2027-01-03", ms(2027, 1, 3), bank="CaixaBank", subject="C")
    assert queries.list_banks(conn, user_id) == ["CaixaBank", "OtherBank"]
    everything, more = queries.list_movements(conn, user_id)
    assert [m["subject"] for m in everything] == ["C", "B", "A"] and not more
    only, _ = queries.list_movements(conn, user_id, bank="OtherBank")
    assert [m["subject"] for m in only] == ["B"]
    page, more = queries.list_movements(conn, user_id, limit=2)
    assert len(page) == 2 and more
    rest, more = queries.list_movements(conn, user_id, limit=2, offset=2)
    assert [m["subject"] for m in rest] == ["A"] and not more


def test_other_users_cannot_see_or_edit_my_data(db_path, conn, user_id):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))
    other = auth.create_user(db_path, "other", "a-long-enough-password")
    movement_id = conn.execute("SELECT id FROM movements").fetchone()[0]
    acc = account(conn)
    assert queries.list_movements(conn, other)[0] == []
    assert queries.list_accounts(conn, other, NOW) == []
    with pytest.raises(queries.NotFoundError):
        queries.update_movement(conn, other, movement_id, concept="hacked")
    with pytest.raises(queries.NotFoundError):
        queries.set_manual_balance(conn, other, acc, 1, NOW)
    assert conn.execute("SELECT concept FROM movements").fetchone()[0] is None


def test_update_movement_concept(db_path, conn, user_id):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))
    movement_id = conn.execute("SELECT id FROM movements").fetchone()[0]
    queries.update_movement(conn, user_id, movement_id, concept="  Lunch  ")
    assert conn.execute("SELECT concept FROM movements").fetchone()[0] == "Lunch"
    queries.update_movement(conn, user_id, movement_id, concept="")
    assert conn.execute("SELECT concept FROM movements").fetchone()[0] is None


def test_data_version_changes_with_what_the_dashboard_shows(db_path, conn, user_id):
    def version():
        return queries.data_version(conn, user_id, NOW, TZ)

    seen = {version()}
    assert version() == version()  # stable while nothing changes

    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))  # a new email
    seen.add(version())
    movement_id = conn.execute("SELECT id FROM movements").fetchone()[0]
    queries.update_movement(conn, user_id, movement_id, concept="Lunch")  # an edited concept
    seen.add(version())
    queries.update_movement(conn, user_id, movement_id, is_transfer=True)  # marked as transfer
    seen.add(version())
    queries.set_manual_balance(conn, user_id, account(conn), 10_000, NOW)  # a new reference
    seen.add(version())
    queries.set_goal(conn, user_id, 35)  # a new savings goal
    seen.add(version())
    conn.commit()
    assert len(seen) == 6
    # the month changes even if no data does
    assert queries.data_version(conn, user_id, ms(2027, 2, 1), TZ) not in seen


def test_data_version_ignores_other_users(db_path, conn, user_id):
    other = auth.create_user(db_path, "other", "a-long-enough-password")
    before = queries.data_version(conn, other, NOW, TZ)
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5))  # belongs to the first user
    assert queries.data_version(conn, other, NOW, TZ) == before
