import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.database import BankDatabase

TZ = ZoneInfo("Europe/Madrid")


def ms(year, month, day, hour=12):
    """Epoch milliseconds of a local (Madrid) date and hour."""
    return int(datetime(year, month, day, hour, tzinfo=TZ).timestamp() * 1000)


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    BankDatabase(path)
    return path


@pytest.fixture
def conn(db_path):
    with closing(sqlite3.connect(db_path)) as connection:
        connection.row_factory = sqlite3.Row
        yield connection
        connection.commit()


_counter = {"n": 0}


def add_movement(db_path, cents, date, received_at, account="015", bank="CaixaBank", **kwargs):
    """Insert a movement through the real ingestion path (unique message id per call)."""
    _counter["n"] += 1
    stored = BankDatabase(db_path).insert_movement(
        amount_cents=cents,
        subject=kwargs.pop("subject", "SHOP"),
        operation="ABONAMENT" if cents > 0 else "CARREC",
        date=date,
        message_id=f"<m{_counter['n']}>",
        received_at=received_at,
        account=account,
        bank=bank,
        **kwargs,
    )
    assert stored
