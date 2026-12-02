"""Environment-backed configuration loader for AfterDark."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# Load .env from project root without overwriting already-exported env vars
load_dotenv(dotenv_path=ENV_FILE, override=False)


def _get_env_str(key: str, default: str = "") -> str:
    value = os.getenv(key)
    if value is None:
        return default
    return value.strip()


def _get_env_int(key: str, default: int = 0) -> int:
    raw = _get_env_str(key, "")
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class BotConfig:
    bot_token: str
    api_id: int
    api_hash: str
    chat_id: int
    bot_username: str = "yourafterdark_bot"
    session_string: Optional[str] = None
    cookie_file: str = "config/cookies/twitter_cookies.txt"
    twitter_cookies: Optional[str] = None
    ffmpeg_path: Optional[str] = None
    web_app_url: str = "http://localhost:5000"
    neon_database_url: Optional[str] = None
    uploadthing_token: Optional[str] = None
    uploadthing_app_id: Optional[str] = None
    notify_usernames: str = ""

    @classmethod
    def load(cls) -> "BotConfig":
        """Load configuration from environment variables (populated via .env)."""
        bot_token = _get_env_str("BOT_TOKEN")
        api_id = _get_env_int("API_ID", 0)
        api_hash = _get_env_str("API_HASH")
        chat_id = _get_env_int("CHAT_ID", 0)

        missing = []
        if not bot_token:
            missing.append("BOT_TOKEN")
        if not api_id:
            missing.append("API_ID")
        if not api_hash:
            missing.append("API_HASH")

        if missing:
            print(f"CRITICAL ERROR: Missing configuration for: {', '.join(missing)}")
            print("Please configure these values in .env (see .env.example).")
            sys.exit(1)

        twa_port = _get_env_str("TWA_PORT", "5000") or "5000"
        default_web_url = f"http://localhost:{twa_port}"

        return cls(
            bot_token=bot_token,
            api_id=api_id,
            api_hash=api_hash,
            chat_id=chat_id,
            bot_username=_get_env_str("BOT_USERNAME", "yourafterdark_bot") or "yourafterdark_bot",
            session_string=_get_env_str("SESSION_STRING") or None,
            cookie_file=_get_env_str("COOKIE_FILE", "config/cookies/twitter_cookies.txt") or "config/cookies/twitter_cookies.txt",
            twitter_cookies=_get_env_str("TWITTER_COOKIES") or None,
            ffmpeg_path=_get_env_str("FFMPEG_PATH") or None,
            web_app_url=_get_env_str("WEB_APP_URL", default_web_url) or default_web_url,
            neon_database_url=_get_env_str("NEON_DATABASE_URL") or None,
            uploadthing_token=_get_env_str("UPLOADTHING_TOKEN") or None,
            uploadthing_app_id=_get_env_str("UPLOADTHING_APP_ID") or None,
            notify_usernames=_get_env_str("NOTIFY_USERNAMES", ""),
        )


# Singleton configuration instance
config_instance = BotConfig.load()
