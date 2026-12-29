"""All settings come from environment variables. Secrets never have defaults."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"), repr=False)
    chat_model: str = field(default_factory=lambda: _env("CHAT_MODEL", "gemini-helium"))
    chat_thinking: str = field(default_factory=lambda: _env("CHAT_THINKING", "low"))
    small_model: str = field(default_factory=lambda: _env("SMALL_MODEL", "gemini-3.5-flash-lite"))
    database_url: str = field(
        default_factory=lambda: _env("DATABASE_URL", f"sqlite:///{(ROOT / 'local.db').as_posix()}"), repr=False)
    admin_username: str = field(default_factory=lambda: _env("ADMIN_USERNAME", "admin").lower())
    admin_password: str = field(default_factory=lambda: _env("ADMIN_PASSWORD"), repr=False)
    secure_cookies: bool = field(default_factory=lambda: _env("SECURE_COOKIES", "false").lower() == "true")
    # Cost guards: a public demo link must not be able to run up a bill.
    daily_budget_usd: float = field(default_factory=lambda: float(_env("DAILY_BUDGET_USD", "2")))
    messages_per_minute: int = field(default_factory=lambda: int(_env("MESSAGES_PER_MINUTE", "10")))
    messages_per_day: int = field(default_factory=lambda: int(_env("MESSAGES_PER_DAY", "150")))
    max_message_chars: int = 2000
    max_resume_bytes: int = 5 * 1024 * 1024


settings = Settings()
