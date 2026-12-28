"""Read/write queries behind the dashboard. Every function is scoped to one user."""

from datetime import datetime, time, timedelta

from src import categories
from src.balances import SOURCE_MANUAL, balance_at, record_balance

UNSET = object()
MAX_PAGE_SIZE = 200
MAX_RANGE_DAYS = 1830  # about five years
DAILY_UP_TO_DAYS = 92


class NotFoundError(Exception):
    pass


def _month_start(year, month, tz):
    return datetime(year, month, 1, tzinfo=tz)


def _shift_month(year, month, delta):
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def recent_months(now_ms, tz, count):
    """The last ``count`` months up to the current one, oldest first, as (year, month)."""
    now = datetime.fromtimestamp(now_ms / 1000, tz)
    return [_shift_month(now.year, now.month, -offset) for offset in range(count - 1, -1, -1)]


def _month_end_ms(year, month, now_ms, tz):
    """End of the month, or ``now_ms`` for the month in progress."""
    next_year, next_month = _shift_month(year, month, 1)
    end = int(_month_start(next_year, next_month, tz).timestamp() * 1000) - 1
    return min(end, now_ms)


def _user_accounts(conn, user_id):
    return conn.execute(
        "SELECT id, bank, suffix, name FROM accounts WHERE user_id = ? ORDER BY bank, suffix",
        (user_id,),
    ).fetchall()


def get_goal(conn, user_id):
    row = conn.execute("SELECT savings_goal_pct FROM users WHERE id = ?", (user_id,)).fetchone()
    return row[0]


def set_goal(conn, user_id, goal_pct):
    if not isinstance(goal_pct, int) or not 0 <= goal_pct <= 100:
        raise ValueError("The savings goal must be a whole number between 0 and 100")
    conn.execute("UPDATE users SET savings_goal_pct = ? WHERE id = ?", (goal_pct, user_id))


def list_accounts(conn, user_id, now_ms):
    accounts = []
    for account in _user_accounts(conn, user_id):
        reference = conn.execute(
            "SELECT at_ms, source FROM balance_snapshots WHERE account_id = ? "
            "ORDER BY at_ms DESC, id DESC LIMIT 1",
            (account["id"],),
        ).fetchone()
        accounts.append(
            {
                "id": account["id"],
                "bank": account["bank"],
                "suffix": account["suffix"],
                "name": account["name"],
                "balance_cents": balance_at(conn, account["id"], now_ms),
                "reference_at": reference["at_ms"] if reference else None,
                "reference_source": reference["source"] if reference else None,
            }
        )
    return accounts


def _total(conn, user_id, at_ms):
    """Sum of the accounts that already have a reference at ``at_ms``; None if none do."""
    values = [balance_at(conn, account["id"], at_ms) for account in _user_accounts(conn, user_id)]
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def _day_end_ms(day, now_ms, tz):
    """Last millisecond of the day, or ``now_ms`` for a day that is not over yet."""
    next_day = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return min(int(next_day.timestamp() * 1000) - 1, now_ms)


def default_range(now_ms, tz):
    """From the 1st of the current month to today."""
    today = datetime.fromtimestamp(now_ms / 1000, tz).date()
    return today.replace(day=1), today


def resolve_range(now_ms, tz, start=None, end=None):
    """Fill in and check a date range (default: this month until today; never in the future)."""
    default_start, today = default_range(now_ms, tz)
    start = start or default_start
    end = min(end or today, today)
    if start > end:
        raise ValueError("The start date must not be after the end date")
    if (end - start).days > MAX_RANGE_DAYS:
        raise ValueError(f"The range cannot be longer than {MAX_RANGE_DAYS} days")
    return start, end


def balance_history(conn, user_id, now_ms, tz, start=None, end=None):
    """Total balance at the end of each day from ``start`` to ``end`` (default: this month).

    Ranges longer than ``DAILY_UP_TO_DAYS`` get one point a week (always including the last
    day) to keep the chart readable and the query cheap. Days before the first reference
    balance are left out. Accounts without a reference at that moment are not counted, so a
    newly added account makes the line jump. ``end`` in the future is cut at today.
    Raises ValueError for an inverted or too long range.
    """
    start, end = resolve_range(now_ms, tz, start, end)
    span = (end - start).days
    step = 1 if span <= DAILY_UP_TO_DAYS else 7
    days = [start + timedelta(days=offset) for offset in range(0, span + 1, step)]
    if days[-1] != end:
        days.append(end)
    points = []
    for day in days:
        value = _total(conn, user_id, _day_end_ms(day, now_ms, tz))
        if value is not None or points:
            points.append({"date": day.isoformat(), "balance_cents": value})
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "step_days": step,
        "points": points,
    }


def savings_history(conn, user_id, now_ms, tz, months=12):
    """Income, expenses and savings per month, compared with the user's goal.

    Transfers between the user's own accounts are not income nor expenses.
    Savings % is relative to income and is None in months without income.
    """
    months_list = recent_months(now_ms, tz, months)
    first = f"{months_list[0][0]:04d}-{months_list[0][1]:02d}"
    rows = conn.execute(
        "SELECT substr(m.date, 1, 7) AS month, "
        "  COALESCE(SUM(CASE WHEN m.amount_cents > 0 THEN m.amount_cents END), 0) AS income, "
        "  COALESCE(SUM(CASE WHEN m.amount_cents < 0 THEN -m.amount_cents END), 0) AS expenses "
        "FROM movements m JOIN accounts a ON a.id = m.account_id "
        "WHERE a.user_id = ? AND m.is_transfer = 0 AND substr(m.date, 1, 7) >= ? "
        "GROUP BY month",
        (user_id, first),
    ).fetchall()
    totals = {row["month"]: (row["income"], row["expenses"]) for row in rows}
    goal = get_goal(conn, user_id)

    history = []
    for year, month in months_list:
        key = f"{year:04d}-{month:02d}"
        income, expenses = totals.get(key, (0, 0))
        savings = income - expenses
        pct = round(savings * 100 / income, 1) if income > 0 else None
        history.append(
            {
                "month": key,
                "income_cents": income,
                "expenses_cents": expenses,
                "savings_cents": savings,
                "savings_pct": pct,
                "goal_pct": goal,
                "goal_met": pct is not None and pct >= goal,
            }
        )
    return history


def summary(conn, user_id, now_ms, tz):
    accounts = list_accounts(conn, user_id, now_ms)
    known = [a["balance_cents"] for a in accounts if a["balance_cents"] is not None]
    return {
        "total_balance_cents": sum(known) if known else None,
        "accounts_without_reference": sum(1 for a in accounts if a["balance_cents"] is None),
        "accounts": accounts,
        "current_month": savings_history(conn, user_id, now_ms, tz, months=1)[0],
        "savings_goal_pct": get_goal(conn, user_id),
    }


def data_version(conn, user_id, now_ms, tz):
    """A short string that changes whenever something the dashboard shows may have changed.

    It is a handful of cheap aggregates, so the page can ask for it every few seconds and
    reload everything only when it differs. It covers new, edited and transferred movements,
    new reference balances, new accounts, the savings goal and the change of month. Editing a
    concept into another one of exactly the same length is not noticed (the page that made
    the edit already shows it, and the page reloads everything now and then anyway).
    """
    movements = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(m.id), 0), COALESCE(SUM(m.is_transfer), 0), "
        "COALESCE(SUM(LENGTH(m.concept)), 0), COUNT(m.category_id), "
        "COALESCE(SUM(m.category_id), 0), COALESCE(SUM(LENGTH(m.category_source)), 0) "
        "FROM movements m JOIN accounts a ON a.id = m.account_id WHERE a.user_id = ?",
        (user_id,),
    ).fetchone()
    snapshots = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(s.id), 0) "
        "FROM balance_snapshots s JOIN accounts a ON a.id = s.account_id WHERE a.user_id = ?",
        (user_id,),
    ).fetchone()
    accounts = conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE user_id = ?", (user_id,)
    ).fetchone()[0]
    year, month = recent_months(now_ms, tz, 1)[0]
    parts = [*movements, *snapshots, accounts, get_goal(conn, user_id), f"{year:04d}{month:02d}"]
    return "-".join(str(part) for part in parts)


def list_banks(conn, user_id):
    return [
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT bank FROM accounts WHERE user_id = ? ORDER BY bank", (user_id,)
        )
    ]


def list_movements(conn, user_id, bank=None, limit=50, offset=0, pending=False):
    """Newest first. Returns (movements, has_more).

    With ``pending`` only the charges still waiting for a category (none, or only suggested).
    """
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    query = (
        "SELECT m.id, m.date, m.amount_cents, m.subject, m.operation, m.concept, m.is_transfer, "
        "m.category_id, m.category_source, a.bank, a.suffix AS account "
        "FROM movements m JOIN accounts a ON a.id = m.account_id WHERE a.user_id = ? "
    )
    params = [user_id]
    if bank:
        query += "AND a.bank = ? "
        params.append(bank)
    if pending:
        query += (
            "AND m.amount_cents < 0 AND m.is_transfer = 0 "
            "AND (m.category_id IS NULL OR m.category_source = 'auto') "
        )
    query += "ORDER BY m.date DESC, m.received_at DESC, m.id DESC LIMIT ? OFFSET ?"
    rows = conn.execute(query, (*params, limit + 1, max(0, offset))).fetchall()
    movements = [dict(row) | {"is_transfer": bool(row["is_transfer"])} for row in rows[:limit]]
    return movements, len(rows) > limit


def update_movement(
    conn, user_id, movement_id, concept=UNSET, is_transfer=UNSET, category_id=UNSET
):
    """Edit the concept, the transfer flag and/or the category of one of the user's movements.

    Choosing a category (or confirming the suggested one) also stores the merchant in the
    user's history. Raises ValueError for an unknown category or a movement that is not a charge.
    """
    owned = conn.execute(
        "SELECT 1 FROM movements m JOIN accounts a ON a.id = m.account_id "
        "WHERE m.id = ? AND a.user_id = ?",
        (movement_id, user_id),
    ).fetchone()
    if not owned:
        raise NotFoundError("Movement not found")
    if concept is not UNSET:
        value = (concept or "").strip()[:200] or None
        conn.execute("UPDATE movements SET concept = ? WHERE id = ?", (value, movement_id))
    if is_transfer is not UNSET:
        conn.execute(
            "UPDATE movements SET is_transfer = ? WHERE id = ?",
            (int(bool(is_transfer)), movement_id),
        )
    if category_id is not UNSET:
        categories.assign(conn, user_id, movement_id, category_id)


def set_manual_balance(conn, user_id, account_id, balance_cents, now_ms):
    """Record the balance the user typed for one of their accounts, as of now."""
    owned = conn.execute(
        "SELECT 1 FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
    ).fetchone()
    if not owned:
        raise NotFoundError("Account not found")
    return record_balance(conn, account_id, balance_cents, now_ms, SOURCE_MANUAL)


def expenses_by_category(conn, user_id, now_ms, tz, start=None, end=None):
    """Charges between two dates (by the date of the movement) added up per category.

    Transfers between the user's own accounts are not expenses. ``category_id`` None groups
    what is still unclassified. ``pending`` counts every charge waiting for the user (never
    classified, or only suggested), whatever the dates.
    """
    start, end = resolve_range(now_ms, tz, start, end)
    rows = conn.execute(
        "SELECT m.category_id, SUM(-m.amount_cents) AS total, COUNT(*) AS n, "
        "SUM(m.category_source = 'auto') AS suggested "
        "FROM movements m JOIN accounts a ON a.id = m.account_id "
        "WHERE a.user_id = ? AND m.amount_cents < 0 AND m.is_transfer = 0 "
        "AND m.date >= ? AND m.date <= ? GROUP BY m.category_id",
        (user_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    by_id = {row["category_id"]: row for row in rows}
    result = []
    for category in categories.list_categories(conn):
        row = by_id.get(category["id"])
        if row:
            result.append(
                {
                    **category,
                    "total_cents": row["total"],
                    "count": row["n"],
                    "suggested": row["suggested"],
                }
            )
    result.sort(key=lambda item: -item["total_cents"])
    if None in by_id:
        row = by_id[None]
        result.append(
            {
                "id": None,
                "name": "Sin clasificar",
                "total_cents": row["total"],
                "count": row["n"],
                "suggested": 0,
            }
        )
    pending = conn.execute(
        "SELECT COUNT(*) FROM movements m JOIN accounts a ON a.id = m.account_id "
        "WHERE a.user_id = ? AND m.amount_cents < 0 AND m.is_transfer = 0 "
        "AND (m.category_id IS NULL OR m.category_source = 'auto')",
        (user_id,),
    ).fetchone()[0]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "total_cents": sum(item["total_cents"] for item in result),
        "categories": result,
        "pending": pending,
    }
