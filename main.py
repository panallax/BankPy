import logging
import os
import threading

from src.config import ConfigError, Settings
from src.database import BankDatabase
from src.gmail_client import GmailClient
from src.mail_parser import MailParser
from src.pubsub_handler import start_listening
from src.sync import HISTORY_KEY, renew_watch_periodically, sync_new_emails


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        raise SystemExit(f"{error}. See .env.example") from error

    os.makedirs(os.path.dirname(settings.token_path) or ".", exist_ok=True)
    client = GmailClient(settings.credentials_path, settings.token_path)
    database = BankDatabase(settings.db_path)
    parser = MailParser()

    watch = client.setup_watch(settings.topic_name)
    if database.get_state(HISTORY_KEY) is None:
        # First run: only emails arriving from now on are processed.
        database.set_state(HISTORY_KEY, watch["historyId"])

    def on_notification(_data):
        sync_new_emails(client, database, parser, settings.bank_sender, settings.fallback_query)

    stop_event = threading.Event()
    threading.Thread(
        target=renew_watch_periodically,
        args=(client, settings.topic_name, stop_event),
        daemon=True,
    ).start()

    try:
        start_listening(settings.project_id, settings.subscription_id, on_notification)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
