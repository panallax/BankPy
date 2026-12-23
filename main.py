import logging
import os
import threading

from src.database import BankDatabase
from src.gmail_client import GmailClient
from src.mail_parser import MailParser
from src.pubsub_handler import start_listening
from src.sync import HISTORY_KEY, renew_watch_periodically, sync_new_emails

PROJECT_ID = "email-sender-493015"
SUBSCRIPTION_ID = "email-pull"
TOPIC_NAME = "projects/email-sender-493015/topics/email-received"

BANK_SENDER = "alerta@caixabank.com"
FALLBACK_QUERY = f"from:{BANK_SENDER} newer_than:7d"


def main():
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    os.makedirs("config", exist_ok=True)
    client = GmailClient("config/credentials.json", "config/token_alex.json")
    database = BankDatabase()
    parser = MailParser()

    watch = client.setup_watch(TOPIC_NAME)
    if database.get_state(HISTORY_KEY) is None:
        # First run: only emails arriving from now on are processed.
        database.set_state(HISTORY_KEY, watch["historyId"])

    def on_notification(_data):
        sync_new_emails(client, database, parser, BANK_SENDER, FALLBACK_QUERY)

    stop_event = threading.Event()
    threading.Thread(
        target=renew_watch_periodically,
        args=(client, TOPIC_NAME, stop_event),
        daemon=True,
    ).start()

    try:
        start_listening(PROJECT_ID, SUBSCRIPTION_ID, on_notification)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
