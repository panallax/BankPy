import logging
import time

from imapclient.exceptions import LoginError

from src.config import ConfigError, Settings
from src.database import BankDatabase
from src.mail_client import ImapMailClient
from src.mail_parser import MailParser
from src.sync import sync_new_emails

logger = logging.getLogger(__name__)

IDLE_TIMEOUT = 300  # seconds; the connection is refreshed and a sync runs at least this often
MIN_BACKOFF = 5
MAX_BACKOFF = 300


def run(settings, database, parser, on_synced):
    """Connect, sync and wait for new emails until the connection fails."""
    client = ImapMailClient.connect(
        settings.imap_host, settings.imap_user, settings.imap_password, settings.imap_folder
    )
    try:
        while True:
            sync_new_emails(client, database, parser, settings.bank_sender)
            on_synced()
            client.wait_for_changes(IDLE_TIMEOUT)
    finally:
        client.close()


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        raise SystemExit(f"{error}. See .env.example") from error

    database = BankDatabase(settings.db_path, settings.dedupe_window)
    parser = MailParser()
    backoff = MIN_BACKOFF

    def reset_backoff():
        nonlocal backoff
        backoff = MIN_BACKOFF

    while True:
        try:
            run(settings, database, parser, reset_backoff)
        except LoginError as error:
            # Retrying a wrong password would get the account locked: stop instead.
            raise SystemExit(f"IMAP login failed: {error}") from error
        except Exception:
            logger.exception("Connection lost, reconnecting in %s s", backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)


if __name__ == "__main__":
    main()
