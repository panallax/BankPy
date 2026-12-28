"""Expense categories.

Each charge gets a category in this order of preference:

1. The user's *history*: a merchant the user already classified by hand (or confirmed).
   Source ``rule``: it is applied straight away, nothing to confirm.
2. A guess from the merchant name using the keyword lists below. Source ``auto``: it is only a
   suggestion that waits for the user to confirm it (confirming stores it in the history).
3. Nothing: the charge stays pending (``category_id`` NULL) until the user classifies it.

A category chosen by hand (source ``manual``) is never overwritten. Only charges are
classified (credits and income have no category), and never Bizum payments: they name a
person and the reason changes every time, so each one is classified by hand and not remembered.
Categories are the same for every user; the history is per user.
"""

import contextlib
import re
import sqlite3
import unicodedata

DEFAULT_CATEGORIES = [
    "Supermercado",
    "Restauración",
    "Transporte",
    "Ocio",
    "Suscripciones",
    "Salud",
    "Hogar",
    "Ropa y compras",
    "Otros",
]

SOURCE_AUTO = "auto"  # guessed from the name, waiting for the user to confirm
SOURCE_RULE = "rule"  # taken from the user's history
SOURCE_MANUAL = "manual"  # chosen by the user for this very movement

# Keywords are compared with the merchant name in upper case, without accents or symbols.
# A keyword is a whole word (or phrase); a trailing ``*`` also accepts longer words
# (``FARMACI*`` matches FARMACIA). Categories are tried in this order and the first match wins,
# so more specific ones (UBER EATS) come before the generic ones (UBER).
KEYWORDS_TEXT = """
Restauración: RESTAURANT*, RESTAURANTE*, BAR, CAFE, CAFETERIA, CERVECERIA, PIZZERIA, TAPAS,
    BURGER*, MCDONALD*, KFC, TELEPIZZA, DOMINOS, GLOVO, JUST EAT, UBER EATS, STARBUCKS,
    FOSTER*, TGB, PANADERIA, PASTELERIA, FORN, KEBAB, SUSHI, HELADERIA, BOCATERIA, TABERNA,
    ASADOR, PIZZA*, FIVE GUYS, VICIO, RIBS
Supermercado: MERCADONA, CARREFOUR*, LIDL, ALDI, DIA, EROSKI, CONSUM, BONPREU, CAPRABO,
    ALCAMPO, SUPERCOR, CONDIS, SORLI, GADIS, SUPERMERCAT*, SUPERMERCADO*, FRUTERIA,
    CARNICERIA, PESCADERIA, HIPERCOR, MASYMAS, AHORRAMAS, FROIZ, COVIRAN, SPAR
Suscripciones: NETFLIX, SPOTIFY, HBO*, DISNEY*, PRIME VIDEO, AMAZON PRIME, YOUTUBE*, GOOGLE
    ONE, ICLOUD, APPLE COM BILL, DAZN, OPENAI, CHATGPT, ADOBE, DROPBOX, PATREON,
    CRUNCHYROLL, TWITCH, NINTENDO ONLINE, PLAYSTATION PLUS, MICROSOFT 365, NOTION, GITHUB
Salud: FARMACI*, PARAFARMACIA*, CLINICA*, DENTAL*, DENTISTA*, OPTICA*, HOSPITAL*, SANITAS,
    ADESLAS, FISIO*, PSICOLOG*, MEDIC*, LABORATORIO*, CENTRE MEDIC, GIMNAS*, GYM
Hogar: IKEA, LEROY MERLIN, BRICO*, BRICOMART, ENDESA, IBERDROLA, NATURGY, FENOSA, AIGUES*,
    AGUAS, COMUNIDAD*, ALQUILER*, LLOGUER, MOVISTAR, VODAFONE, ORANGE, DIGI, YOIGO,
    MASMOVIL, PEPEPHONE, LOWI, JAZZTEL, FERRETERIA*, CONFORAMA, MAISONS DU MONDE
Transporte: REPSOL, CEPSA, GALP, SHELL, BP, PETRONOR, GASOLINERA*, ESTACION DE SERVICIO,
    RENFE, METRO, TMB, TRANSPORTS*, UBER, CABIFY, BOLT, FREE NOW, ALSA, BLABLACAR, PARKING*,
    APARCAMIENTO*, AUTOPISTA*, PEAJE*, BICING, EMT, TRAM, FGC, RODALIES, TAXI*, ITV, SABA,
    BSM, TELEPEAJE, VIA T
Ocio: CINES*, CINESA, YELMO, TEATRO*, TEATRE*, ENTRADAS*, TICKETMASTER, STEAM*, PLAYSTATION,
    NINTENDO, XBOX, BOOKING*, AIRBNB, HOTEL*, RYANAIR, VUELING, IBERIA, EASYJET, TRAVEL*,
    VIAJES*, MUSEO*, MUSEU*, DISCOTECA*, PORTAVENTURA, ENTRADA*, ELTENEDOR, TICKET*,
    KINEPOLIS
Ropa y compras: ZARA, H M, PULL BEAR, BERSHKA, MASSIMO DUTTI, STRADIVARIUS, PRIMARK, MANGO,
    DECATHLON, AMAZON*, EL CORTE INGLES, ALIEXPRESS, PCCOMPONENTES, MEDIAMARKT, FNAC, SHEIN,
    ZALANDO, WALLAPOP, CORTEFIEL, SPRINGFIELD, TEMU, EBAY, PAYPAL, SPRINTER, LEFTIES, OYSHO,
    TIGER
"""


def _parse_keywords(text):
    """One ``Category: KEYWORD, KEYWORD`` entry per paragraph (continuation lines are indented)."""
    result, name = {}, None
    for line in text.strip().splitlines():
        if line.startswith(" "):
            result[name].extend(k.strip() for k in line.split(",") if k.strip())
        else:
            name, _, rest = line.partition(":")
            result[name] = [k.strip() for k in rest.split(",") if k.strip()]
    return result


KEYWORDS = _parse_keywords(KEYWORDS_TEXT)


def merchant_key(subject):
    """Normalized merchant name used to recognise the same merchant again.

    Upper case, no accents or symbols, single spaces and no purely numeric words (shop or
    terminal numbers change between payments). None when there is nothing to compare.
    """
    if not subject:
        return None
    text = unicodedata.normalize("NFKD", subject).encode("ascii", "ignore").decode().upper()
    words = [word for word in re.sub(r"[^A-Z0-9]+", " ", text).split() if not word.isdigit()]
    return " ".join(words) or None


def is_bizum(subject):
    """Bizum payments name a person, not a business: the same name says nothing about the reason."""
    key = merchant_key(subject)
    return key is not None and "BIZUM" in key.split()


def _compile(keyword):
    wildcard = keyword.endswith("*")
    words = merchant_key(keyword.rstrip("*"))
    ending = r"[A-Z0-9]*" if wildcard else r"(?![A-Z0-9])"
    return re.compile(r"(?<![A-Z0-9])" + re.escape(words) + ending)


_PATTERNS = [
    (category, [_compile(keyword) for keyword in keywords])
    for category, keywords in KEYWORDS.items()
]


def suggest(subject):
    """Name of the category the merchant name points to, or None if it says nothing."""
    key = merchant_key(subject)
    if key is None:
        return None
    for category, patterns in _PATTERNS:
        if any(pattern.search(key) for pattern in patterns):
            return category
    return None


# --- database -------------------------------------------------------------------------


def ensure_schema(conn):
    """Create the tables and columns (safe to run any number of times, from two processes)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            position INTEGER NOT NULL
        )
    """)
    # The history of classified merchants: the same merchant is classified straight away.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS merchant_rules (
            user_id INTEGER NOT NULL,
            merchant_key TEXT NOT NULL,
            category_id INTEGER NOT NULL,
            PRIMARY KEY (user_id, merchant_key)
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(movements)")}
    for name, sql_type in (("category_id", "INTEGER"), ("category_source", "TEXT")):
        if name not in columns:
            with contextlib.suppress(sqlite3.OperationalError):  # the other process added it first
                conn.execute(f"ALTER TABLE movements ADD COLUMN {name} {sql_type}")
    for position, name in enumerate(DEFAULT_CATEGORIES):
        conn.execute(
            "INSERT OR IGNORE INTO categories (name, position) VALUES (?, ?)", (name, position)
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_movements_category ON movements(category_id)")


def list_categories(conn):
    return [
        {"id": row[0], "name": row[1]}
        for row in conn.execute("SELECT id, name FROM categories ORDER BY position, id")
    ]


def _category_id(conn, name):
    row = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def classify(conn, movement_id):
    """Give a charge its category if it has none (history first, then the name)."""
    row = conn.execute(
        "SELECT m.subject, m.amount_cents, m.category_id, a.user_id FROM movements m "
        "LEFT JOIN accounts a ON a.id = m.account_id WHERE m.id = ?",
        (movement_id,),
    ).fetchone()
    if row is None or row[1] >= 0 or row[2] is not None or is_bizum(row[0]):
        return
    subject, _, _, user_id = row
    key = merchant_key(subject)
    if key is None:
        return
    rule = conn.execute(
        "SELECT category_id FROM merchant_rules WHERE user_id = ? AND merchant_key = ?",
        (user_id, key),
    ).fetchone()
    if rule:
        category_id, source = rule[0], SOURCE_RULE
    else:
        name = suggest(subject)
        category_id, source = (_category_id(conn, name), SOURCE_AUTO) if name else (None, None)
    if category_id is not None:
        conn.execute(
            "UPDATE movements SET category_id = ?, category_source = ? WHERE id = ?",
            (category_id, source, movement_id),
        )


def backfill(conn):
    """Classify the charges that have no category yet (older movements, new rules).

    Also undoes any automatic category (suggested or from the history) that a Bizum got.
    """
    for movement_id, subject in conn.execute(
        "SELECT id, subject FROM movements WHERE category_source IN (?, ?)",
        (SOURCE_AUTO, SOURCE_RULE),
    ).fetchall():
        if is_bizum(subject):
            conn.execute(
                "UPDATE movements SET category_id = NULL, category_source = NULL WHERE id = ?",
                (movement_id,),
            )
    for key, user_id in conn.execute("SELECT merchant_key, user_id FROM merchant_rules").fetchall():
        if is_bizum(key):
            conn.execute(
                "DELETE FROM merchant_rules WHERE user_id = ? AND merchant_key = ?", (user_id, key)
            )
    for (movement_id,) in conn.execute(
        "SELECT id FROM movements WHERE category_id IS NULL AND amount_cents < 0"
    ).fetchall():
        classify(conn, movement_id)


def assign(conn, user_id, movement_id, category_id):
    """The user classifies (or confirms) a charge: remember the merchant for the future.

    Charges of the same merchant that were not chosen by hand (pending, suggested or taken from
    the previous history) follow the new category. Raises ValueError for an unknown category or
    a movement that is not a charge, LookupError if the movement is not the user's.
    """
    if not _category_exists(conn, category_id):
        raise ValueError("Unknown category")
    row = conn.execute(
        "SELECT m.subject, m.amount_cents FROM movements m "
        "JOIN accounts a ON a.id = m.account_id WHERE m.id = ? AND a.user_id = ?",
        (movement_id, user_id),
    ).fetchone()
    if row is None:
        raise LookupError("Movement not found")
    if row[1] >= 0:
        raise ValueError("Only charges have a category")
    conn.execute(
        "UPDATE movements SET category_id = ?, category_source = ? WHERE id = ?",
        (category_id, SOURCE_MANUAL, movement_id),
    )
    key = merchant_key(row[0])
    if key is None or is_bizum(row[0]):
        return  # a Bizum is classified one by one: the reason changes with every payment
    conn.execute(
        "INSERT INTO merchant_rules (user_id, merchant_key, category_id) VALUES (?, ?, ?) "
        "ON CONFLICT (user_id, merchant_key) DO UPDATE SET category_id = excluded.category_id",
        (user_id, key, category_id),
    )
    followers = conn.execute(
        "SELECT m.id, m.subject FROM movements m JOIN accounts a ON a.id = m.account_id "
        "WHERE a.user_id = ? AND m.amount_cents < 0 AND m.id != ? "
        "AND (m.category_source IS NULL OR m.category_source != ?)",
        (user_id, movement_id, SOURCE_MANUAL),
    ).fetchall()
    for follower_id, subject in followers:
        if merchant_key(subject) == key:
            conn.execute(
                "UPDATE movements SET category_id = ?, category_source = ? WHERE id = ?",
                (category_id, SOURCE_RULE, follower_id),
            )


def _category_exists(conn, category_id):
    return (
        conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone() is not None
    )
