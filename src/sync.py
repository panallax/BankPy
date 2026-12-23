import logging
import threading

from src.mail_parser import parse_amount_cents

logger = logging.getLogger(__name__)

HISTORY_KEY = "gmail_history_id"

# googleapiclient is not thread-safe and Pub/Sub runs callbacks in several threads, so
# only one sync runs at a time. Two notifications therefore never read the same historyId.
sync_lock = threading.Lock()


def process_message(client, database, parser, message_id, sender):
    """Store the movement of one email. Returns a short status string."""
    if database.message_exists(message_id):
        return "already processed"
    if sender.lower() not in client.get_sender(message_id).lower():
        return "ignored (other sender)"

    message = client.get_message(message_id)
    text = client.get_text(message)
    if text is None:
        return "ignored (no readable body)"

    movement = parser.process_message(text)
    amount_cents = parse_amount_cents(movement["amount"])
    if amount_cents is None:
        return "ignored (no amount found)"

    inserted = database.insert_movement(
        amount_cents=amount_cents,
        subject=movement["subject"],
        operation=movement["operation"],
        date=movement["date"],
        message_id=message_id,
        received_at=client.get_received_at(message),
        account=movement["account"],
        concept=movement["concept"],
    )
    return "stored" if inserted else "duplicate discarded"


def sync_new_emails(client, database, parser, sender, fallback_query):
    """Process every email that arrived since the last stored historyId.

    The historyId only advances when every message was handled without errors, so a
    failed run is retried in full (already stored messages are skipped).
    """
    with sync_lock:
        start = database.get_state(HISTORY_KEY)
        if start is None:
            logger.warning("No stored historyId; nothing to sync until the watch is set up")
            return

        ids, latest = client.list_new_message_ids(start, fallback_query)
        failed = False
        for message_id in ids:
            try:
                status = process_message(client, database, parser, message_id, sender)
                logger.info("Message %s: %s", message_id, status)
            except Exception:
                failed = True
                logger.exception("Message %s failed", message_id)
        if failed:
            raise RuntimeError("Some messages failed; historyId not advanced")
        database.set_state(HISTORY_KEY, latest)


def renew_watch_periodically(client, topic_name, stop_event, interval=24 * 3600, retry=300):
    """Renew the Gmail watch until ``stop_event`` is set.

    Gmail expires a watch after 7 days; renewing daily keeps notifications flowing.
    A failed renewal is retried after ``retry`` seconds.
    """
    wait = interval
    while not stop_event.wait(wait):
        try:
            with sync_lock:
                client.setup_watch(topic_name)
            logger.info("Gmail watch renewed")
            wait = interval
        except Exception:
            logger.exception("Could not renew the Gmail watch, retrying in %s s", retry)
            wait = retry
