import pytest

from src.config import ConfigError, Settings

REQUIRED = {"GOOGLE_PROJECT_ID": "proj", "PUBSUB_SUBSCRIPTION_ID": "sub"}


def test_defaults_and_derived_values():
    settings = Settings.from_env(REQUIRED)
    assert settings.topic_name == "projects/proj/topics/email-received"
    assert settings.fallback_query == "from:alerta@caixabank.com newer_than:7d"
    assert settings.db_path == "config/openbankflow.db"


def test_overrides():
    env = {**REQUIRED, "PUBSUB_TOPIC_ID": "t", "BANK_SENDER": "x@y.com", "DB_PATH": "/data/a.db"}
    settings = Settings.from_env(env)
    assert settings.topic_name == "projects/proj/topics/t"
    assert settings.bank_sender == "x@y.com"
    assert settings.db_path == "/data/a.db"


def test_missing_required_variables():
    with pytest.raises(ConfigError, match="GOOGLE_PROJECT_ID, PUBSUB_SUBSCRIPTION_ID"):
        Settings.from_env({})
