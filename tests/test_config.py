import pytest

from src.config import ConfigError, Settings

REQUIRED = {"IMAP_USER": "bot@example.com", "IMAP_PASSWORD": "abcd efgh ijkl mnop"}


def test_defaults():
    settings = Settings.from_env(REQUIRED)
    assert settings.imap_host == "imap.gmail.com"
    assert settings.imap_folder == "INBOX"
    assert settings.bank_sender == "alerta@caixabank.com"
    assert settings.db_path == "config/openbankflow.db"
    assert settings.dedupe_window == 30


def test_app_password_spaces_are_removed():
    assert Settings.from_env(REQUIRED).imap_password == "abcdefghijklmnop"


def test_password_is_not_in_repr():
    assert "abcd" not in repr(Settings.from_env(REQUIRED))


def test_overrides():
    env = {**REQUIRED, "IMAP_HOST": "imap.x.com", "BANK_SENDER": "x@y.com", "DB_PATH": "/d/a.db"}
    settings = Settings.from_env(env)
    assert (settings.imap_host, settings.bank_sender, settings.db_path) == (
        "imap.x.com",
        "x@y.com",
        "/d/a.db",
    )


def test_dedupe_window_can_be_configured_and_is_validated():
    assert Settings.from_env({**REQUIRED, "DEDUPE_WINDOW_SECONDS": "30"}).dedupe_window == 30
    assert Settings.from_env({**REQUIRED, "DEDUPE_WINDOW_SECONDS": "0"}).dedupe_window == 0
    for bad in ("abc", "-5", "1.5"):
        with pytest.raises(ConfigError, match="DEDUPE_WINDOW_SECONDS"):
            Settings.from_env({**REQUIRED, "DEDUPE_WINDOW_SECONDS": bad})


def test_missing_required_variables():
    with pytest.raises(ConfigError, match="IMAP_USER, IMAP_PASSWORD"):
        Settings.from_env({})
