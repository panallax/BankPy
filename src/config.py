import os
from dataclasses import dataclass


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    project_id: str
    subscription_id: str
    topic_id: str
    bank_sender: str
    credentials_path: str
    token_path: str
    db_path: str

    @property
    def topic_name(self):
        return f"projects/{self.project_id}/topics/{self.topic_id}"

    @property
    def fallback_query(self):
        return f"from:{self.bank_sender} newer_than:7d"

    @classmethod
    def from_env(cls, env=None):
        """Build the settings from environment variables, failing early if any is missing."""
        env = os.environ if env is None else env
        missing = [
            name for name in ("GOOGLE_PROJECT_ID", "PUBSUB_SUBSCRIPTION_ID") if not env.get(name)
        ]
        if missing:
            raise ConfigError(f"Missing required environment variables: {', '.join(missing)}")
        return cls(
            project_id=env["GOOGLE_PROJECT_ID"],
            subscription_id=env["PUBSUB_SUBSCRIPTION_ID"],
            topic_id=env.get("PUBSUB_TOPIC_ID", "email-received"),
            bank_sender=env.get("BANK_SENDER", "alerta@caixabank.com"),
            credentials_path=env.get("GOOGLE_CREDENTIALS_PATH", "config/credentials.json"),
            token_path=env.get("GOOGLE_TOKEN_PATH", "config/token_alex.json"),
            db_path=env.get("DB_PATH", "config/openbankflow.db"),
        )
