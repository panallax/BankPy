import logging
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser

from bs4 import BeautifulSoup
from imapclient import IMAPClient

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IncomingEmail:
    uid: int
    message_id: str
    received_at: int  # epoch milliseconds
    text: str | None


def extract_text(message):
    """Plain text of an email, converting HTML to text when there is no plain part."""
    body = message.get_body(preferencelist=("plain", "html"))
    if body is None:
        return None
    content = body.get_content()
    if body.get_content_type() == "text/html":
        return BeautifulSoup(content, "html.parser").get_text(separator="\n", strip=True)
    return content


def parse_email(uid, raw, internal_date):
    """Build an IncomingEmail from the raw RFC822 bytes and the server's INTERNALDATE.

    ``message_id`` is the Message-ID header, which stays the same if the mailbox UIDs are
    renumbered; ``uid-<n>`` is only a fallback for emails without that header.
    """
    message = BytesParser(policy=policy.default).parsebytes(raw)
    message_id = str(message["Message-ID"] or "").strip() or f"uid-{uid}"
    return IncomingEmail(
        uid=uid,
        message_id=message_id,
        received_at=int(internal_date.timestamp() * 1000),
        text=extract_text(message),
    )


class ImapMailClient:
    """Reads bank notification emails over IMAP (read-only: emails are never marked as read)."""

    def __init__(self, imap, folder="INBOX"):
        self.imap = imap
        info = imap.select_folder(folder, readonly=True)
        self.uidvalidity = int(info[b"UIDVALIDITY"])

    @classmethod
    def connect(cls, host, user, password, folder="INBOX"):
        imap = IMAPClient(host, ssl=True, timeout=60)
        imap.normalise_times = False  # keep timezone-aware INTERNALDATE
        imap.login(user, password)
        return cls(imap, folder)

    def fetch_new(self, sender, after_uid):
        """Emails from ``sender`` with a UID greater than ``after_uid``, oldest first."""
        # "N:*" always includes the newest message even if its UID is below N: filter it out.
        uids = sorted(
            uid
            for uid in self.imap.search(["FROM", sender, "UID", f"{after_uid + 1}:*"])
            if uid > after_uid
        )
        if not uids:
            return []
        fetched = self.imap.fetch(uids, ["RFC822", "INTERNALDATE"])
        return [
            parse_email(uid, fetched[uid][b"RFC822"], fetched[uid][b"INTERNALDATE"]) for uid in uids
        ]

    def wait_for_changes(self, timeout):
        """Block until the server reports changes or ``timeout`` seconds pass (IMAP IDLE)."""
        self.imap.idle()
        try:
            self.imap.idle_check(timeout=timeout)
        finally:
            self.imap.idle_done()

    def close(self):
        try:
            self.imap.logout()
        except Exception:
            logger.debug("IMAP logout failed", exc_info=True)
