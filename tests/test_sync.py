import pytest

from src.database import BankDatabase
from src.mail_parser import MailParser
from src.sync import HISTORY_KEY, sync_new_emails

SENDER = "alerta@caixabank.com"
BODY = (
    "El 21-12-26 s'ha fet un CARREC de MERCADO DE SAN IL en el compte acabat en 015 "
    "per un import de 8,60 EUR."
)


class FakeClient:
    """Stands in for GmailClient. ``emails`` maps message id -> (sender, body, received_at)."""

    def __init__(self, emails, latest="200"):
        self.emails = emails
        self.latest = latest
        self.calls = []

    def list_new_message_ids(self, start, fallback_query):
        self.calls.append(start)
        return list(self.emails), self.latest

    def get_sender(self, message_id):
        return self.emails[message_id][0]

    def get_message(self, message_id):
        return {"id": message_id, "internalDate": self.emails[message_id][2]}

    def get_text(self, message):
        return self.emails[message["id"]][1]

    @staticmethod
    def get_received_at(message):
        return int(message["internalDate"])


@pytest.fixture
def db(tmp_path):
    database = BankDatabase(str(tmp_path / "t.db"))
    database.set_state(HISTORY_KEY, "100")
    return database


def sync(client, db):
    sync_new_emails(client, db, MailParser(), SENDER, "q")


def rows(db):
    import sqlite3

    with sqlite3.connect(db.db_path) as conn:
        return conn.execute("SELECT message_id, amount_cents FROM movements ORDER BY id").fetchall()


def test_stores_new_emails_and_advances_history_id(db):
    client = FakeClient(
        {"a": (SENDER, BODY, 1_000), "b": (SENDER, BODY.replace("8,60", "5,00"), 2_000)}
    )
    sync(client, db)
    assert rows(db) == [("a", -860), ("b", -500)]
    assert db.get_state(HISTORY_KEY) == "200"


def test_all_new_emails_in_one_notification_are_processed(db):
    # Several emails arrive between two notifications: none must be lost.
    emails = {f"m{i}": (SENDER, BODY.replace("8,60", f"{i},00"), i * 10**9) for i in range(1, 4)}
    sync(FakeClient(emails), db)
    assert [r[0] for r in rows(db)] == ["m1", "m2", "m3"]


def test_ignores_other_senders(db):
    sync(FakeClient({"a": ("promo@tienda.com", BODY, 1_000)}), db)
    assert rows(db) == []
    assert db.get_state(HISTORY_KEY) == "200"


def test_repeated_notification_does_not_duplicate(db):
    emails = {"a": (SENDER, BODY, 1_000)}
    sync(FakeClient(emails), db)
    db.set_state(HISTORY_KEY, "100")
    sync(FakeClient(emails), db)
    assert len(rows(db)) == 1


def test_uses_stored_history_id(db):
    client = FakeClient({})
    sync(client, db)
    assert client.calls == ["100"]


def test_failure_keeps_history_id_so_it_is_retried(db):
    client = FakeClient({"a": (SENDER, BODY, 1_000)})
    client.get_message = lambda _id: (_ for _ in ()).throw(RuntimeError("API down"))
    with pytest.raises(RuntimeError):
        sync(client, db)
    assert db.get_state(HISTORY_KEY) == "100"


def test_watch_is_renewed_and_retried_after_failure():
    import threading

    from src.sync import renew_watch_periodically

    stop = threading.Event()
    calls = []

    class Client:
        def setup_watch(self, topic):
            calls.append(topic)
            if len(calls) == 1:
                raise RuntimeError("temporary failure")
            if len(calls) == 3:
                stop.set()

    renew_watch_periodically(Client(), "topic", stop, interval=0.01, retry=0.01)
    assert calls == ["topic", "topic", "topic"]
