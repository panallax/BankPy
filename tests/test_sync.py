import sqlite3

import pytest

from src.database import BankDatabase
from src.mail_client import IncomingEmail
from src.mail_parser import MailParser
from src.sync import LAST_UID_KEY, UIDVALIDITY_KEY, sync_new_emails

SENDER = "alerta@caixabank.com"
BODY = (
    "El 21-12-26 s'ha fet un CARREC de MERCADO DE SAN IL en el compte acabat en 015 "
    "per un import de 8,60 EUR."
)


def email(uid, body=BODY, message_id=None, received_at=None):
    return IncomingEmail(uid, message_id or f"<m{uid}>", received_at or uid * 10**9, body)


class FakeClient:
    def __init__(self, emails, uidvalidity=1):
        self.emails = emails
        self.uidvalidity = uidvalidity
        self.calls = []

    def fetch_new(self, sender, after_uid):
        self.calls.append(after_uid)
        return [e for e in self.emails if e.uid > after_uid]


@pytest.fixture
def db(tmp_path):
    return BankDatabase(str(tmp_path / "t.db"))


def sync(client, db):
    sync_new_emails(client, db, MailParser(), SENDER)


def rows(db):
    with sqlite3.connect(db.db_path) as conn:
        return conn.execute("SELECT message_id, amount_cents FROM movements ORDER BY id").fetchall()


def test_stores_emails_and_advances_uid(db):
    sync(FakeClient([email(1), email(2, BODY.replace("8,60", "5,00"))]), db)
    assert rows(db) == [("<m1>", -860), ("<m2>", -500)]
    assert db.get_state(LAST_UID_KEY) == "2"
    assert db.get_state(UIDVALIDITY_KEY) == "1"


def test_only_reads_emails_after_stored_uid(db):
    client = FakeClient([email(1), email(2)])
    sync(client, db)
    sync(client, db)
    assert client.calls == [0, 2]
    assert len(rows(db)) == 2


def test_several_emails_between_syncs_are_all_processed(db):
    emails = [email(i, BODY.replace("8,60", f"{i},00")) for i in range(1, 4)]
    sync(FakeClient(emails), db)
    assert [r[0] for r in rows(db)] == ["<m1>", "<m2>", "<m3>"]


def test_uidvalidity_change_rereads_everything_without_duplicates(db):
    sync(FakeClient([email(1)]), db)
    # The mailbox was rebuilt: same email, new UID numbering, same Message-ID.
    client = FakeClient([email(5, message_id="<m1>")], uidvalidity=2)
    sync(client, db)
    assert client.calls == [0]
    assert len(rows(db)) == 1
    assert db.get_state(UIDVALIDITY_KEY) == "2"


def test_bank_duplicate_email_is_discarded(db):
    # Different Message-ID, same content, ten seconds apart.
    sync(FakeClient([email(1, received_at=10**12), email(2, received_at=10**12 + 10_000)]), db)
    assert len(rows(db)) == 1


def test_identical_payment_a_minute_later_is_a_new_movement(db):
    sync(FakeClient([email(1, received_at=10**12), email(2, received_at=10**12 + 60_000)]), db)
    assert len(rows(db)) == 2


def test_unreadable_emails_are_skipped_but_uid_advances(db):
    sync(FakeClient([email(1, body="Correo cualquiera"), email(2, body=None)]), db)
    assert rows(db) == []
    assert db.get_state(LAST_UID_KEY) == "2"


def test_failure_keeps_uid_so_it_is_retried(db):
    db.insert_movement = lambda **_: (_ for _ in ()).throw(RuntimeError("disk full"))
    with pytest.raises(RuntimeError):
        sync(FakeClient([email(1)]), db)
    assert db.get_state(LAST_UID_KEY) is None


def test_balance_email_is_never_stored_as_a_movement(db):
    # Looks like a bank email with an amount, but it is neither a charge nor a credit.
    balance = (
        "Informació de saldo\n\nEl 01-01-27 el saldo del compte acabat en 015 és de 1.234,56 EUR."
    )
    sync(FakeClient([email(1, balance), email(2)]), db)
    assert rows(db) == [("<m2>", -860)]
    assert db.get_state(LAST_UID_KEY) == "2"


BALANCE_BODY = "El saldo disponible en el compte acabat en 015 el dia 25-12-26 és de 123,45 EUR."


def snapshots(db):
    with sqlite3.connect(db.db_path) as conn:
        return conn.execute(
            "SELECT balance_cents, at_ms, source, expected_cents FROM balance_snapshots"
        ).fetchall()


def test_balance_email_becomes_a_reference_balance(db):
    sync(FakeClient([email(1, BALANCE_BODY)]), db)
    assert snapshots(db) == [(12345, 10**9, "bank_email", None)]
    assert rows(db) == []


def test_balance_email_records_the_drift_and_is_not_stored_twice(db):
    sync(FakeClient([email(1, BALANCE_BODY), email(2)]), db)
    later = email(3, BALANCE_BODY.replace("123,45", "100,00"))
    client = FakeClient([later])
    sync(client, db)
    assert [s[0] for s in snapshots(db)] == [12345, 10000]
    assert snapshots(db)[1][3] == 12345 - 860  # expected: reference + the charge of email 2
    # Re-reading everything (UIDVALIDITY change) must not add references again.
    sync(FakeClient([email(1, BALANCE_BODY), later], uidvalidity=2), db)
    assert len(snapshots(db)) == 2
