import pytest

from src import auth, categories, queries
from src.database import BankDatabase
from tests.conftest import TZ, add_movement, ms

NOW = ms(2027, 1, 15)


@pytest.fixture
def user_id(db_path):
    return auth.create_user(db_path, "alex", "a-long-enough-password")


def movement(conn, movement_id):
    return conn.execute(
        "SELECT category_id, category_source FROM movements WHERE id = ?", (movement_id,)
    ).fetchone()


def category_id(conn, name):
    return conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()[0]


def charge(db_path, subject, day=2, cents=-500):
    add_movement(db_path, cents, f"2027-01-{day:02d}", ms(2027, 1, day), subject=subject)


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("MERCADONA ESPANA 0231", "Supermercado"),
        ("Cafetería Sol", "Restauración"),
        ("UBER EATS BCN", "Restauración"),  # more specific than UBER
        ("UBER *TRIP", "Transporte"),
        ("H&M HENNES", "Ropa y compras"),
        ("AMAZON PRIME", "Suscripciones"),
        ("AMAZON EU SARL", "Ropa y compras"),
        ("FARMACIA LOPEZ", "Salud"),
        ("BARCELONA SA", None),  # BAR is a whole word, not a prefix
        ("MERCADO DE SAN IL", None),
        ("", None),
        (None, None),
    ],
)
def test_suggests_a_category_from_the_name(subject, expected):
    assert categories.suggest(subject) == expected


def test_merchant_key_ignores_case_accents_symbols_and_numbers():
    assert categories.merchant_key("  Cafetería  Sol, 0231 ") == "CAFETERIA SOL"
    assert categories.merchant_key("1234") is None


def test_default_categories_are_the_agreed_ones(conn):
    names = [c["name"] for c in categories.list_categories(conn)]
    assert names == categories.DEFAULT_CATEGORIES
    assert "Educación" not in names


def test_new_charges_are_suggested_or_left_pending(db_path, conn, user_id):
    charge(db_path, "MERCADONA ESPANA")
    charge(db_path, "MERCADO DE SAN IL")
    assert tuple(movement(conn, 1)) == (category_id(conn, "Supermercado"), "auto")
    assert tuple(movement(conn, 2)) == (None, None)


def test_credits_are_never_classified(db_path, conn, user_id):
    charge(db_path, "MERCADONA ESPANA", cents=500)
    assert tuple(movement(conn, 1)) == (None, None)


def test_choosing_a_category_remembers_the_merchant(db_path, conn, user_id):
    charge(db_path, "MERCADO DE SAN IL", day=2)
    charge(db_path, "mercado de san il 55", day=3)  # same merchant, other spelling
    charge(db_path, "OTRO SITIO", day=4)
    ocio = category_id(conn, "Ocio")
    queries.update_movement(conn, user_id, 1, category_id=ocio)
    conn.commit()
    assert tuple(movement(conn, 1)) == (ocio, "manual")
    assert tuple(movement(conn, 2)) == (ocio, "rule")  # the past one follows
    assert tuple(movement(conn, 3)) == (None, None)
    charge(db_path, "MERCADO DE SAN IL", day=10)  # and so does the future
    assert tuple(movement(conn, 4)) == (ocio, "rule")


def test_the_history_beats_the_name_and_confirming_stores_it(db_path, conn, user_id):
    charge(db_path, "MERCADONA ESPANA", day=2)
    hogar = category_id(conn, "Hogar")
    queries.update_movement(conn, user_id, 1, category_id=hogar)  # not what the name says
    conn.commit()
    charge(db_path, "MERCADONA ESPANA", day=3)
    assert tuple(movement(conn, 2)) == (hogar, "rule")

    charge(db_path, "REPSOL", day=4)  # suggested: Transporte
    suggested = movement(conn, 3)
    assert suggested[1] == "auto"
    queries.update_movement(conn, user_id, 3, category_id=suggested[0])  # confirm it
    conn.commit()
    assert movement(conn, 3)[1] == "manual"
    charge(db_path, "REPSOL", day=5)
    assert movement(conn, 4)[1] == "rule"


def test_a_category_chosen_by_hand_is_never_overwritten(db_path, conn, user_id):
    charge(db_path, "MERCADO DE SAN IL", day=2)
    charge(db_path, "MERCADO DE SAN IL", day=3)
    ocio, salud = category_id(conn, "Ocio"), category_id(conn, "Salud")
    queries.update_movement(conn, user_id, 1, category_id=ocio)
    queries.update_movement(conn, user_id, 2, category_id=salud)  # this one differs on purpose
    conn.commit()
    assert tuple(movement(conn, 1)) == (ocio, "manual")  # the rule change did not touch it
    assert tuple(movement(conn, 2)) == (salud, "manual")


def test_the_history_belongs_to_each_user(db_path, conn, user_id):
    other = auth.create_user(db_path, "ana", "another-long-password")
    charge(db_path, "MERCADO DE SAN IL")
    queries.update_movement(conn, user_id, 1, category_id=category_id(conn, "Ocio"))
    conn.commit()
    row = conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE user_id = ?", (other,))
    assert row.fetchone()[0] == 0


def test_rejects_unknown_categories_credits_and_foreign_movements(db_path, conn, user_id):
    other = auth.create_user(db_path, "ana", "another-long-password")
    charge(db_path, "MERCADO DE SAN IL")
    charge(db_path, "SUELDO", day=3, cents=100_000)
    with pytest.raises(ValueError):
        queries.update_movement(conn, user_id, 1, category_id=999)
    with pytest.raises(ValueError):
        queries.update_movement(conn, user_id, 2, category_id=category_id(conn, "Ocio"))
    with pytest.raises(queries.NotFoundError):
        queries.update_movement(conn, other, 1, category_id=category_id(conn, "Ocio"))


def test_old_charges_are_classified_when_the_database_opens(db_path, conn, user_id):
    charge(db_path, "MERCADONA ESPANA")
    conn.execute("UPDATE movements SET category_id = NULL, category_source = NULL")
    conn.commit()
    BankDatabase(db_path)  # opening it again fills in the gaps
    assert movement(conn, 1)[1] == "auto"


def test_expenses_by_category_and_pending(db_path, conn, user_id):
    charge(db_path, "MERCADONA ESPANA", day=2, cents=-1_000)
    charge(db_path, "MERCADONA ESPANA", day=3, cents=-500)
    charge(db_path, "MERCADO DE SAN IL", day=4, cents=-300)
    charge(db_path, "REPSOL", day=5, cents=-2_000)
    charge(db_path, "SUELDO", day=6, cents=100_000)  # income: not an expense
    charge(db_path, "MERCADONA ESPANA", day=7, cents=-9_999)
    charge(db_path, "REPSOL", day=8, cents=-700)
    conn.execute("UPDATE movements SET is_transfer = 1 WHERE id = 6")  # between own accounts
    conn.execute("UPDATE movements SET date = '2026-12-31' WHERE id = 7")  # outside the range
    conn.commit()
    result = queries.expenses_by_category(conn, user_id, NOW, TZ)
    summary = [(c["name"], c["total_cents"], c["count"]) for c in result["categories"]]
    assert summary == [
        ("Transporte", 2_000, 1),
        ("Supermercado", 1_500, 2),
        ("Sin clasificar", 300, 1),
    ]
    assert result["total_cents"] == 3_800
    assert result["pending"] == 5  # 4 suggested + 1 unclassified (the transfer never counts)
    assert queries.list_movements(conn, user_id, pending=True)[0][0]["subject"] == "REPSOL"


def test_data_version_changes_when_a_category_is_chosen(db_path, conn, user_id):
    charge(db_path, "MERCADO DE SAN IL")
    before = queries.data_version(conn, user_id, NOW, TZ)
    queries.update_movement(conn, user_id, 1, category_id=category_id(conn, "Ocio"))
    assert queries.data_version(conn, user_id, NOW, TZ) != before


def test_bizum_payments_are_never_classified_automatically(db_path, conn, user_id):
    charge(db_path, "BIZUM A MARIA GARCIA", day=2)
    charge(db_path, "BIZUM A MARIA GARCIA", day=3)
    assert tuple(movement(conn, 1)) == (None, None)
    ocio = category_id(conn, "Ocio")
    queries.update_movement(conn, user_id, 1, category_id=ocio)  # this reason is only for this one
    conn.commit()
    assert tuple(movement(conn, 1)) == (ocio, "manual")
    assert tuple(movement(conn, 2)) == (None, None)  # the other payment is not touched
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules").fetchone()[0] == 0
    charge(db_path, "Bizum a María García", day=4)  # nor the next ones
    assert tuple(movement(conn, 3)) == (None, None)


def test_bizum_is_still_pending_until_classified(db_path, conn, user_id):
    charge(db_path, "BIZUM A MARIA GARCIA")
    assert queries.list_movements(conn, user_id, pending=True)[0][0]["subject"].startswith("BIZUM")
    assert queries.expenses_by_category(conn, user_id, NOW, TZ)["pending"] == 1


def test_opening_the_database_clears_automatic_categories_of_bizum(db_path, conn, user_id):
    charge(db_path, "BIZUM A MARIA GARCIA")
    ocio = category_id(conn, "Ocio")
    conn.execute("UPDATE movements SET category_id = ?, category_source = 'rule'", (ocio,))
    conn.execute(
        "INSERT INTO merchant_rules (user_id, merchant_key, category_id) VALUES (?, ?, ?)",
        (user_id, "BIZUM A MARIA GARCIA", ocio),
    )
    conn.commit()
    BankDatabase(db_path)
    assert tuple(movement(conn, 1)) == (None, None)
    assert conn.execute("SELECT COUNT(*) FROM merchant_rules").fetchone()[0] == 0
