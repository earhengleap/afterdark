"""Public application settings resolved from environment configuration."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .config_loader import PROJECT_ROOT, config_instance

# Default gallery auth mode to user session if not explicitly configured in .env
os.environ.setdefault("TELEGRAM_GALLERY_AUTH", "user")

# ==================== BOT CONFIGURATION ====================
BOT_TOKEN = config_instance.bot_token
API_ID = config_instance.api_id
API_HASH = config_instance.api_hash
CHAT_ID = config_instance.chat_id
SESSION_STRING = config_instance.session_string
BOT_USERNAME = config_instance.bot_username
WEB_APP_URL = config_instance.web_app_url

# ==================== EXTERNAL SERVICES ====================
NEON_DATABASE_URL = config_instance.neon_database_url
UPLOADTHING_TOKEN = config_instance.uploadthing_token
UPLOADTHING_APP_ID = config_instance.uploadthing_app_id

# ==================== BOT METADATA ====================
BOT_VERSION = "1.1.0"
BOT_NAME = "AfterDark"
VERSION_DATE = "February 2026"

CHANGELOG = {
    "1.1.0": [
        "Premium UI upgrade with dashboard layout",
        "Bulk Content Hub for advanced link processing",
        "Social community integration",
        "Performance optimizations for bulk downloads",
    ],
    "1.0.1": [
        "Enhanced logging system",
        "Robust configuration validation",
        "Graceful shutdown handling",
        "Improved error tracking",
    ],
    "1.0.0": [
        "Initial release",
        "Single video download support",
        "Bulk video download (multiple URLs)",
        "Bulk upload to Telegram groups",
        "Video selection interface with pagination",
        "Upload progress tracking with ETA",
        "Download statistics",
        "Dynamic log sync with video folder",
        "Auto file size detection",
    ],
}

# ==================== COOKIE CONFIGURATION ====================
def _resolve_cookie_file() -> str:
    if config_instance.twitter_cookies:
        tmp_cookies_file = tempfile.NamedTemporaryFile(delete=False, mode="w", suffix=".txt", encoding="utf-8")
        tmp_cookies_file.write(config_instance.twitter_cookies)
        tmp_cookies_file.close()
        return tmp_cookies_file.name

    cookie_path = Path(config_instance.cookie_file)
    if not cookie_path.is_absolute():
        cookie_path = PROJECT_ROOT / cookie_path
    return str(cookie_path)


COOKIE_FILE = _resolve_cookie_file()

# ==================== FFMPEG CONFIGURATION ====================
def _resolve_ffmpeg_path() -> str:
    """
    Resolve the ffmpeg binary path.
    Priority:
      1. FFMPEG_PATH from .env / environment
      2. 'ffmpeg' on system PATH
      3. Windows default install location
    """
    if config_instance.ffmpeg_path:
        return config_instance.ffmpeg_path

    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path

    return r"C:\ffmpeg\bin\ffmpeg.exe"


FFMPEG_PATH = _resolve_ffmpeg_path()
