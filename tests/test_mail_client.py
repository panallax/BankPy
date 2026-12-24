from datetime import UTC, datetime
from unittest.mock import MagicMock

from src.mail_client import ImapMailClient, parse_email

DATE = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
BODY = (
    "El 21-12-26 s'ha fet un CARREC de TIENDA en el compte acabat en 015 per un import de 8,60 EUR."
)


def raw(body, content_type="text/plain", message_id="<abc@mail>"):
    header = f"From: alerta@caixabank.com\r\nContent-Type: {content_type}; charset=utf-8\r\n"
    if message_id:
        header += f"Message-ID: {message_id}\r\n"
    return (header + "\r\n" + body).encode()


def test_parse_plain_email():
    email = parse_email(7, raw(BODY), DATE)
    assert email.uid == 7
    assert email.message_id == "<abc@mail>"
    assert email.received_at == int(DATE.timestamp() * 1000)
    assert "CARREC de TIENDA" in email.text


def test_parse_html_email_is_converted_to_text():
    html = "<html><body><p>Informació</p><p>El 21-12-26 CARREC</p></body></html>"
    email = parse_email(1, raw(html, "text/html"), DATE)
    assert email.text.splitlines() == ["Informació", "El 21-12-26 CARREC"]


def test_missing_message_id_falls_back_to_uid():
    assert parse_email(9, raw(BODY, message_id=None), DATE).message_id == "uid-9"


def make_client(search_result, fetched=None):
    imap = MagicMock()
    imap.select_folder.return_value = {b"UIDVALIDITY": 123}
    imap.search.return_value = search_result
    imap.fetch.return_value = fetched or {}
    return ImapMailClient(imap), imap


def test_reads_uidvalidity_and_opens_folder_read_only():
    client, imap = make_client([])
    assert client.uidvalidity == 123
    imap.select_folder.assert_called_once_with("INBOX", readonly=True)


def test_fetch_new_filters_uids_and_returns_oldest_first():
    fetched = {
        12: {b"RFC822": raw(BODY, message_id="<b>"), b"INTERNALDATE": DATE},
        11: {b"RFC822": raw(BODY, message_id="<a>"), b"INTERNALDATE": DATE},
    }
    client, imap = make_client([12, 11, 5], fetched)  # IMAP "N:*" may return an older UID
    emails = client.fetch_new("alerta@caixabank.com", 10)
    assert [e.uid for e in emails] == [11, 12]
    imap.search.assert_called_once_with(["FROM", "alerta@caixabank.com", "UID", "11:*"])
    imap.fetch.assert_called_once_with([11, 12], ["RFC822", "INTERNALDATE"])


def test_fetch_new_without_results_does_not_fetch():
    client, imap = make_client([5])
    assert client.fetch_new("x", 10) == []
    imap.fetch.assert_not_called()
