from unittest.mock import MagicMock

import pytest
from googleapiclient.errors import HttpError

from src.gmail_client import GmailClient


def make_client():
    client = object.__new__(GmailClient)  # skip OAuth in __init__
    client.service = MagicMock()
    return client


def history_page(ids, history_id, next_token=None):
    page = {"history": [{"messagesAdded": [{"message": {"id": i}}]} for i in ids]}
    page["historyId"] = history_id
    if next_token:
        page["nextPageToken"] = next_token
    return page


def http_error(status):
    return HttpError(MagicMock(status=status), b"error")


def test_follows_pagination_and_deduplicates_ids():
    client = make_client()
    history = client.service.users.return_value.history.return_value
    history.list.return_value.execute.side_effect = [
        history_page(["a", "b"], "150", next_token="t"),
        history_page(["b", "c"], "180"),
    ]
    assert client.list_new_message_ids("100", "q") == (["a", "b", "c"], "180")


def test_expired_history_falls_back_to_search():
    client = make_client()
    users = client.service.users.return_value
    users.history.return_value.list.return_value.execute.side_effect = http_error(404)
    # Gmail lists newest first; the fallback must return oldest first.
    users.messages.return_value.list.return_value.execute.return_value = {
        "messages": [{"id": "new"}, {"id": "old"}]
    }
    users.getProfile.return_value.execute.return_value = {"historyId": "999"}
    assert client.list_new_message_ids("1", "q") == (["old", "new"], "999")


def test_other_http_errors_are_raised():
    client = make_client()
    users = client.service.users.return_value
    users.history.return_value.list.return_value.execute.side_effect = http_error(500)
    with pytest.raises(HttpError):
        client.list_new_message_ids("1", "q")
