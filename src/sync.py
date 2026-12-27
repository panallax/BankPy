import logging

from src.mail_parser import parse_amount_cents

logger = logging.getLogger(__name__)

UIDVALIDITY_KEY = "imap_uidvalidity"
LAST_UID_KEY = "imap_last_uid"


def process_email(database, parser, email):
    """Store the movement of one email. Returns a short status string."""
    if database.message_exists(email.message_id):
        return "already processed"
    if email.text is None:
        return "ignored (no readable body)"

    movement = parser.process_message(email.text)
    if movement["balance"] is not None:
        balance_cents = parse_amount_cents(movement["balance"])
        if balance_cents is None:
            return "ignored (unreadable balance)"
        stored = database.record_bank_balance(
            parser.BANK, movement["balance_account"], balance_cents, email.received_at
        )
        return "balance stored" if stored else "balance already stored"
    if movement["operation"] is None:
        # Not a charge or a credit (e.g. the monthly balance email): never store it as one.
        return "ignored (not a movement)"
    amount_cents = parse_amount_cents(movement["amount"])
    if amount_cents is None:
        return "ignored (no amount found)"

    inserted = database.insert_movement(
        amount_cents=amount_cents,
        subject=movement["subject"],
        operation=movement["operation"],
        date=movement["date"],
        message_id=email.message_id,
        received_at=email.received_at,
        account=movement["account"],
        concept=movement["concept"],
        bank=parser.BANK,
    )
    return "stored" if inserted else "duplicate discarded"


def sync_new_emails(client, database, parser, sender):
    """Process every email from ``sender`` that arrived after the last stored UID.

    The stored UID only advances when every email was handled without errors, so a failed
    run is retried in full (already stored emails are skipped). If the mailbox UIDVALIDITY
    changed, UIDs are no longer comparable: everything is re-read and deduplicated by
    Message-ID. The first run also reads all existing emails from ``sender``.
    """
    last_uid = int(database.get_state(LAST_UID_KEY) or 0)
    if database.get_state(UIDVALIDITY_KEY) != str(client.uidvalidity):
        last_uid = 0

    emails = client.fetch_new(sender, last_uid)
    failed = False
    for email in emails:
        try:
            status = process_email(database, parser, email)
            logger.info("Email uid=%s: %s", email.uid, status)
        except Exception:
            failed = True
            logger.exception("Email uid=%s failed", email.uid)
    if failed:
        raise RuntimeError("Some emails failed; stored UID not advanced")

    database.set_state(UIDVALIDITY_KEY, client.uidvalidity)
    if emails:
        database.set_state(LAST_UID_KEY, max(email.uid for email in emails))
    elif last_uid == 0:
        database.set_state(LAST_UID_KEY, 0)
