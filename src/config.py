import os
from dataclasses import dataclass, field


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    imap_user: str
    imap_password: str = field(repr=False)  # never printed in logs
    imap_host: str
    imap_folder: str
    bank_sender: str
    db_path: str

    @classmethod
    def from_env(cls, env=None):
        """Build the settings from environment variables, failing early if any is missing."""
        env = os.environ if env is None else env
        missing = [name for name in ("IMAP_USER", "IMAP_PASSWORD") if not env.get(name)]
        if missing:
            raise ConfigError(f"Missing required environment variables: {', '.join(missing)}")
        return cls(
            imap_user=env["IMAP_USER"],
            # Google shows app passwords in groups separated by spaces.
            imap_password=env["IMAP_PASSWORD"].replace(" ", ""),
            imap_host=env.get("IMAP_HOST", "imap.gmail.com"),
            imap_folder=env.get("IMAP_FOLDER", "INBOX"),
            bank_sender=env.get("BANK_SENDER", "alerta@caixabank.com"),
            db_path=env.get("DB_PATH", "config/openbankflow.db"),
        )
