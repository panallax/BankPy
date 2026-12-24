import pytest
from imapclient.exceptions import LoginError

import main


class Stop(BaseException):
    """Ends the endless loop in tests (not an Exception, so serve() does not swallow it)."""


def serve_with(script):
    """Run main.serve() where each call of run_once does the next action of ``script``."""
    sleeps = []
    actions = iter(script)

    def run_once(settings, database, parser, on_synced):
        action = next(actions)
        if action == "synced":
            on_synced()
            raise ConnectionError("dropped")
        raise action

    def sleep(seconds):
        sleeps.append(seconds)

    with pytest.raises(Stop):
        main.serve(None, None, None, run_once=run_once, sleep=sleep)
    return sleeps


def test_reconnects_with_growing_waits_up_to_the_maximum():
    errors = [ConnectionError("x")] * 7 + [Stop()]
    assert serve_with(errors) == [5, 10, 20, 40, 80, 160, 300]


def test_wait_restarts_after_a_successful_sync():
    sleeps = serve_with([ConnectionError("x"), ConnectionError("x"), "synced", Stop()])
    assert sleeps == [5, 10, 5]


def test_wrong_password_waits_an_hour_instead_of_exiting_or_retrying_fast():
    sleeps = serve_with([LoginError("bad"), LoginError("bad"), Stop()])
    assert sleeps == [main.LOGIN_RETRY_SECONDS, main.LOGIN_RETRY_SECONDS]
    assert main.LOGIN_RETRY_SECONDS >= 3600
