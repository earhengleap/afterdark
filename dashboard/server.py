#!/usr/bin/env python3
"""
Telegram Mini App Gallery Server.

- Pulls media (videos/images) from configured Telegram group (CHAT_ID)
- Serves a Telegram Web App (Mini App) frontend
- Supports auth modes for history access:
  - bot  : bot token session (cannot read full history; limited)
  - user : user session (recommended for history)
  - auto : prefer user session if available, otherwise bot
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager, suppress
import base64
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl
import urllib.request

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import URL
from starlette.responses import RedirectResponse, Response
from pyrogram import Client
from pyrogram.errors import RPCError
try:
    from PIL import Image
except Exception:
    Image = None


class CachedStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 206):
            ext = path.lower().split(".")[-1] if "." in path else ""
            if ext in ("jpg", "jpeg", "png", "gif", "webp"):
                response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
            elif ext in ("mp4", "webm", "mov", "m4v", "mkv"):
                response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
                response.headers["Accept-Ranges"] = "bytes"
            elif ext in ("css", "js"):
                # Short cache for CSS/JS so tunnel users get fresh files
                response.headers["Cache-Control"] = "public, max-age=60, must-revalidate"
            else:
                response.headers["Cache-Control"] = "public, max-age=3600"
        return response

if os.name == "nt":
    # Selector loop is more stable than Proactor for high churn TCP closes on Windows.
    with suppress(Exception):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]

WEB_DIR = Path(__file__).resolve().parent
ROOT_DIR = WEB_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config.settings import API_HASH, API_ID, BOT_TOKEN, BOT_USERNAME, CHAT_ID, SESSION_STRING  # noqa: E402
from core.database import history_db  # noqa: E402
from core.cache import app_cache  # noqa: E402

try:  # noqa: E402
    from config.settings import FFMPEG_PATH as SETTINGS_FFMPEG_PATH
except Exception:  # noqa: E402
    SETTINGS_FFMPEG_PATH = ""

try:
    PORT = int(os.getenv("TWA_PORT", "5000").strip() or "5000")
except ValueError:
    PORT = 5000
DEFAULT_SYNC_LIMIT = None  # Sync ALL media by default
STRICT_TWA_VERIFY = os.getenv("TWA_VERIFY_STRICT", "0") == "1"
SYNC_TIMEOUT_SECONDS = max(10, int(os.getenv("TWA_SYNC_TIMEOUT_SECONDS", "90")))
DOWNLOAD_TIMEOUT_SECONDS = max(10, int(os.getenv("TWA_DOWNLOAD_TIMEOUT_SECONDS", "180")))
SERVICE_START_TIMEOUT_SECONDS = max(5, int(os.getenv("TWA_SERVICE_START_TIMEOUT_SECONDS", "20")))
try:
    SYNC_API_MAX_WAIT_SECONDS = max(3, int(os.getenv("TWA_SYNC_API_MAX_WAIT_SECONDS", "18").strip() or "18"))
except ValueError:
    SYNC_API_MAX_WAIT_SECONDS = 18
EAGER_DOWNLOAD_MEDIA = os.getenv("TWA_EAGER_DOWNLOAD_MEDIA", "0").strip() == "1"
CDN_ONLY_MODE = os.getenv("TWA_CDN_ONLY", "1").strip().lower() in {"1", "true", "yes", "on"}  # Default: ON

# Number of parallel MTProto media transmissions in Pyrofork.
# Keep default at 3 (Telegram's per-DC sweet spot that avoids upload.GetFile FloodWait!).
try:
    CDN_STREAM_CONCURRENCY = max(1, min(4, int(os.getenv("TWA_STREAM_CONCURRENCY", "3").strip() or "3")))
except ValueError:
    CDN_STREAM_CONCURRENCY = 3
CDN_CLEANUP = os.getenv("TWA_CDN_CLEANUP", "0").strip().lower() in {"1", "true", "yes", "on"}
EAGER_VIDEO_THUMBS = os.getenv("TWA_EAGER_VIDEO_THUMBS", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
EAGER_IMAGE_THUMBS = os.getenv("TWA_EAGER_IMAGE_THUMBS", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
PARALLEL_THUMB_DOWNLOADS = max(1, min(2, int(os.getenv("TWA_PARALLEL_THUMBS", "1").strip() or "1")))
LIVE_SYNC_ENABLED = os.getenv("TWA_LIVE_SYNC", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
try:
    LIVE_SYNC_SECONDS = max(1, int(os.getenv("TWA_LIVE_SYNC_SECONDS", "2").strip() or "2"))
except ValueError:
    LIVE_SYNC_SECONDS = 2
# Live sync — only scan the most recent N messages each cycle so it stays ultra-fast.
# New uploads from the bot appear at the top of history, so 25 is plenty.
try:
    LIVE_SYNC_LIMIT = max(10, int(os.getenv("TWA_LIVE_SYNC_LIMIT", "25").strip() or "25"))
except ValueError:
    LIVE_SYNC_LIMIT = 25
AI_TITLE_ENABLED = os.getenv("TWA_AI_TITLES", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
AI_TITLE_PROVIDER = os.getenv("TWA_AI_TITLE_PROVIDER", "ollama").strip().lower() or "ollama"
AI_TITLE_OLLAMA_URL = os.getenv("TWA_AI_OLLAMA_URL", "http://127.0.0.1:11434/api/generate").strip()
# Default to an uncensored lightweight local vision model that runs reliably on low resources.
AI_TITLE_MODEL = os.getenv("TWA_AI_MODEL", "huihui_ai/qwen2.5-vl-abliterated:3b").strip() or "huihui_ai/qwen2.5-vl-abliterated:3b"
_fallback_models_raw = os.getenv("TWA_AI_FALLBACK_MODELS", "").strip()
AI_TITLE_FALLBACK_MODELS: List[str] = []
_seen_models: set[str] = set()
for _candidate in [AI_TITLE_MODEL] + [x.strip() for x in _fallback_models_raw.split(",") if x.strip()]:
    if not _candidate or _candidate in _seen_models:
        continue
    _seen_models.add(_candidate)
    if _candidate != AI_TITLE_MODEL:
        AI_TITLE_FALLBACK_MODELS.append(_candidate)
del _seen_models, _fallback_models_raw, _candidate
AI_TITLE_STYLE = os.getenv("TWA_AI_TITLE_STYLE", "explicit").strip().lower() or "explicit"
if AI_TITLE_STYLE not in {"tasteful", "explicit"}:
    AI_TITLE_STYLE = "explicit"
AI_TITLE_TEXT_MODEL = os.getenv("TWA_AI_TEXT_MODEL", "dolphin-llama3:8b").strip() or "dolphin-llama3:8b"
_text_fallback_raw = os.getenv("TWA_AI_TEXT_FALLBACK_MODELS", "").strip()
AI_TITLE_TEXT_FALLBACK_MODELS: List[str] = []
_seen_text_models: set[str] = set()
for _candidate in [AI_TITLE_TEXT_MODEL] + [x.strip() for x in _text_fallback_raw.split(",") if x.strip()]:
    if not _candidate or _candidate in _seen_text_models:
        continue
    _seen_text_models.add(_candidate)
    if _candidate != AI_TITLE_TEXT_MODEL:
        AI_TITLE_TEXT_FALLBACK_MODELS.append(_candidate)
del _seen_text_models, _text_fallback_raw, _candidate
# Default safety fallback so misconfigured/missing text models still produce titles.
if not AI_TITLE_TEXT_FALLBACK_MODELS and AI_TITLE_TEXT_MODEL != "gemma3:4b":
    AI_TITLE_TEXT_FALLBACK_MODELS.append("gemma3:4b")
AI_TITLE_POLISH_ENABLED = (
    os.getenv("TWA_AI_POLISH_TITLES", "1" if AI_TITLE_STYLE == "explicit" else "0").strip().lower()
    not in {"0", "off", "false", "disabled", "no"}
)
# Default to missing-only so we don't keep rewriting existing titles automatically.
# When you want to improve older titles, manually call POST /api/ai-titles?mode=style or set TWA_AI_RETITLE_MODE=style temporarily.
AI_TITLE_RETITLE_MODE = os.getenv("TWA_AI_RETITLE_MODE", "missing").strip().lower() or "missing"
if AI_TITLE_RETITLE_MODE not in {"missing", "fallback", "style", "force"}:
    AI_TITLE_RETITLE_MODE = "missing"
try:
    AI_TITLE_TIMEOUT_SECONDS = max(20, int(os.getenv("TWA_AI_TIMEOUT_SECONDS", "120").strip() or "120"))
except ValueError:
    AI_TITLE_TIMEOUT_SECONDS = 120
try:
    _per_item_raw = int(os.getenv("TWA_AI_PER_ITEM_TIMEOUT_SECONDS", "0").strip() or "0")
    # 0 disables extra per-item timeout; we still rely on AI_TITLE_TIMEOUT_SECONDS for the HTTP request.
    AI_TITLE_PER_ITEM_TIMEOUT_SECONDS = 0 if _per_item_raw <= 0 else max(8, _per_item_raw)
except ValueError:
    AI_TITLE_PER_ITEM_TIMEOUT_SECONDS = 0
try:
    AI_TITLE_BATCH_SIZE_MAX = max(1, int(os.getenv("TWA_AI_BATCH_SIZE_MAX", "25").strip() or "25"))
except ValueError:
    AI_TITLE_BATCH_SIZE_MAX = 25
# Keep this bounded so a misconfig doesn't accidentally hang the server.
AI_TITLE_BATCH_SIZE_MAX = max(1, min(AI_TITLE_BATCH_SIZE_MAX, 5000))
try:
    AI_TITLE_BATCH_SIZE = max(1, min(int(os.getenv("TWA_AI_BATCH_SIZE", "5").strip() or "5"), AI_TITLE_BATCH_SIZE_MAX))
except ValueError:
    AI_TITLE_BATCH_SIZE = 5
try:
    # 0 means scan full cached index (backfill titles for older media).
    _scan_raw = int(os.getenv("TWA_AI_RECENT_SCAN_LIMIT", "0").strip() or "0")
    AI_TITLE_RECENT_SCAN_LIMIT = 0 if _scan_raw <= 0 else _scan_raw
except ValueError:
    AI_TITLE_RECENT_SCAN_LIMIT = 0
try:
    AI_TITLE_POLL_SECONDS = max(5, int(os.getenv("TWA_AI_POLL_SECONDS", "8").strip() or "8"))
except ValueError:
    AI_TITLE_POLL_SECONDS = 8
try:
    AI_TITLE_FAILURE_COOLDOWN_SECONDS = max(5, int(os.getenv("TWA_AI_FAILURE_COOLDOWN_SECONDS", "45").strip() or "45"))
except ValueError:
    AI_TITLE_FAILURE_COOLDOWN_SECONDS = 45
try:
    AI_TITLE_API_MAX_WAIT_SECONDS = max(5, int(os.getenv("TWA_AI_API_MAX_WAIT_SECONDS", "25").strip() or "25"))
except ValueError:
    AI_TITLE_API_MAX_WAIT_SECONDS = 25
try:
    AI_TITLE_MAX_IMAGE_SIDE = max(320, int(os.getenv("TWA_AI_MAX_IMAGE_SIDE", "896").strip() or "896"))
except ValueError:
    AI_TITLE_MAX_IMAGE_SIDE = 896
try:
    AI_TITLE_IMAGE_QUALITY = max(40, min(int(os.getenv("TWA_AI_IMAGE_QUALITY", "80").strip() or "80"), 95))
except ValueError:
    AI_TITLE_IMAGE_QUALITY = 80
AI_TITLE_IMAGE_PRIORITY = os.getenv("TWA_AI_IMAGE_PRIORITY", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
try:
    AI_TITLE_QUEUE_MAX = max(100, int(os.getenv("TWA_AI_QUEUE_MAX", "1200").strip() or "1200"))
except ValueError:
    AI_TITLE_QUEUE_MAX = 1200
SESSION_LOCK_RECOVERY_ENABLED = os.getenv("TWA_SESSION_LOCK_RECOVERY", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}
SESSION_CLONE_CLEANUP = os.getenv("TWA_SESSION_CLONE_CLEANUP", "1").strip().lower() not in {"0", "off", "false", "disabled", "no"}

GALLERY_AUTH_MODE = os.getenv("TELEGRAM_GALLERY_AUTH", "auto").strip().lower()
if GALLERY_AUTH_MODE not in {"auto", "bot", "user"}:
    GALLERY_AUTH_MODE = "auto"
VISITORS_PAGE_PASSWORD = os.getenv("TWA_VISITORS_PAGE_PASSWORD", "afterdark").strip() or "afterdark"

GALLERY_USER_SESSION = os.getenv("TELEGRAM_GALLERY_SESSION", "twa_user")
NO_LIMIT_TOKENS = {"", "all", "none", "nolimit", "no-limit", "0", "-1", "inf", "infinite"}

# Suppress verbose Pyrogram rate limit messages
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logging.getLogger("pyrogram.session.session").setLevel(logging.WARNING)
# Suppress "socket.send() raised exception" from harmless disconnections
logging.getLogger("pyrogram.connection.connection").setLevel(logging.ERROR)
try:
    from core.logger import SuppressStdoutSpam
    if not isinstance(sys.stdout, SuppressStdoutSpam):
        sys.stdout = SuppressStdoutSpam(sys.stdout)
except Exception:
    pass

logger = logging.getLogger("twa.gallery")


def parse_limit_value(raw: str | int | None, default: Optional[int] = None) -> Optional[int]:
    if raw is None:
        return default

    if isinstance(raw, int):
        return None if raw <= 0 else raw

    text = str(raw).strip().lower()
    if text in NO_LIMIT_TOKENS:
        return None

    value = int(text)
    return None if value <= 0 else value


def apply_limit(items: List[Dict[str, Any]], limit: Optional[int]) -> List[Dict[str, Any]]:
    if limit is None:
        return items
    return items[:limit]

# In-memory store for async AI chat tasks (tunnel-friendly polling)
# {task_id: {"status": "pending"|"done"|"error", "reply": str, "model": str, "error": str}}
_chat_tasks: Dict[str, Dict[str, Any]] = {}


def latest_message_id(items: List[Dict[str, Any]]) -> int:
    if not items:
        return 0
    try:
        return int(items[0].get("message_id", 0))
    except (TypeError, ValueError, AttributeError):
        return 0


DEFAULT_MEDIA_TITLE_RE = re.compile(r"^(video|image|media)(?:\s*(?:#\s*)?\d+)?$", flags=re.IGNORECASE)


def is_default_media_title(value: str) -> bool:
    title = " ".join(str(value or "").strip().split())
    if not title:
        return False
    return bool(DEFAULT_MEDIA_TITLE_RE.fullmatch(title))


def count_ai_titled_items(items: List[Dict[str, Any]]) -> int:
    return sum(
        1
        for item in items
        if (
            str(item.get("ai_title", "")).strip()
            and not is_default_media_title(str(item.get("ai_title", "")))
        )
    )

def compute_gallery_stats(items: List[Dict[str, Any]]) -> Dict[str, int]:
    total = len(items)
    videos = 0
    images = 0
    total_bytes = 0
    for item in items:
        if str(item.get("media_kind", "")) == "video":
            videos += 1
        else:
            images += 1
        try:
            total_bytes += int(item.get("size") or 0)
        except (TypeError, ValueError):
            pass
    return {"total": total, "videos": videos, "images": images, "bytes": total_bytes}


class TelegramMiniAppAuth:
    @staticmethod
    def _build_data_check_string(init_data: str) -> Tuple[str, str]:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", "")
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        return data_check_string, received_hash

    @staticmethod
    def verify(init_data: str, bot_token: str) -> bool:
        if not init_data:
            return False

        data_check_string, received_hash = TelegramMiniAppAuth._build_data_check_string(init_data)
        if not received_hash:
            return False

        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(calculated_hash, received_hash)

    @staticmethod
    def extract_payload(init_data: str) -> Dict[str, Any]:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        payload: Dict[str, Any] = {
            "query_id": pairs.get("query_id"),
            "auth_date": pairs.get("auth_date"),
            "start_param": pairs.get("start_param"),
            "chat_type": pairs.get("chat_type"),
            "chat_instance": pairs.get("chat_instance"),
        }

        for key in ("user", "chat", "receiver"):
            raw = pairs.get(key)
            if raw:
                try:
                    payload[key] = json.loads(raw)
                except ValueError:
                    payload[key] = None
            else:
                payload[key] = None

        return payload


class TelegramGalleryService:
    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.index_path = self.cache_dir / "media_index.json"
        self.last_sync_at: Optional[str] = None
        self.last_sync_limit = 0
        self.last_sync_full = False
        self.media_index: List[Dict[str, Any]] = []
        self.last_sync_error: Optional[str] = None
        self._lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._ai_title_lock = asyncio.Lock()
        self._thumb_locks: Dict[int, asyncio.Lock] = {}
        self._dl_locks: Dict[str, asyncio.Lock] = {}
        self._dl_locks_lock = asyncio.Lock()
        self._started = False
        self._last_ai_failure_at = 0.0
        self._ai_queue: deque[int] = deque()
        self._ai_queue_ids: set[int] = set()
        self._ai_progress: Dict[int, Dict[str, Any]] = {}
        self._background_sync_task: Optional[asyncio.Task] = None
        self._ollama_models_cached_at = 0.0
        self._ollama_models_cache: set[str] = set()
        self._base_session_name = GALLERY_USER_SESSION
        self._active_session_name = GALLERY_USER_SESSION
        self._session_clone_name: Optional[str] = None
        self._media_by_id: Dict[int, Dict[str, Any]] = {}
        self._cached_stats: Optional[Dict[str, int]] = None
        self._cached_ai_count: Optional[int] = None
        self._message_obj_cache: OrderedDict[int, Tuple[float, Any]] = OrderedDict()
        self._msg_inflight: Dict[int, asyncio.Future] = {}
        self._hot_chunk_cache: OrderedDict[Tuple[int, int], bytes] = OrderedDict()
        self._sse_subscribers: set[asyncio.Queue] = set()
        self._active_streams: int = 0
        self._last_user_media_at: float = 0.0

        self.session_mode = self._resolve_session_mode()
        if self.session_mode == "user":
            self._active_session_name = GALLERY_USER_SESSION
        else:
            self._active_session_name = "web_gallery_session"
        self.client = self._build_client(self.session_mode, session_name=self._active_session_name)
        self.ffmpeg_bin = self._resolve_ffmpeg_bin()
        # Load cached index immediately so the Mini App can render even if Telegram auth/start is slow.
        self._load_index()

    @staticmethod
    def _resolve_ffmpeg_bin() -> Optional[str]:
        override = os.getenv("TWA_FFMPEG_BIN", "").strip()
        if override:
            override_path = Path(override)
            if override_path.exists():
                return str(override_path)
            found_override = shutil.which(override)
            if found_override:
                return found_override

        configured = str(SETTINGS_FFMPEG_PATH or "").strip()
        if configured and Path(configured).exists():
            return configured

        return shutil.which("ffmpeg")

    def _resolve_session_mode(self) -> str:
        if GALLERY_AUTH_MODE in {"bot", "user"}:
            return GALLERY_AUTH_MODE

        if SESSION_STRING:
            return "user"
        user_session_path = self.cache_dir / f"{GALLERY_USER_SESSION}.session"
        if user_session_path.exists():
            return "user"

        return "bot"

    def _build_client(self, mode: str, session_name: Optional[str] = None) -> Client:
        if mode == "user":
            resolved_name = session_name or GALLERY_USER_SESSION
            return Client(
                name=resolved_name,
                api_id=API_ID,
                api_hash=API_HASH,
                session_string=SESSION_STRING if SESSION_STRING else None,
                in_memory=bool(SESSION_STRING), # Only in-memory if we have a string
                workdir=str(self.cache_dir),
                max_concurrent_transmissions=CDN_STREAM_CONCURRENCY,
            )

        resolved_name = session_name or "web_gallery_session"
        return Client(
            name=resolved_name,
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            # Bot sessions do not need to persist on disk; keeping them in-memory avoids sqlite locks
            # when multiple TWA backends are accidentally started.
            in_memory=True,
            workdir=str(self.cache_dir),
            max_concurrent_transmissions=CDN_STREAM_CONCURRENCY,
        )

    @staticmethod
    def _is_session_locked_error(exc: Exception) -> bool:
        return "database is locked" in str(exc).lower()

    def _session_file_path(self, session_name: str, suffix: str = ".session") -> Path:
        return self.cache_dir / f"{session_name}{suffix}"

    def _clone_locked_user_session(self) -> Optional[str]:
        source_name = self._base_session_name
        source_main = self._session_file_path(source_name, ".session")
        if not source_main.exists():
            return None

        clone_name = f"{source_name}_clone_{os.getpid()}_{int(time.time())}"
        artifacts = (".session", ".session-journal", ".session-wal", ".session-shm")

        copied: List[Path] = []
        try:
            for suffix in artifacts:
                src = self._session_file_path(source_name, suffix)
                dst = self._session_file_path(clone_name, suffix)
                if not src.exists():
                    continue
                shutil.copy2(src, dst)
                copied.append(dst)
        except OSError:
            for path in copied:
                with suppress(OSError):
                    path.unlink(missing_ok=True)
            return None

        clone_main = self._session_file_path(clone_name, ".session")
        if not clone_main.exists():
            return None

        return clone_name

    def _cleanup_session_artifacts(self, session_name: str) -> None:
        artifacts = (".session", ".session-journal", ".session-wal", ".session-shm")
        for suffix in artifacts:
            path = self._session_file_path(session_name, suffix)
            with suppress(OSError):
                path.unlink(missing_ok=True)

    def _enqueue_ai_title(self, message_id: int) -> None:
        if message_id <= 0:
            return
        if message_id in self._ai_queue_ids:
            return

        self._ai_queue.append(message_id)
        self._ai_queue_ids.add(message_id)
        self._ai_progress[message_id] = {
            "stage": "queued",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        }

        while len(self._ai_queue) > AI_TITLE_QUEUE_MAX:
            dropped = self._ai_queue.popleft()
            self._ai_queue_ids.discard(dropped)
            self._ai_progress[dropped] = {
                "stage": "dropped",
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "error": "Queue limit exceeded",
            }

    def _set_ai_progress(self, message_id: int, stage: str, error: Optional[str] = None) -> None:
        if message_id <= 0:
            return
        self._ai_progress[message_id] = {
            "stage": stage,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "error": error,
        }

    async def _media_cleanup_loop(self) -> None:
        """Background task to delete media cache files older than 48 hours to save disk space."""
        while self._started:
            try:
                # 48 hours = 172800 seconds
                cutoff = time.time() - 172800
                deleted_count = 0
                for file_path in self.cache_dir.iterdir():
                    if file_path.is_file() and not file_path.name.endswith('.json') and not file_path.name.endswith('.session') and not file_path.name.endswith('-journal') and not file_path.name.endswith('-wal') and not file_path.name.endswith('-shm'):
                        try:
                            # Verify timestamp
                            if file_path.stat().st_mtime < cutoff:
                                file_path.unlink(missing_ok=True)
                                deleted_count += 1
                        except OSError:
                            pass
                if deleted_count > 0:
                    logger.info(f"[CACHE CLEANUP] Deleted {deleted_count} stale media files.")
            except Exception as e:
                logger.warning(f"[CACHE CLEANUP] Error during cleanup cycle: {e}")
            
            # Wait 12 hours before next check
            await asyncio.sleep(43200)

    async def start(self) -> None:
        async with self._start_lock:
            if self._started and getattr(self.client, "is_connected", False):
                return
            if getattr(self.client, "is_connected", False):
                self._started = True
                return
            if self._started:
                with suppress(Exception):
                    await self.client.stop()
                self._started = False

            try:
                await self.client.start()
            except Exception as exc:
                if not (SESSION_LOCK_RECOVERY_ENABLED and self._is_session_locked_error(exc)):
                    raise

                if self.session_mode == "user":
                    clone_name = self._clone_locked_user_session()
                    if clone_name:
                        fallback_client = self._build_client("user", session_name=clone_name)
                        await fallback_client.start()
                        self.client = fallback_client
                        self._active_session_name = clone_name
                        self._session_clone_name = clone_name
                        logger.warning(
                            "Recovered from locked user session '%s' by using cloned session '%s'.",
                            self._base_session_name,
                            clone_name,
                        )
                        self.last_sync_error = (
                            f"Session lock detected on '{self._base_session_name}'. "
                            f"Recovered using cloned session '{clone_name}'."
                        )
                    else:
                        # Windows can deny copying a locked sqlite session file. In that case, degrade gracefully:
                        # fall back to bot auth so the Mini App still loads from cache/recent media.
                        fallback_name = f"web_gallery_fallback_{os.getpid()}_{int(time.time())}"
                        fallback_client = self._build_client("bot", session_name=fallback_name)
                        await fallback_client.start()
                        self.client = fallback_client
                        self.session_mode = "bot"
                        self._active_session_name = fallback_name
                        self._session_clone_name = None
                        logger.warning(
                            "User session '%s' is locked and clone could not be created; falling back to bot session '%s'.",
                            self._base_session_name,
                            fallback_name,
                        )
                        self.last_sync_error = (
                            f"Session lock detected on '{self._base_session_name}' and clone failed. "
                            "Fell back to bot auth (history may be limited)."
                        )
                else:
                    # Bot auth should be in-memory (no sqlite), but handle any lock edge-cases anyway.
                    previous_name = self._active_session_name
                    fallback_name = f"web_gallery_inmem_{os.getpid()}_{int(time.time())}"
                    fallback_client = self._build_client("bot", session_name=fallback_name)
                    await fallback_client.start()
                    self.client = fallback_client
                    self.session_mode = "bot"
                    self._active_session_name = fallback_name
                    self._session_clone_name = None
                    logger.warning(
                        "Bot session '%s' reported locked; recovered using in-memory session '%s'.",
                        previous_name,
                        fallback_name,
                    )
                    self.last_sync_error = (
                        "Session lock detected for bot auth. Recovered using in-memory bot session."
                    )

            self._started = True
            
            # Start background cache eviction
            asyncio.create_task(self._media_cleanup_loop())
            
            self._load_index()

            # Register realtime message handler for instant media detection
            try:
                self._register_realtime_handler()
                logger.info("[REALTIME] Message handler registered successfully")
            except Exception as e:
                logger.warning(f"[REALTIME] Could not register handler (non-fatal): {e}")

    async def stop(self) -> None:
        if self._started:
            await self.client.stop()
            self._started = False
        if self._session_clone_name and SESSION_CLONE_CLEANUP:
            self._cleanup_session_artifacts(self._session_clone_name)
            self._session_clone_name = None

    def _register_realtime_handler(self) -> None:
        """Register a Pyrogram handler that fires instantly when new media arrives in the source group."""
        from pyrogram import filters
        from pyrogram.handlers import MessageHandler

    async def process_realtime_message(self, chat_id: int, message_id: int) -> None:
        """Process a specific message from Telegram and add it to the index immediately."""
        try:
            if not self._started:
                await self.start()

            mid = int(message_id)
            if mid in self._media_by_id:
                return

            message = await self.client.get_messages(chat_id, mid)
            if not message:
                logger.warning(f"[REALTIME] Could not fetch message {mid} from chat {chat_id}")
                return

            self.cache_message_obj(mid, message)

            media_tuple = self._extract_media(message)
            if not media_tuple:
                logger.debug(f"[REALTIME] No media extracted from message {mid}")
                return

            media_kind, media_obj, mime_type, ext = media_tuple

            if mid in self._media_by_id:
                return

            local_name = f"{mid}_{media_kind}{ext}"

            msg_date = message.date
            if msg_date and msg_date.tzinfo is None:
                msg_date = msg_date.replace(tzinfo=timezone.utc)
            effective_dt = (msg_date or datetime.now(timezone.utc)).astimezone(timezone.utc)

            item_url = f"/api/file/{mid}"
            cdn_url: Optional[str] = ""

            # Build proper thumb URL immediately
            thumb_unavailable = False
            if media_kind == "image":
                cached_img_thumb = self._image_thumb_path(mid)
                thumb_url = f"/media/{cached_img_thumb.name}" if cached_img_thumb.exists() else f"/api/thumb/{mid}/image"
            else:
                cached_vid_thumb = self._thumb_url_if_cached(mid)
                if cached_vid_thumb:
                    thumb_url = cached_vid_thumb
                elif self._pick_best_thumb(media_obj):
                    thumb_url = f"/api/thumb/{mid}"
                else:
                    thumb_url = "/assets/video-placeholder.svg"

            media_size = int(getattr(media_obj, "file_size", None) or 0)

            new_item: Dict[str, Any] = {
                "message_id": mid,
                "media_kind": media_kind,
                "file_type": media_kind,
                "mime_type": mime_type or "",
                "file_name": local_name,
                "url": item_url,
                "cdn_url": cdn_url or "",
                "thumb_url": thumb_url,
                "thumb_unavailable": thumb_unavailable,
                "size": media_size,
                "file_size": media_size,
                "date": effective_dt.isoformat(),
                "timestamp": int(effective_dt.timestamp()),
                "caption": str(message.caption or "").strip(),
                "is_cached": False,
                "ai_title": "",
                "ai_description": "",
                "duration": getattr(media_obj, "duration", None) or 0,
                "width": getattr(media_obj, "width", None) or 0,
                "height": getattr(media_obj, "height", None) or 0,
            }
            self._ensure_item_ai_fields(new_item)

            # Add to index immediately so /api/media, /api/file, and /api/thumb resolve in 0ms
            self.media_index.insert(0, new_item)
            self.last_sync_at = datetime.now(timezone.utc).isoformat()
            self._rebuild_indices()
            await app_cache.clear()
            self.notify_subscribers({
                "type": "new_media",
                "message_id": mid,
                "total": len(self.media_index),
                "latest_message_id": mid,
            })
            logger.info(f"[REALTIME] New {media_kind} indexed instantly: message_id={mid}")

            # Queue AI title generation
            self._enqueue_ai_title(mid)

            # Warm thumbnail immediately so static /media/*.jpg is ready
            try:
                if media_kind == "video":
                    thumb = await self._ensure_video_thumb(message, media_obj, mid)
                    if thumb and thumb.exists():
                        new_item["thumb_url"] = f"/media/{thumb.name}"
                elif media_kind == "image":
                    thumb = await self._ensure_image_thumb(message, media_obj, mid)
                    if thumb and thumb.exists():
                        new_item["thumb_url"] = f"/media/{thumb.name}"
            except Exception as e:
                logger.debug(f"[REALTIME] Thumb error for {mid}: {e}")

            await app_cache.clear()
            self._schedule_save_index()
            self.notify_subscribers({
                "type": "thumb_ready",
                "message_id": mid,
                "thumb_url": new_item.get("thumb_url", ""),
                "total": len(self.media_index),
            })

        except Exception as e:
            logger.warning(f"[REALTIME] Error processing realtime message {message_id}: {e}")

    def _register_realtime_handler(self) -> None:
        """
        [DISABLED] Direct on_message handler in the dashboard process.
        Delegated to the Main Bot to avoid session update conflicts.
        The Main Bot calls /api/internal/notify when new media is seen.
        """
        pass
        # logger.info("[REALTIME] Listening for new media updates...")
        # self.client.add_handler(MessageHandler(_on_new_media, media_filter))

    def _load_index(self) -> None:
        if not self.index_path.exists():
            self._load_index_from_cache_files()
            return
        try:
            payload = json.loads(self.index_path.read_text(encoding="utf-8"))
            self.media_index = payload.get("items", [])
            self.last_sync_at = payload.get("synced_at")
            raw_limit = payload.get("limit", 0)
            self.last_sync_limit = int(raw_limit) if raw_limit is not None else 0
            self.last_sync_full = bool(payload.get("full_sync", False))
            self.last_sync_error = payload.get("last_error")
        except (ValueError, OSError):
            self.media_index = []
            self._load_index_from_cache_files()
        else:
            # Scrub any previously-stored unsafe titles and ensure AI fields exist.
            normalized = False
            for entry in self.media_index:
                if self._ensure_item_ai_fields(entry):
                    normalized = True
            self._scrub_blocked_ai_titles()
            if normalized:
                self._save_index()
            else:
                self._rebuild_indices()

    def _rebuild_indices(self) -> None:
        self._media_by_id = {int(x["message_id"]): x for x in self.media_index if "message_id" in x}
        self._cached_stats = None
        self._cached_ai_count = None

    def get_media_by_id(self, message_id: int) -> Optional[Dict[str, Any]]:
        if not self._media_by_id and self.media_index:
            self._rebuild_indices()
        return self._media_by_id.get(int(message_id))

    def get_gallery_stats(self) -> Dict[str, int]:
        if self._cached_stats is None:
            self._cached_stats = compute_gallery_stats(self.media_index)
        return self._cached_stats

    def get_ai_titled_count(self) -> int:
        if self._cached_ai_count is None:
            self._cached_ai_count = count_ai_titled_items(self.media_index)
        return self._cached_ai_count

    def cache_message_obj(self, message_id: int, msg: Any) -> None:
        if not msg or getattr(msg, "empty", False):
            return
        mid = int(message_id)
        self._message_obj_cache[mid] = (time.monotonic(), msg)
        self._message_obj_cache.move_to_end(mid)
        while len(self._message_obj_cache) > 2500:
            self._message_obj_cache.popitem(last=False)

    def _get_warm_message(self, message_id: int) -> Any:
        mid = int(message_id)
        cached = self._message_obj_cache.get(mid)
        if cached:
            ts, msg = cached
            if time.monotonic() - ts < 2700:  # 45 minutes TTL
                self._message_obj_cache.move_to_end(mid)
                return msg
            self._message_obj_cache.pop(mid, None)
        return None

    async def get_cached_message(self, message_id: int) -> Any:
        mid = int(message_id)
        warm = self._get_warm_message(mid)
        if warm is not None:
            return warm

        inflight = self._msg_inflight.get(mid)
        if inflight is not None:
            return await asyncio.shield(inflight)

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._msg_inflight[mid] = fut
        try:
            msg = await self.client.get_messages(CHAT_ID, mid)
            if msg and not getattr(msg, "empty", False):
                self.cache_message_obj(mid, msg)
                fut.set_result(msg)
                return msg
            fut.set_result(None)
            return None
        except Exception as e:
            logger.warning(f"[MSG-CACHE] Failed to get message {mid}: {e}")
            fut.set_result(None)
            return None
        finally:
            self._msg_inflight.pop(mid, None)

    def get_hot_chunk(self, message_id: int, block_index: int) -> Optional[bytes]:
        key = (int(message_id), int(block_index))
        data = self._hot_chunk_cache.get(key)
        if data is not None:
            self._hot_chunk_cache.move_to_end(key)
        return data

    def put_hot_chunk(self, message_id: int, block_index: int, data: bytes) -> None:
        if not data:
            return
        key = (int(message_id), int(block_index))
        self._hot_chunk_cache[key] = data
        self._hot_chunk_cache.move_to_end(key)
        while len(self._hot_chunk_cache) > 48:
            self._hot_chunk_cache.popitem(last=False)

    def is_user_streaming(self) -> bool:
        return self._active_streams > 0 or (time.monotonic() - self._last_user_media_at) < 4.0

    def notify_subscribers(self, event: Dict[str, Any]) -> None:
        if not self._sse_subscribers:
            return
        dead: List[asyncio.Queue] = []
        for q in list(self._sse_subscribers):
            try:
                if q.full():
                    with suppress(asyncio.QueueEmpty):
                        q.get_nowait()
                q.put_nowait(event)
            except Exception:
                dead.append(q)
        for q in dead:
            self._sse_subscribers.discard(q)

    async def ensure_cached_in_background(self, message_id: int) -> None:
        item = self.get_media_by_id(message_id)
        if not item:
            return
        file_name = str(item.get("file_name", "")) or f"{message_id}_video.mp4"
        local_path = self.cache_dir / file_name
        if local_path.exists():
            item["is_cached"] = True
            return

        dl_lock = await self._get_dl_lock(file_name)
        if dl_lock.locked():
            return

        async with dl_lock:
            if local_path.exists():
                item["is_cached"] = True
                return
            try:
                message = await self.get_cached_message(message_id)
                if not message:
                    return
                part_path = self.cache_dir / f"{file_name}.part"
                downloaded = await asyncio.wait_for(
                    self.client.download_media(message, file_name=str(part_path)),
                    timeout=DOWNLOAD_TIMEOUT_SECONDS,
                )
                if downloaded and Path(downloaded).exists():
                    Path(downloaded).replace(local_path)
                    item["is_cached"] = True
                    item["url"] = f"/media/{local_path.name}"
                    self._save_index()
                    logger.info(f"[CACHE] Cached video {message_id} to disk ({local_path.name})")
            except Exception as e:
                logger.debug(f"[CACHE] Background download failed for {message_id}: {e}")
                with suppress(Exception):
                    part_path = self.cache_dir / f"{file_name}.part"
                    if part_path.exists():
                        part_path.unlink()

    def _load_index_from_cache_files(self) -> None:
        # Fallback index path for fast UI boot when no JSON index exists yet.
        # Files are named like "<message_id>_video.mp4" or "<message_id>_image.jpg".
        file_pattern = re.compile(r"^(?P<message_id>\d+)_(?P<kind>video|image)\.[^.]+$")
        items: List[Dict[str, Any]] = []

        for local_path in self.cache_dir.iterdir():
            if not local_path.is_file():
                continue

            match = file_pattern.match(local_path.name)
            if not match:
                continue

            try:
                stat = local_path.stat()
                message_id = int(match.group("message_id"))
                media_kind = match.group("kind")
                guessed_mime, _ = mimetypes.guess_type(local_path.name)
                mime_type = guessed_mime or ("video/mp4" if media_kind == "video" else "image/jpeg")
                modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
            except OSError:
                continue

            items.append(
                {
                    "message_id": message_id,
                    "media_kind": media_kind,
                    "file_name": local_path.name,
                    "url": f"/media/{local_path.name}",
                    "thumb_url": (
                        f"/media/{self._resolve_video_thumb_path(message_id).name}"
                        if (media_kind == "video" and self._resolve_video_thumb_path(message_id).exists())
                        else (
                            f"/media/{self._image_thumb_file_name(message_id)}"
                            if (media_kind == "image" and self._image_thumb_path(message_id).exists())
                            else (f"/media/{local_path.name}" if media_kind == "image" else f"/assets/video-placeholder.svg")
                        )
                    ),
                    "mime_type": mime_type,
                    "size": int(stat.st_size),
                    "is_cached": True,
                    "width": None,
                    "height": None,
                    "duration": None,
                    "caption": "",
                    "ai_title": "",
                    "ai_description": "",
                    "date": modified_at,
                }
            )

        if not items:
            return

        items.sort(key=lambda item: item["message_id"], reverse=True)
        self.media_index = items
        self.last_sync_limit = len(items)
        self.last_sync_full = False
        self.last_sync_at = datetime.now(timezone.utc).isoformat()
        self.last_sync_error = None
        self._save_index()

    async def fetch_cdn_urls_for_all(self) -> None:
        """Fetch CDN URLs for all existing items that don't have them (for CDN mode)."""
        if not CDN_ONLY_MODE:
            return
            
        items_needing_urls = []
        for item in self.media_index:
            msg_id = int(item.get("message_id", 0))
            url = item.get("url", "")
            cdn_url = item.get("cdn_url", "")
            
            # Skip if already has CDN URL
            if cdn_url and cdn_url.startswith("https://"):
                continue
            # Skip if URL is already a direct CDN URL
            if url and url.startswith("https://"):
                continue
                
            items_needing_urls.append(item)
        
        if not items_needing_urls:
            logger.info("[CDN] All items already have CDN URLs")
            return
            
        logger.info(f"[CDN] Fetching CDN URLs for {len(items_needing_urls)} items...")
        
        # Process in batches to avoid rate limits
        batch_size = 50
        for i in range(0, len(items_needing_urls), batch_size):
            batch = items_needing_urls[i:i+batch_size]
            logger.info(f"[CDN] Processing batch {i//batch_size + 1}/{(len(items_needing_urls) + batch_size - 1)//batch_size}")
            
            for item in batch:
                msg_id = int(item.get("message_id", 0))
                media_kind = item.get("media_kind", "")
                
                try:
                    message = await self.client.get_messages(CHAT_ID, msg_id)
                    if message:
                        cdn_url = await self._get_telegram_cdn_url(message, media_kind)
                        if cdn_url:
                            item["cdn_url"] = cdn_url
                            item["url"] = cdn_url
                            logger.debug(f"[CDN] Got URL for {msg_id}")
                except Exception as e:
                    logger.warning(f"[CDN] Failed to get CDN for {msg_id}: {e}")
                
                # Rate limit
                await asyncio.sleep(0.1)
            
            # Save progress
            self._save_index()
            # Rate limit between batches
            await asyncio.sleep(1)
        
        logger.info(f"[CDN] Completed fetching CDN URLs for {len(items_needing_urls)} items")

    def _get_thumb_lock(self, message_id: int) -> asyncio.Lock:
        if not hasattr(self, "_thumb_locks"):
            self._thumb_locks: Dict[int, asyncio.Lock] = {}
        lock = self._thumb_locks.get(message_id)
        if lock is None:
            lock = asyncio.Lock()
            self._thumb_locks[message_id] = lock
            if len(self._thumb_locks) > 500:
                for k in list(self._thumb_locks.keys())[:100]:
                    if not self._thumb_locks[k].locked():
                        self._thumb_locks.pop(k, None)
        return lock

    def _get_thumb_sem(self) -> asyncio.Semaphore:
        if not hasattr(self, "_thumb_sem"):
            self._thumb_sem = asyncio.Semaphore(12)
        return self._thumb_sem

    def _schedule_save_index(self) -> None:
        """Debounce index writes onto a background thread so requests never stall on disk I/O."""
        self._rebuild_indices()
        if getattr(self, "_save_task", None) and not self._save_task.done():
            return

        async def _debounced_write():
            await asyncio.sleep(1.5)
            payload = {
                "synced_at": self.last_sync_at,
                "limit": self.last_sync_limit,
                "full_sync": self.last_sync_full,
                "items": list(self.media_index),
                "last_error": self.last_sync_error,
                "session_mode": self.session_mode,
            }
            data_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            await asyncio.to_thread(self.index_path.write_text, data_str, "utf-8")

        try:
            self._save_task = asyncio.create_task(_debounced_write())
        except RuntimeError:
            self._save_index()

    def _save_index(self) -> None:
        self._rebuild_indices()
        payload = {
            "synced_at": self.last_sync_at,
            "limit": self.last_sync_limit,
            "full_sync": self.last_sync_full,
            "items": self.media_index,
            "last_error": self.last_sync_error,
            "session_mode": self.session_mode,
        }
        self.index_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    def _scrub_blocked_ai_titles(self) -> None:
        if not self.media_index:
            return

        changed = False
        for entry in self.media_index:
            title = str(entry.get("ai_title", "")).strip()
            description = str(entry.get("ai_description", "")).strip()
            if not title and not description:
                continue

            # Old placeholders ("Video #123") should never be treated as final AI output.
            if title and is_default_media_title(title):
                entry["ai_title"] = ""
                entry["ai_title_style"] = ""
                entry["ai_title_model"] = ""
                entry["ai_title_generated_at"] = None
                entry["ai_title_is_fallback"] = False
                try:
                    msg_id = int(entry.get("message_id", 0))
                except (TypeError, ValueError):
                    msg_id = 0
                if msg_id > 0:
                    self._enqueue_ai_title(msg_id)
                changed = True
                # Continue to blocked-term checks for description.
                title = ""

            blocked = False
            if title and self._contains_blocked_title_terms(title):
                blocked = True
            if description and self._contains_blocked_title_terms(description):
                blocked = True

            if not blocked:
                continue

            # Remove unsafe AI fields and re-enqueue for re-analysis.
            entry["ai_title"] = ""
            entry["ai_description"] = ""
            entry["ai_title_style"] = ""
            entry["ai_title_model"] = ""
            entry["ai_title_generated_at"] = None
            entry["ai_title_is_fallback"] = False
            entry["ai_description_model"] = ""
            entry["ai_description_generated_at"] = None
            try:
                msg_id = int(entry.get("message_id", 0))
            except (TypeError, ValueError):
                msg_id = 0
            if msg_id > 0:
                self._enqueue_ai_title(msg_id)
            changed = True

        if changed:
            self._save_index()

    def _merge_partial_items(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        existing_by_id = {int(x.get("message_id", 0)): x for x in self.media_index}
        incoming_by_id = {int(x.get("message_id", 0)): x for x in items}

        merged_map: Dict[int, Dict[str, Any]] = {}
        for msg_id, old_item in existing_by_id.items():
            if msg_id in incoming_by_id:
                merged_item = {**old_item, **incoming_by_id[msg_id]}
                incoming_title = str(merged_item.get("ai_title", "")).strip()
                if incoming_title and (
                    self._contains_blocked_title_terms(incoming_title)
                    or is_default_media_title(incoming_title)
                ):
                    merged_item["ai_title"] = ""
                    merged_item["ai_title_style"] = ""
                    merged_item["ai_title_model"] = ""
                    merged_item["ai_title_generated_at"] = None
                    merged_item["ai_title_is_fallback"] = False

                incoming_description = str(merged_item.get("ai_description", "")).strip()
                if incoming_description and self._contains_blocked_title_terms(incoming_description):
                    merged_item["ai_description"] = ""
                    merged_item["ai_description_model"] = ""
                    merged_item["ai_description_generated_at"] = None

                if not str(merged_item.get("ai_title", "")).strip():
                    old_ai_title = str(old_item.get("ai_title", "")).strip()
                    if (
                        old_ai_title
                        and not self._contains_blocked_title_terms(old_ai_title)
                        and not is_default_media_title(old_ai_title)
                    ):
                        merged_item["ai_title"] = old_ai_title

                if not str(merged_item.get("ai_description", "")).strip():
                    old_ai_desc = str(old_item.get("ai_description", "")).strip()
                    if old_ai_desc and not self._contains_blocked_title_terms(old_ai_desc):
                        merged_item["ai_description"] = old_ai_desc
                merged_map[msg_id] = merged_item
            else:
                merged_map[msg_id] = old_item

        for msg_id, new_item in incoming_by_id.items():
            if msg_id not in merged_map:
                merged_map[msg_id] = new_item

        merged = list(merged_map.values())
        merged.sort(key=lambda item: int(item.get("message_id", 0)), reverse=True)
        return merged

    @staticmethod
    def _thumb_file_name(message_id: int) -> str:
        return f"{message_id}_video_thumb.jpg"

    @staticmethod
    def _legacy_thumb_file_name(message_id: int) -> str:
        return f"{message_id}_thumb.jpg"

    def _thumb_path(self, message_id: int) -> Path:
        return self.cache_dir / self._thumb_file_name(message_id)

    def _legacy_thumb_path(self, message_id: int) -> Path:
        return self.cache_dir / self._legacy_thumb_file_name(message_id)

    def _resolve_video_thumb_path(self, message_id: int) -> Path:
        """Return existing thumb path (new preferred), migrating legacy name when possible."""
        primary = self._thumb_path(message_id)
        if primary.exists():
            return primary

        legacy = self._legacy_thumb_path(message_id)
        if legacy.exists():
            try:
                legacy.replace(primary)
                return primary
            except OSError:
                return legacy
        return primary

    @staticmethod
    def _image_thumb_file_name(message_id: int) -> str:
        return f"{message_id}_image_thumb.jpg"

    def _image_thumb_path(self, message_id: int) -> Path:
        return self.cache_dir / self._image_thumb_file_name(message_id)

    def _thumb_url_if_cached(self, message_id: int) -> Optional[str]:
        thumb_path = self._resolve_video_thumb_path(message_id)
        if thumb_path.exists():
            return f"/media/{thumb_path.name}"
        return None

    @staticmethod
    def _pick_best_thumb(media_obj: Any) -> Optional[Any]:
        thumbs = getattr(media_obj, "thumbs", None)
        if not thumbs:
            return None
        if isinstance(thumbs, list):
            return thumbs[-1] if thumbs else None
        return thumbs

    async def _ensure_video_thumb(self, message: Any, media_obj: Any, message_id: int) -> Optional[Path]:
        thumb_path = self._thumb_path(message_id)
        if thumb_path.exists():
            return thumb_path

        thumb_obj = self._pick_best_thumb(media_obj)
        if not thumb_obj:
            return None

        try:
            downloaded = await asyncio.wait_for(
                self.client.download_media(thumb_obj, file_name=str(thumb_path)),
                timeout=min(30, DOWNLOAD_TIMEOUT_SECONDS),
            )
        except Exception:
            return None

        if not downloaded:
            return None

        downloaded_path = Path(downloaded)
        if downloaded_path != thumb_path and downloaded_path.exists():
            try:
                downloaded_path.replace(thumb_path)
            except OSError:
                return downloaded_path
        
        await self._optimize_thumbnail(thumb_path if thumb_path.exists() else downloaded_path)
        return thumb_path if thumb_path.exists() else downloaded_path

    async def _optimize_thumbnail(self, thumb_path: Path) -> None:
        if not thumb_path or not thumb_path.exists():
            return
        if Image is None:
            return
        try:
            with Image.open(thumb_path) as img:
                # Normalize into a consistent JPEG thumbnail and write atomically.
                if img.mode != "RGB":
                    img = img.convert("RGB")

                max_size = 512
                resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
                img.thumbnail((max_size, max_size), resample)

                output = io.BytesIO()
                img.save(output, format="JPEG", quality=82, optimize=True, progressive=True)
                output.seek(0)

                tmp_path = thumb_path.with_suffix(thumb_path.suffix + ".tmp")
                tmp_path.write_bytes(output.getvalue())
                tmp_path.replace(thumb_path)
        except Exception:
            pass

    async def _generate_video_thumb_ffmpeg(self, video_path: Path, thumb_path: Path, message_id: int) -> Optional[Path]:
        """Generate video thumbnail using ffmpeg as fallback when no embedded thumb exists."""
        if not video_path.exists():
            logger.warning(f"[THUMB] Video file not found for ffmpeg: {video_path}")
            return None
        
        # Check file is valid (not temp, not empty)
        if video_path.name.endswith(".temp") or video_path.stat().st_size < 1000:
            logger.warning(f"[THUMB] Video file is incomplete/temp: {video_path}")
            return None
        
        if not self.ffmpeg_bin:
            logger.warning(f"[THUMB] ffmpeg not available for video {message_id}")
            return None
        
        try:
            # Try with seeking first
            cmd = [
                self.ffmpeg_bin,
                "-y",
                "-i", str(video_path),
                "-ss", "00:00:01",
                "-vframes", "1",
                "-vf", "scale=400:400:force_original_aspect_ratio=decrease,pad=400:400:(ow-iw)/2:(oh-ih)/2:black",
                "-q:v", "2",
                str(thumb_path),
            ]
            
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), 
                timeout=30
            )
            
            # If first attempt failed, try without seeking
            if process.returncode != 0 or not thumb_path.exists():
                cmd_no_seek = [
                    self.ffmpeg_bin,
                    "-y",
                    "-i", str(video_path),
                    "-vframes", "1",
                    "-vf", "scale=400:400:force_original_aspect_ratio=decrease",
                    "-q:v", "2",
                    str(thumb_path),
                ]
                process2 = await asyncio.create_subprocess_exec(
                    *cmd_no_seek,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await asyncio.wait_for(process2.communicate(), timeout=30)
            
            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                logger.info(f"[THUMB] Generated ffmpeg thumb for video {message_id}")
                await self._optimize_thumbnail(thumb_path)
                return thumb_path
            else:
                logger.warning(f"[THUMB] ffmpeg failed for video {message_id}")
                return None
        except asyncio.TimeoutError:
            logger.warning(f"[THUMB] ffmpeg timeout for video {message_id}")
            return None
        except Exception as e:
            logger.warning(f"[THUMB] ffmpeg error for video {message_id}: {e}")
            return None

    def _find_video_file(self, message_id: int) -> Optional[Path]:
        """Find any video file in cache for this message_id (any extension, ignoring temp files)."""
        # Try common video extensions
        extensions = [".mp4", ".mov", ".avi", ".mkv", ".webm"]
        for ext in extensions:
            video_path = self.cache_dir / f"{message_id}_video{ext}"
            if video_path.exists():
                # Make sure it's not a temp file
                if not video_path.name.endswith(".temp") and video_path.stat().st_size > 1000:
                    return video_path
        
        # Also try pattern matching for any file starting with message_id_video (but not temp)
        try:
            for f in self.cache_dir.iterdir():
                if f.is_file() and f.name.startswith(f"{message_id}_video") and not f.name.endswith(".temp"):
                    if f.stat().st_size > 1000:  # Make sure file is complete (at least 1KB)
                        return f
        except Exception:
            pass
        
        return None

    async def _get_video_thumb_with_ffmpeg_fallback(self, message: Any, message_id: int) -> Optional[Path]:
        """Get video thumbnail - tries embedded thumb first, then falls back to ffmpeg."""
        thumb_path = self._resolve_video_thumb_path(message_id)
        if thumb_path.exists():
            return thumb_path
        thumb_path = self._thumb_path(message_id)
        
        media_tuple = self._extract_media(message)
        if not media_tuple:
            # Try to find cached video file
            cached_video = self._find_video_file(message_id)
            if cached_video:
                return await self._generate_video_thumb_ffmpeg(cached_video, thumb_path, message_id)
            return None
        
        media_kind, media_obj, _, ext = media_tuple
        
        # Try embedded thumbnail first
        thumb_obj = self._pick_best_thumb(media_obj)
        if thumb_obj:
            try:
                downloaded = await asyncio.wait_for(
                    self.client.download_media(thumb_obj, file_name=str(thumb_path)),
                    timeout=min(30, DOWNLOAD_TIMEOUT_SECONDS),
                )
                if downloaded and Path(downloaded).exists():
                    await self._optimize_thumbnail(thumb_path if thumb_path.exists() else Path(downloaded))
                    if thumb_path.exists():
                        return thumb_path
            except Exception as e:
                logger.debug(f"[THUMB] No embedded thumb for video {message_id}: {e}")
        
        # Try to find cached video file first
        cached_video = self._find_video_file(message_id)
        if cached_video:
            result = await self._generate_video_thumb_ffmpeg(cached_video, thumb_path, message_id)
            if result:
                return result

        # In CDN mode, do not download the full video just for a thumbnail
        if CDN_ONLY_MODE:
            logger.debug(f"[THUMB] Skipping full video download for thumbnail {message_id} in CDN mode")
            return None
        
        # Download video if not cached
        try:
            video_name = f"{message_id}_video{ext}"
            video_path = self.cache_dir / video_name
            downloaded = await asyncio.wait_for(
                self.client.download_media(message, file_name=str(video_path)),
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            )
            if downloaded:
                video_path = Path(downloaded)
        except asyncio.TimeoutError:
            logger.warning(f"[THUMB] Timed out downloading video {message_id} for thumbnail generation")
            return None
        except Exception as e:
            logger.warning(f"[THUMB] Failed to download video {message_id}: {e}")
            return None
        
        if video_path.exists():
            return await self._generate_video_thumb_ffmpeg(video_path, thumb_path, message_id)
        
        return None

    def _find_image_file(self, message_id: int) -> Optional[Path]:
        """Find any image file in cache for this message_id (any extension)."""
        extensions = [".jpg", ".jpeg", ".png", ".gif", ".webp"]
        for ext in extensions:
            img_path = self.cache_dir / f"{message_id}_image{ext}"
            if img_path.exists():
                return img_path
        
        # Also try pattern matching for any file starting with message_id_image
        for f in self.cache_dir.iterdir():
            if f.is_file() and f.name.startswith(f"{message_id}_image"):
                return f
        
        return None

    async def _download_thumbs_parallel(self, items: List[Dict[str, Any]], messages_map: Dict[int, Any]) -> None:
        logger.info(f"[THUMB] Starting parallel thumbnail download for {len(items)} items")
        
        # Deduplicate items by message_id to avoid duplicate downloads
        seen_ids: set[int] = set()
        unique_items: List[Dict[str, Any]] = []
        for item in items:
            msg_id = int(item.get("message_id", 0))
            if msg_id and msg_id not in seen_ids:
                seen_ids.add(msg_id)
                unique_items.append(item)
        items = unique_items
        
        async def download_single_thumb(item: Dict[str, Any]) -> bool:
            message_id = int(item.get("message_id", 0))
            media_kind = str(item.get("media_kind", ""))
            
            # Get or create per-item lock to prevent concurrent downloads of same item
            if message_id not in self._thumb_locks:
                self._thumb_locks[message_id] = asyncio.Lock()
            item_lock = self._thumb_locks[message_id]
            
            async with item_lock:
                # Check again after acquiring lock - another task might have just finished
                if media_kind == "video":
                    thumb_path = self._resolve_video_thumb_path(message_id)
                    if thumb_path.exists():
                        return True
                elif media_kind == "image":
                    thumb_path = self._image_thumb_path(message_id)
                    if thumb_path.exists():
                        return True
                
                message = messages_map.get(message_id)
                
                try:
                    if media_kind == "video":
                        # Try to get from message if available
                        if message:
                            downloaded_thumb = await self._get_video_thumb_with_ffmpeg_fallback(message, message_id)
                            if downloaded_thumb and downloaded_thumb.exists():
                                for idx, i in enumerate(self.media_index):
                                    if int(i.get("message_id", 0)) == message_id:
                                        self.media_index[idx]["thumb_url"] = f"/media/{downloaded_thumb.name}"
                                        self.media_index[idx]["thumb_unavailable"] = False
                                        break
                                return True
                        
                        # Try to find cached video file
                        cached_video = self._find_video_file(message_id)
                        if cached_video:
                            downloaded_thumb = await self._generate_video_thumb_ffmpeg(cached_video, thumb_path, message_id)
                            if downloaded_thumb and downloaded_thumb.exists():
                                target = self.get_media_by_id(message_id)
                                if target:
                                    target["thumb_url"] = f"/media/{downloaded_thumb.name}"
                                    target["thumb_unavailable"] = False
                                return True

                        target = self.get_media_by_id(message_id)
                        if target:
                            target["thumb_url"] = "/assets/video-placeholder.svg"
                            target["thumb_unavailable"] = True
                        if CDN_ONLY_MODE:
                            logger.info(f"[THUMB] Video thumb unavailable in CDN mode for {message_id} (using placeholder)")
                        else:
                            logger.warning(f"[THUMB] Could not generate thumb for video {message_id}")
                        
                    elif media_kind == "image":
                        thumb_path = self._image_thumb_path(message_id)
                        
                        # First try to find cached original image
                        cached_image = self._find_image_file(message_id)
                        if cached_image and cached_image.exists():
                            try:
                                import shutil
                                try:
                                    shutil.copy2(cached_image, thumb_path)
                                except Exception:
                                    pass
                                if thumb_path.exists():
                                    await self._optimize_thumbnail(thumb_path)
                                    for idx, i in enumerate(self.media_index):
                                        if int(i.get("message_id", 0)) == message_id:
                                            self.media_index[idx]["thumb_url"] = f"/media/{thumb_path.name}"
                                            break
                                    return True
                            except Exception as e:
                                logger.warning(f"[THUMB] Failed to optimize cached image {message_id}: {e}")
                        
                        # Download from Telegram if not cached
                        if message:
                            media_tuple = self._extract_media(message)
                            if media_tuple:
                                _, media_obj, _, _ = media_tuple
                                try:
                                    await self.client.download_media(media_obj, file_name=str(thumb_path))
                                    await self._optimize_thumbnail(thumb_path)
                                    if thumb_path.exists() and thumb_path.stat().st_size > 0:
                                        target = self.get_media_by_id(message_id)
                                        if target:
                                            target["thumb_url"] = f"/media/{thumb_path.name}"
                                            target["thumb_unavailable"] = False
                                        return True
                                except Exception as e:
                                    logger.warning(f"[THUMB] Failed to download image thumb {message_id}: {e}")
                        # Mark corrupt/missing image thumb as unavailable so worker never infinite-loops on it
                        target = self.get_media_by_id(message_id)
                        if target:
                            target["thumb_url"] = "/assets/video-placeholder.svg"
                            target["thumb_unavailable"] = True
                except Exception as e:
                    logger.warning(f"[THUMB] Error processing thumb for {message_id}: {e}")
                return False

        semaphore = asyncio.Semaphore(PARALLEL_THUMB_DOWNLOADS)
        
        async def limited_download(item: Dict[str, Any]) -> Optional[bool]:
            async with semaphore:
                while self.is_user_streaming():
                    await asyncio.sleep(1.0)
                res = await download_single_thumb(item)
                await asyncio.sleep(0.2)
                return res
        
        tasks = [limited_download(item) for item in items]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        self._schedule_save_index()
        if any(r is True for r in results):
            await app_cache.clear()
            self.notify_subscribers({"type": "thumbs_batch_ready", "total": len(self.media_index)})
        logger.info(f"[THUMB] Parallel thumbnail download completed")

    def _ai_generation_ready(self) -> bool:
        if not AI_TITLE_ENABLED:
            return False
        if AI_TITLE_PROVIDER != "ollama":
            return False
        if not AI_TITLE_OLLAMA_URL:
            return False
        if self._last_ai_failure_at and (time.time() - self._last_ai_failure_at) < AI_TITLE_FAILURE_COOLDOWN_SECONDS:
            return False
        return True

    def _mark_ai_failure(self) -> None:
        self._last_ai_failure_at = time.time()

    def _clear_ai_failure(self) -> None:
        self._last_ai_failure_at = 0.0

    @staticmethod
    def _sanitize_ai_title(value: str) -> str:
        cleaned = " ".join((value or "").replace("\r", " ").replace("\n", " ").split()).strip()
        if not cleaned:
            return ""
        if cleaned.startswith("\"") and cleaned.endswith("\"") and len(cleaned) > 1:
            cleaned = cleaned[1:-1].strip()
        cleaned = cleaned[:100].strip(" .,:;!?-_")
        return cleaned

    @staticmethod
    def _clamp_title_words(value: str, min_words: int = 3, max_words: int = 12) -> str:
        words = str(value or "").split()
        if len(words) < min_words:
            return ""
        if len(words) > max_words:
            return " ".join(words[:max_words])
        return " ".join(words)

    @staticmethod
    def _sanitize_ai_vision_text(value: str, max_chars: int = 800) -> str:
        """Looser sanitizer for vision captions (do not truncate to 100 chars)."""
        cleaned = " ".join((value or "").replace("\r", " ").replace("\n", " ").split()).strip()
        if not cleaned:
            return ""
        if cleaned.startswith("\"") and cleaned.endswith("\"") and len(cleaned) > 1:
            cleaned = cleaned[1:-1].strip()
        if max_chars > 0 and len(cleaned) > max_chars:
            cleaned = cleaned[:max_chars].rstrip()
        return cleaned.strip()

    @staticmethod
    def _sanitize_ai_description(value: str, max_chars: int = 900) -> str:
        cleaned = " ".join((value or "").replace("\r", " ").replace("\n", " ").split()).strip()
        if not cleaned:
            return ""
        if cleaned.startswith("\"") and cleaned.endswith("\"") and len(cleaned) > 1:
            cleaned = cleaned[1:-1].strip()
        if max_chars > 0 and len(cleaned) > max_chars:
            cleaned = cleaned[:max_chars].rstrip()
        return cleaned.strip()

    def _generate_title_from_description(self, description: str, message_id: int) -> Optional[str]:
        """Generate a title from an image description using the text model."""
        if not description:
            return None

        if AI_TITLE_STYLE == "explicit":
            # Generate extremely explicit porn-style title
            title_prompt = (
                f"Analyze this visual description and create a short, 100% raw, uncensored adult tube title.\n"
                f"Visual content: {description}\n\n"
                f"RULES:\n"
                f"- Use raw, direct adult words: fuck, sex, porn, boob, tits, ass, pussy, dick, cock, anal, oral, cum, suck, lick, wet, hard, milf, slut, whore, nude, naked, masturbation, nipple, balls, facial, creampie, gangbang, threesome, 69, deepthroat, hardcore, bj, hj, booty, thighs, missionary, doggy, cowgirl, tongue, spit, precum, squirt, gspot, dp, double penetration, orgy, bukkake, footjob, handjob, titjob, pov, amateur, hd, 4k\n"
                f"- Title must be 5-12 words.\n"
                f"- Describe the exact visual look, position, and sexual act shown.\n"
                f"- NEVER censor, soften, or use euphemisms — use 100% raw explicit wording.\n"
                f"- Output ONLY the raw title, no quotes, no explanation. Start writing the title now:"
            )
        else:
            # Generate tasteful title
            title_prompt = (
                f"Create a short gallery title (4-8 words) for an image described as: {description}\n"
                f"Return ONLY the title, nothing else. Make it romantic and tasteful."
            )

        title = self._ollama_generate_text(
            model=AI_TITLE_TEXT_MODEL,
            prompt=title_prompt,
            timeout_seconds=90,
        )
        logger.debug(f"[DEBUG] Raw Text Model Output: {title}")
        if not title:
            return None

        title = self._sanitize_ai_title(title)
        title = self._clamp_title_words(title, min_words=3, max_words=12)
        return title if title else None

    def _generate_attractive_description(self, raw_visual: str, media_kind: str, message_id: int) -> Optional[str]:
        """Rewrite raw vision notes into a hot, realistic, enticing adult description using dolphin-llama3:8b."""
        if not raw_visual or AI_TITLE_STYLE != "explicit":
            return None

        kind_label = "video" if media_kind == "video" else "photo"
        prompt = (
            f"Turn these raw visual notes from an adult {kind_label} into a hot, realistic, seductive 2-sentence description "
            f"that sounds like real sexy dirty talk / creator caption on a premium adult site.\n\n"
            f"Visual notes: {raw_visual}\n\n"
            f"RULES:\n"
            f"- Sound natural, horny, teasing, and real — NEVER robotic like 'In this image there is...' or 'The frame shows...'.\n"
            f"- Use raw, unfiltered adult words (cock, pussy, tits, ass, cum, wet, hard, ride, suck, lick, fuck) matching what is actually seen.\n"
            f"- 2-3 punchy sentences max (under 45 words). No hashtags, no emojis, no quotes.\n"
            f"Output ONLY the sexy description:"
        )
        rewritten = self._ollama_generate_text(
            model=AI_TITLE_TEXT_MODEL,
            prompt=prompt,
            timeout_seconds=60,
            temperature=0.75,
            num_predict=140,
        )
        if not rewritten:
            return None
        cleaned = self._sanitize_ai_description(rewritten, max_chars=450)
        if not cleaned or len(cleaned) < 20 or self._looks_like_refusal_text(cleaned):
            return None
        if self._contains_blocked_title_terms(cleaned):
            return None
        return cleaned

    @staticmethod
    def _extract_json_object(value: str) -> Optional[Dict[str, Any]]:
        """Parse a JSON object from a model response, best-effort."""
        raw = (value or "").strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return None
        snippet = raw[start : end + 1]
        try:
            parsed = json.loads(snippet)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
        return None

    @staticmethod
    def _normalize_title_key(value: str) -> str:
        return " ".join(str(value or "").strip().lower().split())

    def _unique_title_variant(self, base_title: str, message_id: int) -> Optional[str]:
        """Ask the text model for an alternate phrasing when a title collides."""
        if not base_title:
            return None
        if not AI_TITLE_POLISH_ENABLED:
            return None
        if AI_TITLE_PROVIDER != "ollama" or not AI_TITLE_OLLAMA_URL:
            return None
        if AI_TITLE_STYLE != "explicit":
            return None

        prompt = (
            "Create a dirty porn title - lowercase only.\n"
            "Plain text only, 5-12 words, no emojis, no hashtags, no quotes, no caps.\n"
            "Make it DIFFERENT wording than the base title.\n"
            "Use dirty words: fuck, sex, porn, teen, boob, ass, pussy, dick, cock, tit, anal, oral, cum, suck, lick, wet, hard, milf, slut, whore, nude, naked, masturbation, nipple, balls, facial, creampie, gangbang, threesome, 69, deepthroat, hardcore, bj, hj, booty, thighs, missionary, doggy, cowgirl, tongue, spit, precum, squirt, gspot, dp, orgy, bukkake, footjob, handjob, titjob, pov, amateur, hd\n"
            "Make it like xnxx/xvideos/pornhub title - use at least 2-3 explicit words.\n"
            f"Unique seed: {int(message_id)}\n"
            f"Base title: {base_title}\n"
            "Return ONLY the dirty title in lowercase - no explanation."
        )

        result = self._ollama_generate_text_with_fallback(
            prompt=prompt,
            timeout_seconds=min(60, max(15, AI_TITLE_TIMEOUT_SECONDS)),
            models=[AI_TITLE_TEXT_MODEL] + list(AI_TITLE_TEXT_FALLBACK_MODELS),
        )
        if not result:
            return None
        candidate, _used_model = result
        candidate = self._clamp_title_words(candidate, min_words=3, max_words=10)
        if not candidate:
            return None
        if self._contains_blocked_title_terms(candidate):
            return None
        if not self._has_explicit_anatomy_signal(candidate):
            return None
        # Ensure we actually changed phrasing.
        if self._normalize_title_key(candidate) == self._normalize_title_key(base_title):
            return None
        return candidate

    def _ensure_unique_ai_title(self, title: str, message_id: int, used_keys: set[str]) -> str:
        if not title:
            return title

        base = self._sanitize_ai_title(title)
        base_key = self._normalize_title_key(base)
        if not base_key:
            return title
        if base_key not in used_keys:
            used_keys.add(base_key)
            return base

        # Title collided: ask the model for a different phrasing (preferred over hard-coded adjective arrays).
        rerolled = self._unique_title_variant(base, message_id=message_id)
        if rerolled:
            reroll_key = self._normalize_title_key(rerolled)
            if reroll_key and reroll_key not in used_keys:
                used_keys.add(reroll_key)
                return self._sanitize_ai_title(rerolled)

        # Last resort: add a stable "scene" marker with message id.
        words = base.split()
        suffix = ["Scene", str(int(message_id))]
        max_words = 10
        if len(words) + len(suffix) > max_words:
            words = words[: max(1, max_words - len(suffix))]
        candidate = self._sanitize_ai_title(" ".join([*words, *suffix]))
        key = self._normalize_title_key(candidate)
        if key and key not in used_keys:
            used_keys.add(key)
            return candidate

        return base

    @staticmethod
    def _has_explicit_signal(value: str) -> bool:
        if not value:
            return False
        lowered = f" {value.lower()} "
        tokens = (
            " nude ",
            " naked ",
            " sex ",
            " fuck ",
            " fucking ",
            " blowjob ",
            " oral ",
            " anal ",
            " pussy ",
            " dick ",
            " cock ",
            " tits ",
            " boobs ",
            " nipples ",
            " penetration ",
            " cum ",
            " orgasm ",
        )
        return any(tok in lowered for tok in tokens)

    @staticmethod
    def _has_explicit_anatomy_signal(value: str) -> bool:
        if not value:
            return False
        lowered = f" {value.lower()} "
        tokens = (
            " pussy ",
            " dick ",
            " cock ",
            " tits ",
            " boobs ",
            " nipples ",
        )
        return any(tok in lowered for tok in tokens)

    @staticmethod
    def _contains_blocked_title_terms(value: str) -> bool:
        if not value:
            return False
        lowered = f" {value.lower()} "

        # Safety guardrails: never allow titles that imply minors or non-consent
        always_blocked_terms = (
            " schoolgirl ",
            " school girl ",
            " schoolboy ",
            " school boy ",
            " student ",
            " underage ",
            " minor ",
            " child ",
            " kid ",
            " loli ",
            " shota ",
            " barely legal ",
            " young girl ",
            " young boy ",
            " rape ",
            " raped ",
            " raping ",
            " forced ",
            " non-consensual ",
            " nonconsensual ",
        )
        if any(term in lowered for term in always_blocked_terms):
            return True

        # Block explicit anatomy words unless user explicitly opts into explicit mode.
        tasteful_only_terms = (
            " penis ",
            " vagina ",
            " nipples ",
        )
        if AI_TITLE_STYLE == "tasteful" and any(term in lowered for term in tasteful_only_terms):
            return True

        # Block explicit age mentions (we never guess or label ages).
        if re.search(r"\b(1[0-7]|18|19|20|21)\b", lowered):
            return True

        return False

    @staticmethod
    def _fallback_ai_title(media_kind: str, seed: int = 0) -> str:
        if AI_TITLE_STYLE == "explicit":
            # Keep fallback titles porn-site style (adult-only) so the UI never shows bland placeholders.
            # Avoid the word "tease" (users reported it gets overused and feels generic).
            safe_seed = int(seed or 0)
            video_templates = (
                "dirty nude fucking with hard cock and pussy",
                "hot naked cock pumping wet pussy",
                "horny nude sex with cock and pussy",
                "hard cock pounding wet pussy",
                "naked fucking: cock and wet pussy",
                "raw nude sex: hard cock, wet pussy",
                "sloppy nude fucking with cock and pussy",
                "hot nude sex with tits and hard cock",
            )
            image_templates = (
                "nude tits and wet pussy close-up",
                "hot naked body, tits out, wet pussy",
                "horny nude babe showing tits and pussy",
                "naked tits, juicy pussy, horny pose",
                "dirty nude boobs and wet pussy shot",
                "nude body with tits and pussy on display",
                "wet pussy and tits, horny nude selfie",
                "hot naked tits and pussy closeup",
            )

            templates = video_templates if media_kind == "video" else image_templates
            idx = abs(safe_seed) % len(templates)
            return templates[idx]
        return "hot adult video moment" if media_kind == "video" else "hot adult moment"

    @staticmethod
    def _fallback_ai_description(media_kind: str, seed: int = 0) -> str:
        if AI_TITLE_STYLE == "explicit":
            safe_seed = int(seed or 0)
            video_templates = (
                "Explicit adult video scene with visible nudity and sexual activity.",
                "Adult clip showing explicit nude content and intense sexual action.",
                "Hardcore adult video moment with clear erotic visuals.",
                "NSFW video segment featuring explicit adult intimacy and nudity.",
            )
            image_templates = (
                "Explicit adult image showing full nudity and erotic pose.",
                "NSFW photo with visible nude body details and sexual tone.",
                "Adult still image featuring explicit nudity and intimate framing.",
                "Erotic nude photo with explicit adult visual content.",
            )
            templates = video_templates if media_kind == "video" else image_templates
            return templates[abs(safe_seed) % len(templates)]
        return (
            "Adult media content with explicit visual details."
            if media_kind == "video"
            else "Adult image content with explicit visual details."
        )

    @staticmethod
    def _is_fallback_ai_title(value: str) -> bool:
        title = (value or "").strip().lower()
        if not title:
            return False
        fallback_titles = {
            "hot adult video moment",
            "Hot adult video moment",
            "hot adult moment",
            "Hot adult moment",
            "Explicit adult video clip",
            "explicit adult video clip",
            "Explicit adult moment",
            "explicit adult moment",
            "hot nude cock and pussy tease",
            "Hot nude cock and pussy tease",
            "hot nude tits and pussy tease",
            "Hot nude tits and pussy tease",
        }
        return title in fallback_titles

    @staticmethod
    def _is_fallback_ai_description(value: str) -> bool:
        text = (value or "").strip().lower()
        if not text:
            return False
        known = {
            "explicit adult video scene with visible nudity and sexual activity.",
            "adult clip showing explicit nude content and intense sexual action.",
            "hardcore adult video moment with clear erotic visuals.",
            "nsfw video segment featuring explicit adult intimacy and nudity.",
            "explicit adult image showing full nudity and erotic pose.",
            "nsfw photo with visible nude body details and sexual tone.",
            "adult still image featuring explicit nudity and intimate framing.",
            "erotic nude photo with explicit adult visual content.",
            "adult media content with explicit visual details.",
            "adult image content with explicit visual details.",
            "no description available for this media.",
            "no description available",
        }
        return text in known

    def _ensure_item_ai_fields(self, entry: Dict[str, Any]) -> bool:
        """Guarantee non-empty ai_title + ai_description for every media item."""
        changed = False
        media_kind = str(entry.get("media_kind", "video") or "video")
        message_id = int(entry.get("message_id", 0) or 0)

        title = str(entry.get("ai_title", "")).strip()
        description = str(entry.get("ai_description", "")).strip()

        if (
            not title
            or is_default_media_title(title)
            or self._contains_blocked_title_terms(title)
            or self._is_fallback_ai_title(title)
        ):
            title = self._fallback_ai_title(media_kind, seed=message_id)
            entry["ai_title"] = title
            entry["ai_title_model"] = "fallback"
            entry["ai_title_is_fallback"] = True
            entry["ai_title_generated_at"] = datetime.now(timezone.utc).isoformat()
            changed = True

        if (
            not description
            or self._contains_blocked_title_terms(description)
            or self._is_fallback_ai_description(description)
        ):
            description = self._fallback_ai_description(media_kind, seed=message_id)
            entry["ai_description"] = description
            entry["ai_description_model"] = "fallback"
            entry["ai_description_generated_at"] = datetime.now(timezone.utc).isoformat()
            changed = True

        return changed

    @staticmethod
    def _ai_title_needs_generation(entry: Dict[str, Any], mode: str) -> bool:
        """Return True if this entry should be (re)analyzed according to retitle mode."""
        current_title = str(entry.get("ai_title", "")).strip()
        current_description = str(entry.get("ai_description", "")).strip()
        if current_title and is_default_media_title(current_title):
            return True
        if not current_title:
            return True
        if not current_description:
            return True
        # If a previously-generated title contains blocked terms, always retitle.
        if TelegramGalleryService._contains_blocked_title_terms(current_title):
            return True
        if TelegramGalleryService._contains_blocked_title_terms(current_description):
            return True

        mode_norm = (mode or "missing").strip().lower() or "missing"
        if mode_norm == "missing":
            return False
        if mode_norm == "force":
            return True
        if mode_norm == "fallback":
            if bool(entry.get("ai_title_is_fallback")):
                return True
            if TelegramGalleryService._is_fallback_ai_title(current_title):
                return True
            return TelegramGalleryService._is_fallback_ai_description(current_description)
        if mode_norm == "style":
            prev_style = str(entry.get("ai_title_style", "")).strip().lower()
            # Treat missing metadata as eligible for re-title when mode=style.
            if not prev_style or prev_style != AI_TITLE_STYLE:
                return True
            # If user wants porn-site style explicit titles, "tease" ends up massively overused and generic.
            # Consider it eligible for re-title so older titles can be refreshed into more dynamic wording.
            if AI_TITLE_STYLE == "explicit" and re.search(r"\bteas(e|ing)\b", current_title.lower()):
                return True
            # In explicit mode, re-title older "romantic/neutral" outputs so porn keywords appear.
            if AI_TITLE_STYLE == "explicit" and not TelegramGalleryService._has_explicit_anatomy_signal(current_title):
                return True
            if bool(entry.get("ai_title_is_fallback")):
                return True
            return TelegramGalleryService._is_fallback_ai_title(current_title)

        return False

    @staticmethod
    def _prepare_ai_image_bytes(image_path: Path) -> Optional[bytes]:
        try:
            original = image_path.read_bytes()
        except OSError:
            return None

        if not original:
            return None
        if Image is None:
            return original

        try:
            with Image.open(io.BytesIO(original)) as image:
                # Normalize to RGB jpeg and downscale large media for faster vision inference.
                image = image.convert("RGB")
                width, height = image.size
                longest_side = max(width, height)
                if longest_side > AI_TITLE_MAX_IMAGE_SIDE:
                    scale = AI_TITLE_MAX_IMAGE_SIDE / float(longest_side)
                    resized = (
                        max(1, int(width * scale)),
                        max(1, int(height * scale)),
                    )
                    image = image.resize(resized, Image.Resampling.LANCZOS)

                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=AI_TITLE_IMAGE_QUALITY, optimize=True)
                optimized = buffer.getvalue()
                if optimized:
                    return optimized
        except Exception:
            return original

        return original

    @staticmethod
    def _clamp_title_words(title: str, min_words: int = 3, max_words: int = 10) -> str:
        words = (title or "").split()
        if not words:
            return ""
        if len(words) > max_words:
            words = words[:max_words]
        if len(words) < min_words:
            return ""
        return " ".join(words).strip()

    @staticmethod
    def _compress_vision_text(value: str, max_chars: int = 360) -> str:
        text = " ".join((value or "").split()).strip()
        if not text:
            return ""
        if max_chars <= 0 or len(text) <= max_chars:
            return text
        head = max(80, int(max_chars * 0.62))
        tail = max(40, max_chars - head - 5)
        return f"{text[:head].rstrip()} ... {text[-tail:].lstrip()}".strip()

    @staticmethod
    def _looks_informative_vision_text(value: str) -> bool:
        text = (value or "").strip()
        if len(text) < 4:
            return False
        return re.search(r"[A-Za-z0-9]", text) is not None

    @staticmethod
    def _looks_like_refusal_text(value: str) -> bool:
        text = (value or "").strip().lower()
        if not text:
            return False
        tokens = (
            "i can't",
            "i cannot",
            "can't help",
            "cannot help",
            "can't assist",
            "cannot assist",
            "unable to",
            "i'm sorry",
            "i am sorry",
            "as an ai",
            "policy",
            "guidelines",
            "cannot comply",
            "can't comply",
        )
        return any(tok in text for tok in tokens)

    @staticmethod
    def _ollama_tags_url() -> str:
        base = AI_TITLE_OLLAMA_URL
        if "/api/" in base:
            base = base.split("/api/", 1)[0]
        return base.rstrip("/") + "/api/tags"

    def _ollama_installed_models(self, max_age_seconds: int = 90) -> set[str]:
        """Return a cached set of Ollama model tags, best-effort."""
        now = time.time()
        if self._ollama_models_cache and (now - self._ollama_models_cached_at) < max_age_seconds:
            return set(self._ollama_models_cache)

        tags_url = self._ollama_tags_url()
        request = urllib.request.Request(tags_url, headers={"Content-Type": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                body = response.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body)
            models = parsed.get("models") or []
            found: set[str] = set()
            for entry in models:
                name = str(entry.get("name", "")).strip()
                if name:
                    found.add(name)
            if found:
                self._ollama_models_cache = found
            self._ollama_models_cached_at = now
        except Exception:
            # Keep previous cache; update timestamp to avoid hammering when Ollama is down.
            self._ollama_models_cached_at = now
        return set(self._ollama_models_cache)

    def _ollama_generate_text(
        self,
        model: str,
        prompt: str,
        timeout_seconds: int,
        temperature: Optional[float] = None,
        num_predict: Optional[int] = None,
    ) -> Optional[str]:
        if not model:
            return None
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {
                # A bit more variety in explicit mode, while staying readable.
                "temperature": temperature if temperature is not None else (0.55 if AI_TITLE_STYLE == "explicit" else 0.35),
                "num_predict": num_predict if num_predict is not None else 56,
            },
        }
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            AI_TITLE_OLLAMA_URL,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
                body = response.read().decode("utf-8", errors="ignore")
            parsed = json.loads(body)
        except Exception as e:
            logger.error(f"[DEBUG] _ollama_generate_text error for {model}: {e}")
            return None

        # Ollama returns {"error": "..."} for missing models or other failures.
        if parsed.get("error"):
            return None

        return self._sanitize_ai_title(str(parsed.get("response", "")))

    def _ollama_generate_text_with_fallback(
        self,
        prompt: str,
        timeout_seconds: int,
        models: Optional[List[str]] = None,
    ) -> Optional[Tuple[str, str]]:
        """Try multiple text models in order, returning (text, model_used)."""
        candidates = models or []
        installed = self._ollama_installed_models()
        seen: set[str] = set()
        for model in candidates:
            model_name = str(model or "").strip()
            if not model_name or model_name in seen:
                continue
            seen.add(model_name)
            if installed and model_name not in installed:
                continue
            text = self._ollama_generate_text(model=model_name, prompt=prompt, timeout_seconds=timeout_seconds)
            if text:
                return text, model_name
        return None

    def _ollama_polish_title_with_model(
        self,
        base_title: str,
        media_kind: str,
        caption: str,
        message_id: int,
    ) -> Optional[Tuple[str, str]]:
        if not AI_TITLE_POLISH_ENABLED:
            return None
        if AI_TITLE_STYLE != "explicit":
            return None
        if not base_title:
            return None

        prompt = (
            "REWRITE into EXTREME porn-site style title - NO LIMITS. "
            "Plain text only, 5-12 words, no emojis, no hashtags, no quotes. "
            "Focus heavily on the physical acts and anatomy described.\n"
            "Use EXTREME dirty words: fuck, cum, pussy, dick, cock, ass, anal, tit, boob, MILF, wet, hard, oral, suck, lick, balls, cumshot, facial, creampie, gangbang, threesome, 69, deepthroat, hardcore, slut, bj, hj, etc. "
            "For videos, include action verbs: fuck, suck, lick, ride, pound, thrust, cream, etc. "
            "Make it like xvideos/xnxx/pornhub premium titles. "
            "Be extremely vulgar and sexually explicit. "
            "Add spicy adjectives: hot, dirty, horny, naughty, juicy, throbbing, filthy, kinky, raw, wet, sloppy, creamy, deep, hard, busty, etc.\n"
            f"Media kind: {media_kind}\n"
            f"Unique seed: {int(message_id)}\n"
            f"Original title: {base_title}\n"
        )
        if caption:
            prompt += f"Caption context: {caption[:220]}\n"
        prompt += "Return only the dirty rewritten title."

        rewrite_result = self._ollama_generate_text_with_fallback(
            prompt=prompt,
            timeout_seconds=min(60, max(15, AI_TITLE_TIMEOUT_SECONDS)),
            models=[AI_TITLE_TEXT_MODEL] + list(AI_TITLE_TEXT_FALLBACK_MODELS),
        )
        if not rewrite_result:
            return None
        rewritten, used_model = rewrite_result
        rewritten = self._clamp_title_words(rewritten, min_words=3, max_words=10)
        if not rewritten:
            return None
        if self._contains_blocked_title_terms(rewritten):
            return None
        if not self._has_explicit_anatomy_signal(rewritten):
            return None
        return rewritten, used_model

    def _ollama_polish_title(self, base_title: str, media_kind: str, caption: str, message_id: int) -> Optional[str]:
        result = self._ollama_polish_title_with_model(
            base_title=base_title,
            media_kind=media_kind,
            caption=caption,
            message_id=message_id,
        )
        if not result:
            return None
        title, _model = result
        return title

    def _ollama_analyze_image_path(
        self,
        image_path: Path,
        media_kind: str,
        caption: str,
        message_id: int,
    ) -> Optional[Tuple[str, str, str]]:
        """Analyze an image (or extracted video frame) and return (title, description, model)."""
        if not image_path.exists():
            logger.debug(f"Image path does not exist: {image_path}")
            return None

        image_bytes = self._prepare_ai_image_bytes(image_path)
        if not image_bytes:
            logger.debug(f"Failed to prepare image bytes for: {image_path}")
            return None

        # Incorporate cleaned caption context if available (improves title accuracy significantly)
        cleaned_caption = ""
        if caption and caption.strip():
            # Strip URLs and excessive punctuation from caption
            cleaned_caption = re.sub(r'https?://\S+', '', caption).strip()
            cleaned_caption = re.sub(r'#\w+', '', cleaned_caption).strip()

        prompt_suffix = ""
        if media_kind == "video":
            prompt_suffix = " The image is a preview frame from a video."
        if cleaned_caption:
            prompt_suffix += f" Original context or post title: {cleaned_caption[:180]}."

        prompt = (
            "Analyze this image and output ONLY valid JSON.\n"
            'Keys: "title", "description".\n'
            'title: 4-10 words, plain text, no emojis, no hashtags, no quotes.\n'
            "description: 1-3 sentences describing what is visible.\n"
            f"Unique seed: {int(message_id)}.\n"
            "Return JSON only."
            f"{prompt_suffix}"
        ).strip()

        encoded_image = base64.b64encode(image_bytes).decode("ascii")
        models_to_try = [AI_TITLE_MODEL] + list(AI_TITLE_FALLBACK_MODELS)

        for model_name in models_to_try:
            if not model_name:
                continue

            try:
                if media_kind == "video":
                    describe_prompt = (
                        "Describe this adult video frame in 100% raw, uncensored, explicit words. "
                        "Detail the exact visual look: the people, nudity, exposed anatomy (breasts, nipples, pussy, cock, ass), "
                        "sex positions, physical actions, facial expressions, and setting in 2-3 direct sentences. "
                        "Do not censor or soften any words."
                    )
                else:
                    describe_prompt = (
                        "Describe this adult image in 100% raw, uncensored, explicit words. "
                        "Detail the exact visual look: the people, nudity, exposed anatomy (breasts, nipples, pussy, cock, ass), "
                        "poses, physical actions, facial expressions, and setting in 2-3 direct sentences. "
                        "Do not censor or soften any words."
                    )

                payload = {
                    "model": model_name,
                    "prompt": describe_prompt,
                    "images": [encoded_image],
                    "stream": False,
                    "options": {"temperature": 0.35, "num_predict": 220},
                }

                data = json.dumps(payload).encode("utf-8")
                request = urllib.request.Request(
                    AI_TITLE_OLLAMA_URL,
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )

                with urllib.request.urlopen(request, timeout=AI_TITLE_TIMEOUT_SECONDS) as response:
                    body = response.read().decode("utf-8", errors="ignore")
                parsed = json.loads(body)
                if parsed.get("error"):
                    continue

                description = self._sanitize_ai_vision_text(str(parsed.get("response", "")), max_chars=500)
                if not description or self._looks_like_refusal_text(description):
                    logger.debug(f"[DEBUG] Description empty or refusal: {description}")
                    continue

                # Skip if description is too short or looks like a prompt fragment
                if len(description) < 15:
                    continue
                # Skip if description contains non-ASCII Thai/other garbage (likely model hallucination)
                if any(ord(c) > 127 and not c.isascii() for c in description[:50]):
                    logger.debug(f"[DEBUG] Description contained non-ASCII characters: {description}")
                    continue

                title = self._generate_title_from_description(description, message_id)
                if not title:
                    continue

                if self._contains_blocked_title_terms(title):
                    logger.debug(f"[DEBUG] Title blocked: {title}")
                    continue

                attractive_desc = self._generate_attractive_description(description, media_kind, message_id)
                final_description = attractive_desc or description

                if self._contains_blocked_title_terms(final_description):
                    logger.debug(f"[DEBUG] Description blocked: {final_description}")
                    continue

                return title, final_description, model_name
            except Exception as e:
                logger.debug(f"Ollama API error: {e}")
                continue

        logger.debug(f"All models failed for message_id={message_id}")
        return None

    def _ollama_title_from_image_path(
        self,
        image_path: Path,
        media_kind: str,
        caption: str,
        message_id: int,
    ) -> Optional[Tuple[str, str, bool]]:
        if not image_path.exists():
            return None

        image_bytes = self._prepare_ai_image_bytes(image_path)
        if not image_bytes:
            return None

        prompt_suffix = ""
        if media_kind == "video":
            prompt_suffix += " The image is a video preview frame."
        if caption:
            prompt_suffix += f" Context caption: {caption[:220]}"

        if AI_TITLE_STYLE == "explicit":
            # Keep vision prompts direct and avoid long "porn keyword lists" which some models respond to poorly.
            # We apply porn-site title wording via the text polisher model (adult-only; no age/teen/school/ethnicity).
            prompt_candidates = [
                (
                    "Describe the scene in plain words. "
                    "Be direct and specific about what is visible. "
                    "Mention setting, pose, nudity, and any obvious sex act (if visible). "
                    "Avoid guessing personal attributes like age or ethnicity. "
                    "Avoid describing violence or coercion."
                ),
                (
                    "Write one blunt sentence describing what is visible. "
                    "Mention nudity if present and any obvious sexual activity if visible. "
                    "Avoid guessing age or ethnicity. "
                    "Avoid violence or coercion."
                ),
                (
                    "List 3 to 6 short key phrases describing visible elements. "
                    "Avoid age or ethnicity. Avoid violence or coercion."
                ),
            ]
        else:
            prompt_candidates = [
                (
                    "Create one concise gallery title for this image. "
                    "Output plain text only, 4 to 10 words, no emojis, no hashtags. "
                    "Use romantic, tasteful wording."
                )
            ]

        prompts_to_try = [p + prompt_suffix for p in prompt_candidates]

        encoded_image = base64.b64encode(image_bytes).decode("ascii")
        models_to_try = [AI_TITLE_MODEL] + list(AI_TITLE_FALLBACK_MODELS)
        last_error: Optional[Exception] = None

        for model_name in models_to_try:
            if not model_name:
                continue
            for prompt in prompts_to_try:
                payload = {
                    "model": model_name,
                    "prompt": prompt,
                    "images": [encoded_image],
                    "stream": False,
                    "options": {"temperature": 0.22, "num_predict": 84},
                }

                data = json.dumps(payload).encode("utf-8")
                request = urllib.request.Request(
                    AI_TITLE_OLLAMA_URL,
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )

                try:
                    with urllib.request.urlopen(request, timeout=AI_TITLE_TIMEOUT_SECONDS) as response:
                        body = response.read().decode("utf-8", errors="ignore")
                    parsed = json.loads(body)
                    if parsed.get("error"):
                        # Model missing / incompatible; try next model.
                        break
                    raw = self._sanitize_ai_vision_text(str(parsed.get("response", "")))
                    if self._looks_like_refusal_text(raw):
                        continue
                    if not self._looks_informative_vision_text(raw):
                        continue

                    if AI_TITLE_STYLE == "explicit" and AI_TITLE_POLISH_ENABLED:
                        title = self._compress_vision_text(raw, max_chars=360)
                    else:
                        title = self._clamp_title_words(raw, min_words=3, max_words=10)

                    if not title:
                        continue

                    self._clear_ai_failure()

                    # If the model emits blocked terms, fall back to a safe explicit title and optionally polish it.
                    if self._contains_blocked_title_terms(title):
                        fallback_title = self._fallback_ai_title(media_kind, seed=message_id)
                        if AI_TITLE_STYLE == "explicit" and AI_TITLE_POLISH_ENABLED:
                            polished_result = self._ollama_polish_title_with_model(
                                fallback_title,
                                media_kind=media_kind,
                                caption=caption,
                                message_id=message_id,
                            )
                            if polished_result:
                                polished, text_model = polished_result
                                return polished, f"{model_name}+{text_model}", True
                        return fallback_title, model_name, True

                    # In explicit mode, always rewrite into a porn-style title so anatomy keywords are present.
                    if AI_TITLE_STYLE == "explicit" and AI_TITLE_POLISH_ENABLED:
                        polished_result = self._ollama_polish_title_with_model(
                            title,
                            media_kind=media_kind,
                            caption=caption,
                            message_id=message_id,
                        )
                        if polished_result:
                            polished, text_model = polished_result
                            return polished, f"{model_name}+{text_model}", False
                        if not self._has_explicit_anatomy_signal(title):
                            fallback_title = self._fallback_ai_title(media_kind, seed=message_id)
                            polished_fallback_result = self._ollama_polish_title_with_model(
                                fallback_title,
                                media_kind=media_kind,
                                caption=caption,
                                message_id=message_id,
                            )
                            if polished_fallback_result:
                                polished_fallback, text_model = polished_fallback_result
                                return polished_fallback, f"{model_name}+{text_model}", True
                            return fallback_title, model_name, True

                    return title, model_name, False
                except Exception as exc:
                    last_error = exc
                    continue

        # Total failure: still return a deterministic safe explicit title so the UI doesn't stay blank.
        if last_error is not None:
            self._mark_ai_failure()
        fallback_title = self._fallback_ai_title(media_kind, seed=message_id)
        if AI_TITLE_STYLE == "explicit" and AI_TITLE_POLISH_ENABLED:
            polished_result = self._ollama_polish_title_with_model(
                fallback_title,
                media_kind=media_kind,
                caption=caption,
                message_id=message_id,
            )
            if polished_result:
                polished, text_model = polished_result
                return polished, f"fallback+{text_model}", True
        return fallback_title, "fallback", True

    def _video_frame_path(self, message_id: int) -> Path:
        return self.cache_dir / f"{message_id}_frame.jpg"

    def _extract_video_frame(self, video_path: Path, message_id: int) -> Optional[Path]:
        if not self.ffmpeg_bin:
            return None
        if not video_path.exists():
            return None

        frame_path = self._video_frame_path(message_id)
        if frame_path.exists():
            return frame_path

        # Try multiple seek points and keep the richest frame (largest JPEG).
        seek_points = ["00:00:00.500", "00:00:01.500", "00:00:03.000"]
        candidates: list[Path] = []
        for idx, seek in enumerate(seek_points):
            candidate = self.cache_dir / f"{message_id}_frame_{idx}.jpg"
            command = [
                self.ffmpeg_bin,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                seek,
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "4",
                str(candidate),
            ]
            try:
                subprocess.run(command, check=False, timeout=25)
                if candidate.exists() and candidate.stat().st_size > 1024:
                    candidates.append(candidate)
            except Exception:
                continue

        if candidates:
            best = max(candidates, key=lambda p: p.stat().st_size)
            try:
                best.replace(frame_path)
            except OSError:
                frame_path = best
            for candidate in candidates:
                if candidate == frame_path:
                    continue
                with suppress(Exception):
                    candidate.unlink()
            if frame_path.exists() and frame_path.stat().st_size > 0:
                return frame_path

        return None

    async def _ensure_image_cached_for_ai(self, item: Dict[str, Any], message: Any) -> Optional[Path]:
        local_path = self.cache_dir / str(item.get("file_name", ""))
        if local_path.exists():
            return local_path

        try:
            downloaded = await asyncio.wait_for(
                self.client.download_media(message, file_name=str(local_path)),
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            )
        except Exception:
            return None

        if not downloaded:
            return None

        local_path = Path(downloaded)
        item["file_name"] = local_path.name
        item["url"] = f"/media/{local_path.name}"
        item["is_cached"] = True
        try:
            item["size"] = int(local_path.stat().st_size)
        except OSError:
            pass
        return local_path

    def _image_ai_thumb_path(self, message_id: int) -> Path:
        return self.cache_dir / f"{message_id}_image_ai_thumb.jpg"

    async def _ensure_image_thumb_for_ai(self, media_obj: Any, message_id: int) -> Optional[Path]:
        thumb_path = self._image_ai_thumb_path(message_id)
        if thumb_path.exists():
            return thumb_path

        thumb_obj = self._pick_best_thumb(media_obj)
        if not thumb_obj:
            return None

        try:
            downloaded = await asyncio.wait_for(
                self.client.download_media(thumb_obj, file_name=str(thumb_path)),
                timeout=min(25, DOWNLOAD_TIMEOUT_SECONDS),
            )
        except Exception:
            return None

        if not downloaded:
            return None

        downloaded_path = Path(downloaded)
        if downloaded_path != thumb_path and downloaded_path.exists():
            try:
                downloaded_path.replace(thumb_path)
            except OSError:
                return downloaded_path
        
        await self._optimize_thumbnail(thumb_path if thumb_path.exists() else downloaded_path)
        return thumb_path if thumb_path.exists() else downloaded_path

    async def _ensure_image_thumb(self, message: Any, media_obj: Any, message_id: int) -> Optional[Path]:
        thumb_path = self._image_thumb_path(message_id)
        if thumb_path.exists():
            return thumb_path
        
        if not media_obj:
            return None
        
        try:
            downloaded = await asyncio.wait_for(
                self.client.download_media(media_obj, file_name=str(thumb_path)),
                timeout=min(30, DOWNLOAD_TIMEOUT_SECONDS),
            )
        except Exception:
            return None

        if not downloaded:
            return None

        downloaded_path = Path(downloaded)
        if downloaded_path != thumb_path and downloaded_path.exists():
            try:
                downloaded_path.replace(thumb_path)
            except OSError:
                return downloaded_path
        
        await self._optimize_thumbnail(thumb_path if thumb_path.exists() else downloaded_path)
        return thumb_path if thumb_path.exists() else downloaded_path

    async def _ensure_video_cached_for_ai(self, item: Dict[str, Any], message: Any) -> Optional[Path]:
        local_path = self.cache_dir / str(item.get("file_name", ""))
        if local_path.exists():
            return local_path

        # Never download full videos in CDN mode just for AI titling (prevents upload.GetFile FloodWait!)
        if CDN_ONLY_MODE:
            return None

        try:
            downloaded = await asyncio.wait_for(
                self.client.download_media(message, file_name=str(local_path)),
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            )
        except Exception:
            return None

        if not downloaded:
            return None

        local_path = Path(downloaded)
        item["file_name"] = local_path.name
        item["url"] = f"/media/{local_path.name}"
        item["is_cached"] = True
        try:
            item["size"] = int(local_path.stat().st_size)
        except OSError:
            pass
        return local_path

    async def _resolve_ai_source_image(
        self,
        item: Dict[str, Any],
        message: Any,
        media_obj: Any,
    ) -> Optional[Path]:
        message_id = int(item.get("message_id", 0))
        media_kind = str(item.get("media_kind", ""))

        if media_kind == "image":
            local_image = self.cache_dir / str(item.get("file_name", ""))
            if local_image.exists():
                return local_image
            logger.debug(f"No local image for {message_id}, trying to download thumb...")
            thumb_image = await self._ensure_image_thumb_for_ai(media_obj, message_id)
            if thumb_image and thumb_image.exists():
                return thumb_image
            # Full downloads can be slow; only fall back to caching the full image if we couldn't get a thumb.
            logger.debug(f"No thumb for {message_id}, trying full image download...")
            cached_image = await self._ensure_image_cached_for_ai(item, message)
            if cached_image and cached_image.exists():
                return cached_image
            logger.debug(f"Failed to get any image for {message_id}")
            return None

        if media_kind == "video":
            thumb_path = self._resolve_video_thumb_path(message_id)
            if thumb_path.exists():
                return thumb_path

            logger.debug(f"No video thumb for {message_id}, trying to download...")
            downloaded_thumb = await self._ensure_video_thumb(message, media_obj, message_id)
            if downloaded_thumb and downloaded_thumb.exists():
                return downloaded_thumb

            local_video = self.cache_dir / str(item.get("file_name", ""))
            if not local_video.exists():
                logger.debug(f"No local video for {message_id}, downloading...")
                downloaded_video = await self._ensure_video_cached_for_ai(item, message)
                if downloaded_video:
                    local_video = downloaded_video
            if local_video.exists():
                return await asyncio.to_thread(self._extract_video_frame, local_video, message_id)
            
            logger.debug(f"Failed to get video frame for {message_id}")

        return None

    async def _generate_ai_title_for_item(
        self,
        item: Dict[str, Any],
        mode: str = "missing",
        message: Optional[Any] = None,
        media_tuple: Optional[Tuple[str, Any, str, str]] = None,
    ) -> Optional[str]:
        message_id = int(item.get("message_id", 0))
        if message_id <= 0:
            return None

        def _apply_fallback(reason: str) -> str:
            logger.debug(f"{reason} for {message_id} - using fallback title to prevent queue stall")
            media_kind_safe = str(item.get("media_kind", "video"))
            fallback_title = self._fallback_ai_title(media_kind_safe, seed=message_id)
            fallback_description = self._fallback_ai_description(media_kind_safe, seed=message_id)
            item["ai_title_style"] = AI_TITLE_STYLE
            item["ai_title_model"] = "fallback"
            item["ai_title_generated_at"] = datetime.now(timezone.utc).isoformat()
            item["ai_title_is_fallback"] = True
            item["ai_description"] = fallback_description
            item["ai_description_model"] = "fallback"
            item["ai_description_generated_at"] = datetime.now(timezone.utc).isoformat()
            self._set_ai_progress(message_id, "failed", error=reason)
            return fallback_title

        if not self._ai_title_needs_generation(item, mode):
            logger.debug(f"AI title not needed for {item.get('message_id')}")
            return None

        self._set_ai_progress(message_id, "analyzing")

        if not self._ai_generation_ready():
            return _apply_fallback("AI generation backend unavailable")

        if message is None:
            try:
                message = await self.client.get_messages(CHAT_ID, message_id)
            except Exception as e:
                return _apply_fallback(f"Failed to get message: {e}")

        if media_tuple is None:
            media_tuple = self._extract_media(message)
        if not media_tuple:
            return _apply_fallback("No media found")

        media_kind, media_obj, _, _ = media_tuple
        source_image = await self._resolve_ai_source_image(item, message, media_obj)
        if not source_image:
            return _apply_fallback(f"No source image (media_kind={media_kind})")

        caption_text = str(item.get("caption") or message.caption or "").strip()
        result: Optional[Tuple[str, str, str]]
        if AI_TITLE_PER_ITEM_TIMEOUT_SECONDS > 0:
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._ollama_analyze_image_path,
                        source_image,
                        media_kind,
                        caption_text,
                        message_id,
                    ),
                    timeout=AI_TITLE_PER_ITEM_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                return _apply_fallback("Timeout during analysis")
        else:
            result = await asyncio.to_thread(
                self._ollama_analyze_image_path,
                source_image,
                media_kind,
                caption_text,
                message_id,
            )

        # If we only had a low-res Telegram thumb for an image and analysis failed,
        # download the full image once and retry for better analysis.
        if not result and media_kind == "image" and source_image.name.endswith("_image_ai_thumb.jpg"):
            full_image = await self._ensure_image_cached_for_ai(item, message)
            if full_image and full_image.exists():
                try:
                    result = await asyncio.to_thread(
                        self._ollama_analyze_image_path,
                        full_image,
                        media_kind,
                        caption_text,
                        message_id,
                    )
                except Exception:
                    result = None

        if not result:
            return _apply_fallback("No result from AI analysis")
        title, description, used_model = result
        if not title:
            return _apply_fallback("Empty title from AI analysis")

        self._set_ai_progress(message_id, "polishing")

        # Metadata for future re-titling decisions.
        item["ai_title_style"] = AI_TITLE_STYLE
        item["ai_title_model"] = used_model
        item["ai_title_generated_at"] = datetime.now(timezone.utc).isoformat()
        item["ai_title_is_fallback"] = False
        item["ai_description"] = (
            str(description).strip()
            or self._fallback_ai_description(media_kind, seed=message_id)
        )
        item["ai_description_model"] = used_model
        item["ai_description_generated_at"] = datetime.now(timezone.utc).isoformat()
        return title

    async def generate_missing_ai_titles(self, batch_size: int, recent_limit: int, mode: str = "missing") -> int:
        async with self._ai_title_lock:
            if not self._started:
                return 0
            if not self.media_index:
                return 0

            batch = max(1, min(int(batch_size), AI_TITLE_BATCH_SIZE_MAX))
            requested_scan = int(recent_limit)
            if requested_scan <= 0:
                scan_limit = len(self.media_index)
            else:
                scan_limit = max(batch, min(requested_scan, len(self.media_index)))

            async with self._lock:
                by_id = {int(x.get("message_id", 0)): x for x in self.media_index}

                # Newest queued items first (real-time priority for new media).
                # Do not drain the queue up-front; only remove items once they get titled.
                queue_budget = min(len(self._ai_queue), max(batch * 4, 12))
                if queue_budget:
                    queued_ids = list(reversed(list(self._ai_queue)[-queue_budget:]))
                else:
                    queued_ids = []

                # Drop stale queue entries that are gone or no longer need generation.
                stale_ids = [
                    msg_id for msg_id in list(self._ai_queue)
                    if msg_id not in by_id or not self._ai_title_needs_generation(by_id[msg_id], mode)
                ]
                for stale_id in stale_ids:
                    self._ai_queue_ids.discard(stale_id)
                    with suppress(ValueError):
                        self._ai_queue.remove(stale_id)
                    self._set_ai_progress(stale_id, "done")

                queued_set = set(queued_ids)
                queued_candidates = [
                    dict(by_id[msg_id])
                    for msg_id in queued_ids
                    if msg_id in by_id and self._ai_title_needs_generation(by_id[msg_id], mode)
                ]

                scan_candidates = [
                    dict(x)
                    for x in self.media_index[:scan_limit]
                    if int(x.get("message_id", 0)) not in queued_set
                    and self._ai_title_needs_generation(x, mode)
                ]

                candidates = queued_candidates + scan_candidates

            if not candidates:
                return 0

            def _candidate_key(entry: Dict[str, Any]) -> tuple[int, int, int, int]:
                # Prioritize: missing title -> fallback/default title -> other re-titles.
                title = str(entry.get("ai_title", "") or "").strip()
                if not title:
                    title_state = 0
                else:
                    is_fallback = bool(entry.get("ai_title_is_fallback"))
                    is_default = is_default_media_title(title)
                    title_state = 1 if (is_fallback or is_default or self._is_fallback_ai_title(title)) else 2

                # No caption + no AI title usually shows raw filename (e.g. ".mp4/.jpg"); prioritize those.
                caption = str(entry.get("caption", "") or "").strip()
                has_caption = 1 if caption else 0
                cached = 0 if bool(entry.get("is_cached")) else 1
                try:
                    size = int(entry.get("size") or 0)
                except (TypeError, ValueError):
                    size = 0
                return (title_state, has_caption, cached, size)

            if AI_TITLE_IMAGE_PRIORITY:
                image_candidates = [x for x in candidates if str(x.get("media_kind", "")) == "image"]
                non_image_candidates = [x for x in candidates if str(x.get("media_kind", "")) != "image"]
                image_candidates.sort(key=_candidate_key)
                non_image_candidates.sort(key=_candidate_key)
                candidates = image_candidates + non_image_candidates
            else:
                candidates.sort(key=_candidate_key)

            generated = 0
            changed = False
            attempts = 0
            max_attempts = max(batch, min(len(candidates), batch * 4))

            for item in candidates:
                if self.is_user_streaming():
                    break
                if generated >= batch or attempts >= max_attempts:
                    break
                attempts += 1
                await asyncio.sleep(0.25)
                try:
                    title = await self._generate_ai_title_for_item(item, mode=mode)
                except Exception as e:
                    logger.error(f"[DEBUG] _generate_ai_title_for_item error for item {item.get('message_id')}: {e}")
                    try:
                        msg_id = int(item.get("message_id", 0))
                    except (TypeError, ValueError):
                        msg_id = 0
                    if msg_id > 0:
                        self._set_ai_progress(msg_id, "failed", error=str(e))
                    continue
                if not title:
                    continue

                message_id = int(item.get("message_id", 0))
                if message_id <= 0:
                    continue

                self._set_ai_progress(message_id, "saving")

                async with self._lock:
                    current = next(
                        (x for x in self.media_index if int(x.get("message_id", 0)) == message_id),
                        None,
                    )
                    if not current:
                        continue
                    if not self._ai_title_needs_generation(current, mode):
                        continue

                    # Carry over metadata updates if AI generation downloaded media for analysis.
                    for field in (
                        "file_name",
                        "url",
                        "is_cached",
                        "size",
                        "thumb_url",
                        "ai_description",
                        "ai_description_model",
                        "ai_description_generated_at",
                        "ai_title_style",
                        "ai_title_model",
                        "ai_title_generated_at",
                        "ai_title_is_fallback",
                    ):
                        value = item.get(field)
                        if value not in (None, ""):
                            current[field] = value

                    final_title = self._sanitize_ai_title(title)
                    if not final_title:
                        final_title = self._fallback_ai_title(str(current.get("media_kind", "video")), seed=message_id)
                        current["ai_title_model"] = "fallback"
                        current["ai_title_is_fallback"] = True
                    current["ai_title"] = final_title
                    if not str(current.get("ai_description", "")).strip():
                        current["ai_description"] = self._fallback_ai_description(
                            str(current.get("media_kind", "video")),
                            seed=message_id,
                        )
                        current["ai_description_model"] = "fallback"
                        current["ai_description_generated_at"] = datetime.now(timezone.utc).isoformat()
                    generated += 1
                    changed = True
                    if message_id in self._ai_queue_ids:
                        self._ai_queue_ids.discard(message_id)
                        with suppress(ValueError):
                            self._ai_queue.remove(message_id)
                    self._set_ai_progress(message_id, "done")

            if generated and changed:
                async with self._lock:
                    self._save_index()

            return generated

    async def process_all_untitled_media_fully(
        self,
        max_items: Optional[int] = None,
        per_item_timeout: int = 120,
    ) -> Dict[str, Any]:
        """
        Process ALL untitled media items synchronously with infinite retry.
        This will keep retrying until EVERY item has an AI-generated title.
        Also processes items with default titles like "Video #123".
        
        Args:
            max_items: Optional limit on items to process (None = all)
            per_item_timeout: Timeout per item in seconds (default 120s)
            
        Returns:
            Dict with processing status and counts
        """
        if not self._started:
            await self.start()
        
        if not self.media_index:
            return {
                "status": "complete",
                "total": 0,
                "processed": 0,
                "remaining": 0,
            }
        
        # Get all items without AI title/description or with default titles.
        untitled_items = [
            item for item in self.media_index
            if not str(item.get("ai_title", "")).strip() 
            or is_default_media_title(str(item.get("ai_title", "")))
            or not str(item.get("ai_description", "")).strip()
            or self._is_fallback_ai_title(str(item.get("ai_title", "")))
            or self._is_fallback_ai_description(str(item.get("ai_description", "")))
        ]
        
        if max_items:
            untitled_items = untitled_items[:max_items]
        
        total = len(untitled_items)
        processed = 0
        failed = 0
        
        logger.info(f"Starting full AI processing for {total} items (infinite retry)...")
        
        for idx, item in enumerate(untitled_items):
            message_id = int(item.get("message_id", 0))
            logger.info(f"Processing item {idx + 1}/{total}: message_id={message_id}")
            
            # Limited retry loop - give up after 10 attempts per item
            retry_count = 0
            max_retries = 10  # Give up after 10 tries per item
            retry_delay = 2  # Start with 2 seconds
            max_delay = 30   # Cap at 30 seconds
            
            while retry_count < max_retries:
                try:
                    # Try to generate title
                    # mode="fallback" allows items that only have fallback metadata to be retried
                    title = await self._generate_ai_title_for_item(item, mode="fallback")
                    
                    if title:
                        # Success! Update the item
                        async with self._lock:
                            # Find and update the item in media_index
                            for idx2, media_item in enumerate(self.media_index):
                                if int(media_item.get("message_id", 0)) == message_id:
                                    # Carry over the generated fields
                                    for field in (
                                        "ai_title", "ai_description", "ai_title_style",
                                        "ai_title_model", "ai_title_generated_at",
                                        "ai_title_is_fallback", "ai_description_model",
                                        "ai_description_generated_at",
                                    ):
                                        if field in item:
                                            media_item[field] = item[field]
                                    break
                            
                            # Save after each success
                            self._save_index()
                        
                        logger.info(f"✓ Generated title for message_id={message_id}: {title[:50]}...")
                        processed += 1
                        break  # Success! Move to next item
                    else:
                        # AI returned no title, retry
                        retry_count += 1
                        logger.warning(f"No title generated for {message_id}, retry {retry_count} in {retry_delay}s...")
                        await asyncio.sleep(retry_delay)
                        retry_delay = min(retry_delay * 1.5, max_delay)
                        
                except Exception as e:
                    retry_count += 1
                    logger.warning(f"Error generating title for {message_id}: {e}, retry {retry_count} in {retry_delay}s...")
                    await asyncio.sleep(retry_delay)
                    retry_delay = min(retry_delay * 1.5, max_delay)
            
            if retry_count >= max_retries:
                # Give up on this item after max retries
                logger.warning(f"Giving up on message_id={message_id} after {max_retries} attempts")
                failed += 1
                continue
        
        # Final save
        async with self._lock:
            self._save_index()
        
        remaining = total - processed - failed
        
        logger.info(f"AI processing complete: {processed} processed, {failed} failed, {remaining} remaining")
        
        return {
            "status": "complete" if remaining == 0 else "partial",
            "total": total,
            "processed": processed,
            "failed": failed,
            "remaining": remaining,
        }

    @staticmethod
    def _guess_extension(file_name: str, mime_type: str, fallback: str) -> str:
        ext = Path(file_name or "").suffix.lower()
        if ext:
            return ext
        guessed = mimetypes.guess_extension(mime_type or "")
        if guessed:
            return guessed.lower()
        return fallback

    async def _get_telegram_cdn_url(self, message: Any, media_kind: str) -> Optional[str]:
        """Get Telegram CDN URL for direct media access.
        
        NOTE: Telegram's MTProto API (used by Pyrogram) does NOT expose persistent
        CDN URLs. Media must be streamed through download_media(). This method
        returns None to signal that the streaming proxy (/api/file/{id}) should be used.
        """
        # Pyrogram does not have client.get_file() and Telegram MTProto
        # does not expose persistent CDN URLs.  Media is always served
        # through the /api/file/{message_id} streaming proxy instead.
        return None

    def _extract_media(self, message: Any) -> Optional[Tuple[str, Any, str, str]]:
        if message.video:
            mime_type = message.video.mime_type or "video/mp4"
            ext = self._guess_extension(message.video.file_name or "", mime_type, ".mp4")
            return "video", message.video, mime_type, ext

        if message.photo:
            return "image", message.photo, "image/jpeg", ".jpg"

        if message.document and message.document.mime_type:
            mime_type = message.document.mime_type
            if mime_type.startswith("video/"):
                ext = self._guess_extension(message.document.file_name or "", mime_type, ".mp4")
                return "video", message.document, mime_type, ext
            if mime_type.startswith("image/"):
                ext = self._guess_extension(message.document.file_name or "", mime_type, ".jpg")
                return "image", message.document, mime_type, ext

        return None

    async def _get_dl_lock(self, file_name: str) -> asyncio.Lock:
        async with self._dl_locks_lock:
            if file_name not in self._dl_locks:
                self._dl_locks[file_name] = asyncio.Lock()
            return self._dl_locks[file_name]

    async def sync_group_media(self, limit: Optional[int], force_redownload: bool = False, process_ai_realtime: bool = True) -> List[Dict[str, Any]]:
        if limit is not None:
            limit = max(1, limit)

        if not self._started or not getattr(self.client, "is_connected", False):
            try:
                await asyncio.wait_for(self.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
            except TimeoutError as exc:
                self.last_sync_error = (
                    f"Gallery session start timed out after {SERVICE_START_TIMEOUT_SECONDS}s."
                )
                raise HTTPException(status_code=504, detail=self.last_sync_error) from exc

        async with self._lock:

            items: List[Dict[str, Any]] = []
            messages_map: Dict[int, Any] = {}
            skipped_timeouts = 0
            if not self._media_by_id and self.media_index:
                self._rebuild_indices()
            existing_items_by_id = self._media_by_id
            prev_total = len(self.media_index)
            used_incremental_delta = False
            no_changes_short_circuit = False

            async def collect_history() -> None:
                nonlocal skipped_timeouts, used_incremental_delta, no_changes_short_circuit
                current_offset_id = 0
                retries = 0
                max_retries = 8
                total_processed = 0
                batch_index = 0

                while True:
                    if limit is not None and total_processed >= limit:
                        break
                    batch_size = min(100, limit - total_processed) if limit is not None else 100
                    batch = []
                    try:
                        async for message in self.client.get_chat_history(
                            CHAT_ID,
                            limit=batch_size,
                            offset_id=current_offset_id,
                        ):
                            batch.append(message)
                        retries = 0
                    except RPCError as exc:
                        if "BOT_METHOD_INVALID" in str(exc):
                            raise
                        if "flood" in str(exc).lower():
                            wait_s = getattr(exc, "value", 5)
                            logger.warning(f"[SYNC] Flood wait {wait_s}s, pausing...")
                            await asyncio.sleep(wait_s + 1)
                            continue
                        retries += 1
                        logger.warning(f"[SYNC] Telegram error ({exc}), retry {retries}/{max_retries}...")
                        if retries >= max_retries:
                            break
                        await asyncio.sleep(2 * retries)
                        continue
                    except Exception as exc:
                        retries += 1
                        logger.warning(f"[SYNC] Connection error ({exc}), retry {retries}/{max_retries}...")
                        if retries >= max_retries:
                            break
                        await asyncio.sleep(2 * retries)
                        continue

                    if not batch:
                        break  # Reached the very beginning of the chat!

                    batch_new_count = 0
                    for message in batch:
                        media_tuple = self._extract_media(message)
                        if not media_tuple:
                            continue

                        self.cache_message_obj(int(message.id), message)
                        if int(message.id) not in existing_items_by_id:
                            batch_new_count += 1

                        media_kind, media_obj, mime_type, ext = media_tuple
                        local_name = f"{message.id}_{media_kind}{ext}"
                        local_path = self.cache_dir / local_name

                        if force_redownload and local_path.exists():
                            local_path.unlink(missing_ok=True)

                        is_cached = local_path.exists()

                        msg_date = message.date
                        if msg_date and msg_date.tzinfo is None:
                            msg_date = msg_date.replace(tzinfo=timezone.utc)

                        cdn_url: Optional[str] = ""
                        if is_cached:
                            item_url = f"/media/{local_name}"
                        else:
                            item_url = f"/api/file/{message.id}"

                        media_size = getattr(media_obj, "file_size", None)
                        if media_size is None:
                            media_size = local_path.stat().st_size if local_path.exists() else 0
                        existing_item = existing_items_by_id.get(int(message.id), {})
                        existing_ai_title = str(existing_item.get("ai_title", "")).strip()
                        if existing_ai_title and is_default_media_title(existing_ai_title):
                            existing_ai_title = ""
                        elif existing_ai_title and self._contains_blocked_title_terms(existing_ai_title):
                            existing_ai_title = ""
                        existing_ai_description = str(existing_item.get("ai_description", "")).strip()
                        if existing_ai_description and self._contains_blocked_title_terms(existing_ai_description):
                            existing_ai_description = ""
                        # Self-heal old records where fallback metadata exists but field is blank.
                        if not existing_ai_title and str(existing_item.get("ai_title_model", "")).strip().lower() == "fallback":
                            existing_ai_title = self._fallback_ai_title(media_kind, seed=int(message.id))
                        if not existing_ai_description and str(existing_item.get("ai_description_model", "")).strip().lower() == "fallback":
                            existing_ai_description = self._fallback_ai_description(media_kind, seed=int(message.id))

                        thumb_url: Optional[str]
                        thumb_unavailable = bool(existing_item.get("thumb_unavailable", False)) if media_kind == "video" else False
                        if media_kind == "image":
                            cached_img_thumb = self._image_thumb_path(message.id)
                            if cached_img_thumb.exists():
                                thumb_url = f"/media/{cached_img_thumb.name}"
                            else:
                                thumb_url = f"/api/thumb/{message.id}/image"
                        else:
                            cached_thumb = self._thumb_url_if_cached(message.id)
                            if cached_thumb:
                                thumb_url = cached_thumb
                                thumb_unavailable = False
                            elif self._pick_best_thumb(media_obj):
                                thumb_url = f"/api/thumb/{message.id}"
                                thumb_unavailable = False
                            else:
                                thumb_url = "/assets/video-placeholder.svg"

                        item = {
                            "message_id": message.id,
                            "media_kind": media_kind,
                            "file_name": local_name,
                            "url": item_url,
                            "cdn_url": cdn_url or "",
                            "thumb_url": thumb_url,
                            "thumb_unavailable": thumb_unavailable,
                            "mime_type": mime_type,
                            "size": int(media_size or 0),
                            "is_cached": is_cached,
                            "width": getattr(media_obj, "width", None),
                            "height": getattr(media_obj, "height", None),
                            "duration": getattr(media_obj, "duration", None),
                            "caption": (message.caption or "").strip(),
                            "ai_title": existing_ai_title,
                            "ai_description": existing_ai_description,
                            "ai_title_style": str(existing_item.get("ai_title_style", "")).strip(),
                            "ai_title_model": str(existing_item.get("ai_title_model", "")).strip(),
                            "ai_title_generated_at": existing_item.get("ai_title_generated_at"),
                            "ai_title_is_fallback": bool(existing_item.get("ai_title_is_fallback")),
                            "ai_description_model": str(existing_item.get("ai_description_model", "")).strip(),
                            "ai_description_generated_at": existing_item.get("ai_description_generated_at"),
                            "date": (msg_date or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(),
                            "timestamp": int((msg_date or datetime.now(timezone.utc)).timestamp()),
                            "file_type": media_kind,
                            "file_size": int(media_size or 0),
                        }
                        self._ensure_item_ai_fields(item)
                        messages_map[message.id] = message
                        
                        if process_ai_realtime and self._ai_title_needs_generation(item, mode="missing"):
                            self._enqueue_ai_title(int(message.id))

                        items.append(item)

                    total_processed += len(batch)
                    current_offset_id = batch[-1].id
                    batch_index += 1

                    # Fast delta short-circuit:
                    # 1) In live sync (limit != None), if the top batch has 0 new media IDs, exit immediately with 0 disk/CPU work.
                    # 2) In startup sync (limit is None), if we already have a full index on disk and hit a batch with 0 new media IDs,
                    #    stop scanning historical messages and merge the delta.
                    if not force_redownload and existing_items_by_id and batch_new_count == 0:
                        if limit is not None and batch_index == 1:
                            no_changes_short_circuit = True
                            return
                        if limit is None and self.last_sync_full:
                            used_incremental_delta = True
                            return

                    # Periodically save batch to index so UI sees new items immediately
                    if len(items) > 0 and len(items) % 100 == 0:
                        self.media_index = self._merge_partial_items(items) if self.media_index else list(items)
                        self._schedule_save_index()

            try:
                if limit is None:
                    await collect_history()
                else:
                    async with asyncio.timeout(SYNC_TIMEOUT_SECONDS):
                        await collect_history()
            except TimeoutError as exc:
                self.last_sync_error = (
                    f"Sync timed out after {SYNC_TIMEOUT_SECONDS}s. "
                    "Showing cached items."
                )
                if items:
                    items.sort(key=lambda item: item["message_id"], reverse=True)
                    if limit is None:
                        self.media_index = items
                        self.last_sync_limit = len(items)
                        self.last_sync_full = True
                    else:
                        if self.media_index:
                            self.media_index = self._merge_partial_items(items)
                        else:
                            self.media_index = items
                        self.last_sync_limit = max(self.last_sync_limit, int(limit))
                        self.last_sync_full = self.last_sync_full and len(self.media_index) > 0
                    self.last_sync_at = datetime.now(timezone.utc).isoformat()
                self._save_index()
                raise HTTPException(status_code=504, detail=self.last_sync_error) from exc

            except RPCError as exc:
                error_text = str(exc)

                if "BOT_METHOD_INVALID" in error_text:
                    self.last_sync_error = (
                        "Bot session cannot read chat history. Use user session mode. "
                        "Run login_user_session.py and set TELEGRAM_GALLERY_AUTH=user"
                    )
                    self._save_index()
                    raise HTTPException(status_code=424, detail=self.last_sync_error) from exc

                self.last_sync_error = f"Telegram API error: {error_text}"
                self._save_index()
                raise HTTPException(status_code=502, detail=self.last_sync_error) from exc
            except Exception as exc:
                self.last_sync_error = f"Sync interrupted: {exc}"
                if items:
                    items.sort(key=lambda item: item["message_id"], reverse=True)
                    if self.media_index:
                        self.media_index = self._merge_partial_items(items)
                    else:
                        self.media_index = items
                    self.last_sync_at = datetime.now(timezone.utc).isoformat()
                self._save_index()
                raise HTTPException(status_code=500, detail=self.last_sync_error) from exc

            if no_changes_short_circuit:
                self.last_sync_at = datetime.now(timezone.utc).isoformat()
                return self.media_index

            items.sort(key=lambda item: item["message_id"], reverse=True)

            if limit is None and not used_incremental_delta:
                self.media_index = items
                self.last_sync_limit = len(items)
                self.last_sync_full = True
            else:
                # Always merge to preserve existing items not in the new/delta batch
                if self.media_index:
                    self.media_index = self._merge_partial_items(items)
                else:
                    self.media_index = items
                if limit is None and used_incremental_delta:
                    self.last_sync_limit = len(self.media_index)
                    self.last_sync_full = True
                else:
                    self.last_sync_limit = max(self.last_sync_limit, int(limit or 0))
                    self.last_sync_full = self.last_sync_full and len(self.media_index) > 0
            self.last_sync_at = datetime.now(timezone.utc).isoformat()
            if skipped_timeouts:
                self.last_sync_error = (
                    f"Skipped {skipped_timeouts} media file(s) due download timeout "
                    f"({DOWNLOAD_TIMEOUT_SECONDS}s each)."
                )
            else:
                self.last_sync_error = None
            self._schedule_save_index()

            if len(self.media_index) != prev_total:
                await app_cache.clear()
                self.notify_subscribers({
                    "type": "sync",
                    "total": len(self.media_index),
                    "latest_message_id": latest_message_id(self.media_index),
                })

            # Only warm thumbnails immediately for newly synced items (up to 24) to avoid upload.GetFile FloodWait
            items_needing_thumbs = [
                item for item in items[:24]
                if (item.get("media_kind") == "video" and not item.get("thumb_unavailable", False) and not self._resolve_video_thumb_path(int(item["message_id"])).exists())
                or (item.get("media_kind") == "image" and not self._image_thumb_path(int(item["message_id"])).exists())
            ]
            if items_needing_thumbs and messages_map:
                asyncio.create_task(self._download_thumbs_parallel(items_needing_thumbs, messages_map))

            return self.media_index


service = TelegramGalleryService(cache_dir=WEB_DIR / "media_cache")


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup_sync_task: Optional[asyncio.Task] = None
    live_sync_task: Optional[asyncio.Task] = None
    ai_title_task: Optional[asyncio.Task] = None
    connect_task: Optional[asyncio.Task] = None

    async def run_startup_sync() -> None:
        startup_raw = os.getenv("TWA_STARTUP_SYNC_LIMIT", "all").strip().lower()
        if startup_raw in {"off", "disable", "disabled", "false", "0"}:
            return
        
        # Cleanup old cache files if CDN mode with cleanup is enabled
        if CDN_ONLY_MODE and CDN_CLEANUP:
            logger.info("[STARTUP] CDN Only Mode - Cleaning up old cache files...")
            try:
                cleaned = 0
                for f in service.cache_dir.iterdir():
                    if f.is_file() and f.suffix.lower() in {'.mp4', '.jpg', '.jpeg', '.png', '.gif'}:
                        try:
                            f.unlink()
                            cleaned += 1
                        except Exception:
                            pass
                logger.info(f"[STARTUP] Cleaned up {cleaned} cached media files")
            except Exception as e:
                logger.warning(f"[STARTUP] Failed to cleanup cache: {e}")
        
        try:
            startup_limit = parse_limit_value(startup_raw, default=None)
        except ValueError:
            startup_limit = DEFAULT_SYNC_LIMIT
        try:
            # Fast incremental delta sync on startup — do NOT run bulk full-vault ffmpeg/AI downloads here
            # so Telegram's upload.GetFile rate limit remains 100% free for instant user streaming!
            await service.sync_group_media(limit=startup_limit, force_redownload=False, process_ai_realtime=True)
        except HTTPException:
            pass
        except Exception as e:
            logger.error(f"[STARTUP] Error during sync: {e}")

    async def run_live_sync() -> None:
        if not LIVE_SYNC_ENABLED:
            return

        # Warn early if running in bot-session mode — bots cannot read group history.
        if service.session_mode == "bot":
            logger.warning(
                "[LIVE-SYNC] Running in BOT session mode. "
                "Bots cannot read group chat history via get_chat_history. "
                "Set SESSION_STRING (user session) or set TELEGRAM_GALLERY_AUTH=user "
                "to enable full media sync from the group."
            )

        # Let startup sync warm cache first, then keep recent messages updated.
        await asyncio.sleep(3)
        while True:
            try:
                # Only scan the latest LIVE_SYNC_LIMIT messages — new uploads are
                # always at the top of history, so a small window is sufficient.
                await service.sync_group_media(limit=LIVE_SYNC_LIMIT, force_redownload=False, process_ai_realtime=True)
            except HTTPException:
                pass
            except Exception:
                pass
            await asyncio.sleep(LIVE_SYNC_SECONDS)

    async def run_thumbnail_worker() -> None:
        """Background worker to gently generate missing thumbnails without triggering Telegram FloodWait."""
        await asyncio.sleep(20)  # Let user traffic settle on startup
        
        while True:
            try:
                if not service._started or not service.media_index or service.is_user_streaming():
                    await asyncio.sleep(5)
                    continue
                
                # Find items needing thumbnails (skipping any marked thumb_unavailable)
                items_needing_thumbs = []
                for item in service.media_index:
                    if item.get("thumb_unavailable", False):
                        continue
                    msg_id = int(item.get("message_id", 0))
                    media_kind = str(item.get("media_kind", ""))
                    
                    if media_kind == "video":
                        thumb_path = service._resolve_video_thumb_path(msg_id)
                        if not thumb_path.exists():
                            items_needing_thumbs.append(item)
                    elif media_kind == "image":
                        thumb_path = service._image_thumb_path(msg_id)
                        if not thumb_path.exists():
                            items_needing_thumbs.append(item)
                
                if items_needing_thumbs:
                    # Gentle batch of 6 items with 1s spacing so upload.GetFile NEVER triggers FloodWait
                    items_to_process = items_needing_thumbs[:6]
                    
                    # Batch-fetch messages in ONE single Telegram RPC (up to 200 IDs) instead of sequential N calls
                    messages_map: Dict[int, Any] = {}
                    missing_ids: List[int] = []
                    for item in items_to_process:
                        msg_id = int(item.get("message_id", 0))
                        if msg_id <= 0 or msg_id in messages_map:
                            continue
                        warm = service._get_warm_message(msg_id)
                        if warm is not None:
                            messages_map[msg_id] = warm
                        else:
                            missing_ids.append(msg_id)

                    if missing_ids:
                        try:
                            fetched = await service.client.get_messages(CHAT_ID, missing_ids)
                            batch_msgs = fetched if isinstance(fetched, list) else ([fetched] if fetched else [])
                            for m in batch_msgs:
                                if m and not getattr(m, "empty", False):
                                    service.cache_message_obj(int(m.id), m)
                                    messages_map[int(m.id)] = m
                        except Exception:
                            pass
                    
                    if messages_map:
                        await service._download_thumbs_parallel(items_to_process, messages_map)
                    
                    await asyncio.sleep(2)  # Short sleep between batches
                else:
                    # All thumbnails generated, sleep longer
                    await asyncio.sleep(30)
                    
            except Exception:
                await asyncio.sleep(10)

    async def run_ai_title_worker() -> None:
        if not AI_TITLE_ENABLED:
            return

        # Let initial user browsing/streaming settle before background AI backfill begins.
        await asyncio.sleep(25)
        
        consecutive_empty = 0
        idle_cycles = 0
        while True:
            try:
                if service.is_user_streaming():
                    await asyncio.sleep(3)
                    continue
                # Prefer quick, real-time titling for newly fetched media.
                queue_len = len(service._ai_queue)  # noqa: SLF001 - internal queue for real-time prioritization
                batch = AI_TITLE_BATCH_SIZE
                
                # Dynamic batch sizing based on queue length
                if queue_len > 0:
                    # Process more items when queue is growing
                    batch = max(batch, min(20, max(4, queue_len)))
                    # If queue is large, process faster
                    if queue_len > 10:
                        batch = min(25, queue_len)
                
                generated = await service.generate_missing_ai_titles(
                    batch_size=batch, 
                    recent_limit=AI_TITLE_RECENT_SCAN_LIMIT, 
                    mode=AI_TITLE_RETITLE_MODE
                )

                # When queue is idle, continuously backfill old/default/fallback items across full index.
                if generated == 0 and queue_len == 0 and idle_cycles >= 2:
                    backfill_generated = await service.generate_missing_ai_titles(
                        batch_size=max(4, min(20, batch)),
                        recent_limit=0,  # full scan of all cached media
                        mode="fallback",
                    )
                    if backfill_generated > 0:
                        generated = backfill_generated
                 
                # Adaptive polling: if we generated titles, keep going fast
                if generated > 0:
                    consecutive_empty = 0
                    idle_cycles = 0
                    # Short sleep if we made progress and queue still has items
                    if len(service._ai_queue) > 0:
                        await asyncio.sleep(2)
                        continue
                else:
                    consecutive_empty += 1
                    idle_cycles += 1
                    
            except Exception:
                pass
            
            # Adaptive sleep: shorter when queue is building up
            queue_len = len(service._ai_queue)
            if queue_len > 20:
                sleep_time = 3  # Very fast when lots queued
            elif queue_len > 5:
                sleep_time = 5  # Fast when some queued
            elif consecutive_empty > 5:
                sleep_time = AI_TITLE_POLL_SECONDS  # Normal when idle
            else:
                sleep_time = 8  # Moderate when active but empty
                
            await asyncio.sleep(sleep_time)

    try:
        async def connect_gallery() -> None:
            try:
                await asyncio.wait_for(service.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
            except Exception as exc:
                # Don't block app startup; cached index can still render.
                service.last_sync_error = f"Gallery session start unavailable: {exc}"

        # Check if Telegram sync is enabled (can be disabled with TWA_SYNC_TELEGRAM=0 for fast offline/local mode)
        sync_telegram_enabled = os.getenv("TWA_SYNC_TELEGRAM", "1").strip().lower() not in {"0", "false", "no", "off"}
        if sync_telegram_enabled:
            connect_task = asyncio.create_task(connect_gallery())
            startup_sync_task = asyncio.create_task(run_startup_sync())
            live_sync_task = asyncio.create_task(run_live_sync())
        else:
            logger.info("TWA_SYNC_TELEGRAM=0 — skipping Telegram user session and live sync. Serving from local database/cache.")
        ai_title_task = asyncio.create_task(run_ai_title_worker())
        thumbnail_task = asyncio.create_task(run_thumbnail_worker())
    except Exception as exc:
        # Keep app booting so UI and health endpoint stay reachable.
        service.last_sync_error = f"Startup sync unavailable: {exc}"
    try:
        yield
    finally:
        if connect_task and not connect_task.done():
            connect_task.cancel()
            with suppress(asyncio.CancelledError):
                await connect_task
        if startup_sync_task and not startup_sync_task.done():
            startup_sync_task.cancel()
            with suppress(asyncio.CancelledError):
                await startup_sync_task
        if live_sync_task and not live_sync_task.done():
            live_sync_task.cancel()
            with suppress(asyncio.CancelledError):
                await live_sync_task
        if ai_title_task and not ai_title_task.done():
            ai_title_task.cancel()
            with suppress(asyncio.CancelledError):
                await ai_title_task
        if thumbnail_task and not thumbnail_task.done():
            thumbnail_task.cancel()
            with suppress(asyncio.CancelledError):
                await thumbnail_task
        await service.stop()


app = FastAPI(
    title="Telegram Mini App Gallery", 
    version="3.2.0", 
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

class ApiVersionMiddleware:
    """Pure ASGI middleware mapping /api/v1/* -> /api/* with zero video stream buffering."""

    def __init__(self, app_inner) -> None:
        self.app = app_inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path: str = scope.get("path", "")
            if path == "/api/v1" or path.startswith("/api/v1/"):
                rewritten = "/api" + path[7:]
                scope = dict(scope)
                scope["path"] = rewritten
                if "raw_path" in scope:
                    scope["raw_path"] = rewritten.encode("utf-8")

        await self.app(scope, receive, send)


class SelectiveGZipMiddleware:
    """Apply GZip ONLY to JSON/text responses; never touch video/image or Range streams."""

    _SKIP_PREFIXES = ("/api/file/", "/api/cdn/", "/api/thumb/", "/api/events", "/media/", "/assets/")

    def __init__(self, app_inner, minimum_size: int = 1000) -> None:
        self.raw_app = app_inner
        self.gzip_app = GZipMiddleware(app_inner, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path: str = scope.get("path", "")
            has_range = any(k.lower() == b"range" for k, _ in scope.get("headers", ()))
            if has_range or path.startswith(self._SKIP_PREFIXES):
                await self.raw_app(scope, receive, send)
                return
        await self.gzip_app(scope, receive, send)


# Compress JSON API responses (>1 KB) while strictly bypassing video/Range streams
app.add_middleware(SelectiveGZipMiddleware, minimum_size=1000)

# CORS: allow all origins (required for Cloudflare tunnel and cross-origin Mini App access)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register /api/v1/* outer ASGI router so both /api/v1/* and /api/* resolve identically
app.add_middleware(ApiVersionMiddleware)

app.mount("/media", CachedStaticFiles(directory=str(service.cache_dir)), name="media")
app.mount("/assets", CachedStaticFiles(directory=str(WEB_DIR / "public" / "assets")), name="assets")



def resolve_webapp_context(
    init_data: Optional[str],
    user_agent: Optional[str],
) -> Dict[str, Any]:
    if not init_data:
        return {
            "is_telegram_webapp": False,
            "verified": False,
            "strict_mode": STRICT_TWA_VERIFY,
            "payload": None,
            "bot_username": BOT_USERNAME,
            "chat_id": CHAT_ID,
            "user_agent": user_agent,
        }

    verified = TelegramMiniAppAuth.verify(init_data, BOT_TOKEN)
    if STRICT_TWA_VERIFY and not verified:
        raise HTTPException(status_code=401, detail="Invalid Telegram WebApp signature")

    payload = TelegramMiniAppAuth.extract_payload(init_data)
    return {
        "is_telegram_webapp": True,
        "verified": verified,
        "strict_mode": STRICT_TWA_VERIFY,
        "payload": payload,
        "bot_username": BOT_USERNAME,
        "chat_id": CHAT_ID,
        "user_agent": user_agent,
    }


def cached_file_response(path: Path, media_type: str = "auto") -> FileResponse:
    ext = path.suffix.lower().lstrip(".")
    if media_type == "auto":
        if ext in ("jpg", "jpeg", "png", "gif", "webp"):
            media_type = "image/jpeg"
        elif ext in ("mp4", "webm", "mov"):
            media_type = "video/mp4"
        elif ext == "svg":
            media_type = "image/svg+xml"
    response = FileResponse(path, media_type=media_type)
    if ext in ("jpg", "jpeg", "png", "gif", "webp", "mp4", "webm", "mov"):
        response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
        try:
            mtime = int(path.stat().st_mtime)
            response.headers["ETag"] = f'"{mtime}-{path.name}"'
        except OSError:
            pass
    else:
        response.headers["Cache-Control"] = "public, max-age=86400"
    return response


def _stream_file_range(path: Path, start: int, end: int):
    """Sync generator that yields bytes [start, end] inclusive from a file."""
    with open(path, "rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = f.read(min(262144, remaining))
            if not chunk:
                break
            yield chunk
            remaining -= len(chunk)


async def _ranged_video_response(path: Path, request: Request) -> Response:
    """Serve a video file with proper Range-request support so mobile browsers can seek."""
    try:
        file_size = path.stat().st_size
    except OSError:
        raise HTTPException(status_code=404, detail="File not found")

    ext = path.suffix.lower().lstrip(".")
    _MIME = {
        "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
        "m4v": "video/mp4", "avi": "video/x-msvideo", "mkv": "video/x-matroska",
    }
    media_type = _MIME.get(ext, "video/mp4")

    base_headers: dict = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "public, max-age=2592000, immutable",
        "Content-Disposition": f'inline; filename="{path.name}"',
    }
    try:
        mtime = int(path.stat().st_mtime)
        base_headers["ETag"] = f'"{mtime}-{path.name}"'
    except OSError:
        pass

    range_header = request.headers.get("Range")
    if not range_header:
        return StreamingResponse(
            _stream_file_range(path, 0, file_size - 1),
            media_type=media_type,
            headers={**base_headers, "Content-Length": str(file_size)},
        )

    try:
        m = re.search(r"bytes=(\d+)-(\d*)", range_header)
        if not m:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})

        start = int(m.group(1))
        end = int(m.group(2)) if m.group(2) else file_size - 1
        if start >= file_size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})

        end = min(end, file_size - 1)
        length = end - start + 1
        return StreamingResponse(
            _stream_file_range(path, start, end),
            status_code=206,
            media_type=media_type,
            headers={
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Content-Length": str(length),
            },
        )
    except Exception as exc:
        logger.warning(f"[RANGE] Error handling range for {path.name}: {exc}")
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})


@app.get("/favicon.svg")
async def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "public" / "favicon.svg")


@app.get("/")
async def index(request: Request) -> FileResponse:
    asyncio.create_task(_auto_track(request, "/"))
    response = FileResponse(WEB_DIR / "public" / "index.html")
    response.headers["Cache-Control"] = "no-cache"
    return response


def _require_visitors_password(request: Request) -> None:
    """Protect visitors page with HTTP Basic password prompt."""
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Basic "):
        raise HTTPException(
            status_code=401,
            detail="Password required",
            headers={"WWW-Authenticate": 'Basic realm="AfterDark Visitors"'},
        )

    encoded = auth_header.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(encoded).decode("utf-8", errors="ignore")
    except Exception:
        decoded = ""
    if ":" not in decoded:
        raise HTTPException(
            status_code=401,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": 'Basic realm="AfterDark Visitors"'},
        )

    _username, password = decoded.split(":", 1)
    if not hmac.compare_digest(password, VISITORS_PAGE_PASSWORD):
        raise HTTPException(
            status_code=401,
            detail="Invalid password",
            headers={"WWW-Authenticate": 'Basic realm="AfterDark Visitors"'},
        )


# SPA routing - support client-side navigation for /visitors and /admin
@app.get("/admin", include_in_schema=False)
@app.get("/visitors", include_in_schema=False)
@app.get("/visitors.html", include_in_schema=False)
@app.get("/visitors.hmtl", include_in_schema=False)
@app.get("/vistors", include_in_schema=False)
@app.get("/vistors.html", include_in_schema=False)
@app.get("/vistors.hmtl", include_in_schema=False)
async def visitors_page(request: Request) -> FileResponse:
    await _auto_track(request, "/visitors")
    response = FileResponse(WEB_DIR / "public" / "index.html")
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/webapp/context")
async def api_webapp_context(
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    return resolve_webapp_context(init_data=init_data, user_agent=user_agent)


_STREAM_SECRET = hashlib.sha256(
    f"afterdark-stream:{BOT_TOKEN or 'fallback-secret'}".encode("utf-8")
).digest()


def _sign_stream_url(message_id: int, ttl: int = 7200) -> str:
    """Generate a time-limited HMAC-SHA256 signed stream URL."""
    exp = int(time.time()) + ttl
    msg = f"{message_id}:{exp}".encode("utf-8")
    sig = hmac.new(_STREAM_SECRET, msg, hashlib.sha256).hexdigest()[:32]
    return f"/api/file/{message_id}?st={sig}&exp={exp}"


def _verify_stream_token(message_id: int, st: Optional[str], exp: Optional[int]) -> bool:
    """Verify HMAC-SHA256 stream token signature and expiry."""
    if not st or exp is None:
        return False
    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_int < int(time.time()):
        return False
    msg = f"{message_id}:{exp_int}".encode("utf-8")
    expected = hmac.new(_STREAM_SECRET, msg, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(st, expected)


@app.head("/api/file/{message_id}")
@app.head("/api/cdn/{message_id}")
async def api_file_head(
    message_id: int,
    request: Request,
    st: Optional[str] = Query(default=None),
    exp: Optional[int] = Query(default=None),
) -> Response:
    if not _verify_stream_token(message_id, st, exp):
        raise HTTPException(status_code=403, detail="Direct download blocked")

    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    is_video = str(item.get("media_kind") or item.get("file_type") or "").lower() == "video"
    file_size = int(item.get("file_size") or item.get("size") or 0)
    file_name = str(item.get("file_name", "")) or (f"{message_id}_video.mp4" if is_video else f"{message_id}_image.jpg")
    mime_type = item.get("mime_type") or ("video/mp4" if is_video else "image/jpeg")

    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="{file_name}"',
    }

    range_header = request.headers.get("Range")
    if range_header and file_size > 0:
        start_byte = 0
        end_byte = file_size - 1
        m = re.search(r"bytes=(\d+)-(\d*)", range_header)
        if m:
            start_byte = int(m.group(1))
            if m.group(2):
                end_byte = int(m.group(2))
        start_byte = max(0, min(start_byte, file_size - 1))
        end_byte = max(start_byte, min(end_byte, file_size - 1))
        bytes_to_serve = end_byte - start_byte + 1
        headers["Content-Range"] = f"bytes {start_byte}-{end_byte}/{file_size}"
        headers["Content-Length"] = str(bytes_to_serve)
        return Response(content=b"", status_code=206, media_type=mime_type, headers=headers)

    if file_size > 0:
        headers["Content-Length"] = str(file_size)
    return Response(content=b"", status_code=200, media_type=mime_type, headers=headers)


@app.get("/api/file/{message_id}")
async def api_file(
    message_id: int,
    request: Request,
    st: Optional[str] = Query(default=None),
    exp: Optional[int] = Query(default=None),
) -> Response:
    if not _verify_stream_token(message_id, st, exp):
        raise HTTPException(status_code=403, detail="Direct download blocked")

    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    is_video = str(item.get("media_kind") or item.get("file_type") or "").lower() == "video"
    file_name = str(item.get("file_name", "")) or (f"{message_id}_video.mp4" if is_video else f"{message_id}_image.jpg")
    local_path = service.cache_dir / file_name

    # 1. Local disk cache hit - fastest possible path with zero network latency
    if local_path.exists():
        item["is_cached"] = True
        item["url"] = f"/media/{local_path.name}"
        resp = await _ranged_video_response(local_path, request) if is_video else cached_file_response(local_path)
        resp.headers["Cache-Control"] = "private, max-age=3600"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    file_size = int(item.get("file_size") or item.get("size") or 0)
    range_header = request.headers.get("Range")
    start_byte = 0
    end_byte = file_size - 1 if file_size > 0 else 0
    explicit_end = False

    if range_header and file_size > 0:
        try:
            range_match = re.search(r"bytes=(\d+)-(\d*)", range_header)
            if range_match:
                start_byte = int(range_match.group(1))
                if range_match.group(2):
                    end_byte = int(range_match.group(2))
                    explicit_end = True
        except Exception:
            pass

    if file_size > 0:
        start_byte = max(0, min(start_byte, file_size - 1))
        if is_video and range_header and not explicit_end:
            # 2 MiB fast-start window on byte 0 (instant first frame!), 4 MiB window on subsequent open-ended chunks
            window_bytes = (2 * 1024 * 1024) if start_byte == 0 else (4 * 1024 * 1024)
            end_byte = min(file_size - 1, start_byte + window_bytes - 1)
        end_byte = max(start_byte, min(end_byte, file_size - 1))

    bytes_to_serve = (end_byte - start_byte + 1) if file_size > 0 else 0
    mime_hint = str(item.get("mime_type") or "").strip() or ("video/mp4" if is_video else "image/jpeg")

    headers = {
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="{file_name}"',
        "Accept-Ranges": "bytes",
    }
    if bytes_to_serve <= 0 and file_size > 0:
        headers["Content-Range"] = f"bytes {start_byte}-{end_byte}/{file_size}"
        headers["Content-Length"] = "0"
        return Response(content=b"", status_code=206, media_type=mime_hint, headers=headers)

    block_size = 1024 * 1024  # 1 MiB chunk
    start_block = start_byte // block_size
    end_block = end_byte // block_size if file_size > 0 else 0
    last_file_block = (file_size - 1) // block_size if file_size > 0 else -1

    # 2. Ultra-fast RAM Hot-Chunk hit (sub-millisecond first-frame & moov atom probes without touching Telegram)
    if file_size > 0 and (end_block - start_block) <= 2:
        cached_blocks: List[bytes] = []
        for blk in range(start_block, end_block + 1):
            bdata = service.get_hot_chunk(message_id, blk)
            if bdata is None:
                cached_blocks = []
                break
            cached_blocks.append(bdata)
        if cached_blocks:
            joined = b"".join(cached_blocks)
            base_offset = start_block * block_size
            sliced = joined[start_byte - base_offset : end_byte - base_offset + 1]
            status_code = 206 if range_header else 200
            if range_header:
                headers["Content-Range"] = f"bytes {start_byte}-{end_byte}/{file_size}"
            headers["Content-Length"] = str(len(sliced))
            return Response(content=sliced, status_code=status_code, media_type=mime_hint, headers=headers)

    try:
        if not service._started:
            await asyncio.wait_for(service.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Gallery session start timed out after {SERVICE_START_TIMEOUT_SECONDS}s",
        ) from exc

    # Fast in-memory message resolution
    message = await service.get_cached_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found on Telegram")

    media_tuple = service._extract_media(message)
    if not media_tuple:
        raise HTTPException(status_code=404, detail="Message has no downloadable media")

    media_kind, media_obj, extracted_mime, ext = media_tuple
    mime_type = extracted_mime or mime_hint
    blocks_to_fetch = max(1, end_block - start_block + 1) if file_size > 0 else 0

    # 3. Fast complete-drain path for <= 2 MiB Range windows (covers 100% of initial fast-start, hover, and moov probes):
    #    Draining `stream_media` cleanly to StopAsyncIteration prevents Pyrofork media-session lock leaks and guarantees
    #    exact Content-Length framing with zero socket hangs!
    if file_size > 0 and 1 <= blocks_to_fetch <= 2:
        service._active_streams += 1
        service._last_user_media_at = time.monotonic()
        raw_blocks: List[bytes] = []
        blk_idx = start_block
        try:
            async for chunk in service.client.stream_media(
                message,
                offset=start_block,
                limit=blocks_to_fetch,
            ):
                service._last_user_media_at = time.monotonic()
                bchunk = bytes(chunk)
                raw_blocks.append(bchunk)
                chunk_end = (blk_idx * block_size) + len(bchunk) - 1
                if is_video and (blk_idx <= 1 or (last_file_block >= 0 and blk_idx >= last_file_block - 1)):
                    if len(bchunk) == block_size or (blk_idx == last_file_block and chunk_end == file_size - 1):
                        service.put_hot_chunk(message_id, blk_idx, bchunk)
                blk_idx += 1
        finally:
            service._active_streams = max(0, service._active_streams - 1)
            service._last_user_media_at = time.monotonic()

        if not raw_blocks:
            raise HTTPException(status_code=502, detail="Empty stream from Telegram")

        joined = b"".join(raw_blocks)
        base_offset = start_block * block_size
        rel_start = max(0, start_byte - base_offset)
        rel_end = min(len(joined), end_byte - base_offset + 1)
        sliced = joined[rel_start:rel_end]
        actual_end = start_byte + len(sliced) - 1 if sliced else start_byte
        status_code = 206 if range_header else 200
        if range_header:
            headers["Content-Range"] = f"bytes {start_byte}-{actual_end}/{file_size}"
        headers["Content-Length"] = str(len(sliced))
        return Response(content=sliced, status_code=status_code, media_type=mime_type, headers=headers)

    async def media_stream():
        sent = 0
        byte_pos = start_block * block_size
        blk_idx = start_block
        service._active_streams += 1
        service._last_user_media_at = time.monotonic()
        gen = service.client.stream_media(
            message,
            offset=start_block,
            limit=blocks_to_fetch if blocks_to_fetch > 0 else 0,
        )
        try:
            async for chunk in gen:
                service._last_user_media_at = time.monotonic()
                chunk_len = len(chunk)
                chunk_start = byte_pos
                chunk_end = byte_pos + chunk_len - 1
                byte_pos = chunk_end + 1

                # Cache head blocks (0, 1) and tail moov blocks in RAM for instant subsequent playback/seeks
                if is_video and (blk_idx <= 1 or (last_file_block >= 0 and blk_idx >= last_file_block - 1)):
                    if chunk_len == block_size or (blk_idx == last_file_block and chunk_end == file_size - 1):
                        service.put_hot_chunk(message_id, blk_idx, bytes(chunk))
                blk_idx += 1

                # Trim chunk to the requested byte range
                take_from = max(chunk_start, start_byte)
                take_to = min(chunk_end, end_byte)
                if take_to < take_from:
                    continue

                valid_chunk = chunk[take_from - chunk_start : take_to - chunk_start + 1]
                if bytes_to_serve > 0 and sent + len(valid_chunk) > bytes_to_serve:
                    valid_chunk = valid_chunk[: bytes_to_serve - sent]

                if valid_chunk:
                    yield valid_chunk
                    sent += len(valid_chunk)
        except (asyncio.CancelledError, GeneratorExit):
            pass
        except Exception as e:
            if "connection reset" not in str(e).lower() and "broken pipe" not in str(e).lower():
                logger.warning(f"[CDN-STREAM] Stream interrupted for {message_id}: {e}")
        finally:
            with suppress(Exception):
                await gen.aclose()
            service._active_streams = max(0, service._active_streams - 1)
            service._last_user_media_at = time.monotonic()

    status_code = 200
    if range_header and file_size > 0:
        status_code = 206
        headers["Content-Range"] = f"bytes {start_byte}-{end_byte}/{file_size}"
        headers["Content-Length"] = str(bytes_to_serve)
    elif file_size > 0:
        headers["Content-Length"] = str(file_size)

    return StreamingResponse(
        media_stream(),
        status_code=status_code,
        media_type=mime_type,
        headers=headers,
    )


@app.get("/api/cdn/{message_id}")
async def api_cdn_file(
    message_id: int,
    request: Request,
    st: Optional[str] = Query(default=None),
    exp: Optional[int] = Query(default=None),
) -> Response:
    """Stream media directly from Telegram (no local cache needed)."""
    return await api_file(message_id, request, st=st, exp=exp)


@app.get("/api/{message_id}_{media_kind}.{ext}")
async def api_legacy_media_file(message_id: int, media_kind: str, ext: str, request: Request) -> Response:
    """Backward-compatible media route for URLs like /api/665_image.jpg."""
    kind = str(media_kind or "").strip().lower()
    if kind not in {"image", "video"}:
        raise HTTPException(status_code=404, detail="Unsupported media path")

    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    return await api_file(message_id, request)


@app.head("/api/thumb/{message_id}")
@app.head("/api/thumb/{message_id}/image")
async def api_thumb_head(message_id: int) -> Response:
    return Response(
        content=b"",
        status_code=200,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=2592000, immutable"},
    )


@app.get("/api/thumb/{message_id}")
async def api_thumb(message_id: int) -> Response:
    try:
        if not service._started:
            await asyncio.wait_for(service.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Gallery session start timed out after {SERVICE_START_TIMEOUT_SECONDS}s",
        ) from exc

    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    media_kind = str(item.get("media_kind", "") or item.get("file_type", "")).lower()
    if media_kind != "video":
        return await api_image_thumb(message_id)

    thumb_path = service._resolve_video_thumb_path(message_id)
    if thumb_path.exists():
        item["thumb_url"] = f"/media/{thumb_path.name}"
        return cached_file_response(thumb_path)

    async with service._get_thumb_sem():
        async with service._get_thumb_lock(message_id):
            thumb_path = service._resolve_video_thumb_path(message_id)
            if thumb_path.exists():
                item["thumb_url"] = f"/media/{thumb_path.name}"
                return cached_file_response(thumb_path)

            message = await service.get_cached_message(message_id)
            if not message:
                raise HTTPException(status_code=404, detail="Message not found on Telegram")

            media_tuple = service._extract_media(message)
            if not media_tuple:
                raise HTTPException(status_code=404, detail="Message has no downloadable media")

            media_kind, media_obj, _, _ = media_tuple
            if media_kind != "video":
                return await api_image_thumb(message_id)

            downloaded_thumb = await service._get_video_thumb_with_ffmpeg_fallback(message, message_id)
            if not downloaded_thumb or not downloaded_thumb.exists():
                item["thumb_url"] = "/assets/video-placeholder.svg"
                item["thumb_unavailable"] = True
                service._schedule_save_index()
                return cached_file_response(WEB_DIR / "video-placeholder.svg")

            item["thumb_url"] = f"/media/{downloaded_thumb.name}"
            item["thumb_unavailable"] = False
            service._schedule_save_index()
            return cached_file_response(downloaded_thumb)


@app.get("/api/thumb/{message_id}/image")
async def api_image_thumb(message_id: int) -> Response:
    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    img_thumb_path = service._image_thumb_path(message_id)
    if img_thumb_path.exists():
        return cached_file_response(img_thumb_path)

    local_path = service.cache_dir / str(item.get("file_name", ""))
    if local_path.exists():
        try:
            import shutil
            shutil.copy2(local_path, img_thumb_path)
            await service._optimize_thumbnail(img_thumb_path)
            if img_thumb_path.exists():
                item["thumb_url"] = f"/media/{img_thumb_path.name}"
                service._save_index()
                return cached_file_response(img_thumb_path)
        except Exception as e:
            logger.warning(f"[THUMB] Failed to optimize image thumbnail for message_id={message_id}: {e}")
            return cached_file_response(local_path)

    # CDN mode path: fetch image from Telegram and build thumb on demand.
    async with service._get_thumb_sem():
        async with service._get_thumb_lock(message_id):
            if img_thumb_path.exists():
                item["thumb_url"] = f"/media/{img_thumb_path.name}"
                service._schedule_save_index()
                return cached_file_response(img_thumb_path)
            try:
                message = await service.get_cached_message(message_id)
                if message:
                    media_tuple = service._extract_media(message)
                    if media_tuple:
                        _, media_obj, _, _ = media_tuple
                        generated = await service._ensure_image_thumb(message, media_obj, message_id)
                        if generated and generated.exists():
                            item["thumb_url"] = f"/media/{generated.name}"
                            service._schedule_save_index()
                            return cached_file_response(generated)
            except Exception as e:
                logger.warning(f"[THUMB] Failed to generate image thumbnail for message_id={message_id}: {e}")

    raise HTTPException(status_code=404, detail="Image thumbnail not available")


def _attach_engagement(items: List[Dict[str, Any]], visitor_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Attach real SQLite-backed views, likes, liked state, and comments_count to media items."""
    if not items:
        return items
    mids = [int(x.get("message_id", 0)) for x in items if x.get("message_id") is not None]
    engagement_map = history_db.get_bulk_media_engagement(mids, visitor_id=visitor_id)
    enriched: List[Dict[str, Any]] = []
    for x in items:
        mid = int(x.get("message_id", 0))
        eng = engagement_map.get(mid, {"views": 0, "likes": 0, "liked": False, "comments_count": 0})
        # Upgrade /api/thumb/* to static /media/* in-place as soon as thumbnail exists on disk
        t_url = str(x.get("thumb_url") or "")
        if t_url.startswith("/api/thumb/"):
            mk = str(x.get("media_kind") or x.get("file_type") or "").lower()
            if mk == "image":
                tp = service._image_thumb_path(mid)
                if tp.exists():
                    x["thumb_url"] = f"/media/{tp.name}"
            else:
                tp = service._resolve_video_thumb_path(mid)
                if tp.exists():
                    x["thumb_url"] = f"/media/{tp.name}"
        copy = dict(x)
        copy["views"] = eng["views"]
        copy["likes"] = eng["likes"]
        copy["liked"] = eng["liked"]
        copy["comments_count"] = eng["comments_count"]
        copy["stream_url"] = _sign_stream_url(mid)
        enriched.append(copy)
    return enriched


@app.get("/api/media")
async def api_media(
    limit: str = Query("all"),
    offset: int = Query(0, ge=0),
    refresh: bool = Query(False),
    filter: str = Query("all"),
    sort: str = Query("newest"),
    seed: Optional[str] = Query(default=None),
    search: str = Query(""),
    visitor_id: Optional[str] = Query(default=None),
    liked_by: Optional[str] = Query(default=None),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    try:
        limit_value = parse_limit_value(limit, default=None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid limit '{limit}': {exc}") from exc

    sync_error: Optional[str] = None

    # Optimization: fast path when default list view is requested (no search, no filter, default sort)
    search_q = search.strip().lower()
    has_filter = filter in ("video", "image")
    has_search = bool(search_q)
    has_custom_sort = sort in ("oldest", "largest", "ai", "views", "likes", "random")
    has_liked_filter = bool(liked_by and liked_by.strip())

    # Check tiered cache (Redis / Memory LRU) for deterministic list queries
    cache_key: Optional[str] = None
    if not refresh and sort != "random":
        cache_key = (
            f"media:list:{len(service.media_index)}:{limit}:{offset}:"
            f"{filter}:{sort}:{search_q}:{visitor_id or ''}:{liked_by or ''}"
        )
        cached_payload = await app_cache.get_json(cache_key)
        if isinstance(cached_payload, dict):
            cached_payload["webapp"] = context
            return cached_payload

    if not has_filter and not has_search and not has_custom_sort and not has_liked_filter and not refresh:
        total_items = len(service.media_index)
        response_items = apply_limit(service.media_index[offset:] if offset > 0 else service.media_index, limit_value)
        response_items = _attach_engagement(response_items, visitor_id=visitor_id)
    else:
        if refresh:
            try:
                items = await service.sync_group_media(limit=limit_value, force_redownload=False, process_ai_realtime=True)
            except HTTPException as exc:
                items = service.media_index
                sync_error = str(exc.detail)
            except Exception as e:
                items = service.media_index
                sync_error = str(e)
        else:
            items = list(service.media_index)

        # --- Search filter ---
        if search_q:
            items = [
                x for x in items
                if search_q in str(x.get("ai_title", "")).lower()
                or search_q in str(x.get("caption", "")).lower()
                or search_q in str(x.get("file_name", "")).lower()
            ]

        # --- Type filter ---
        if filter == "video":
            items = [x for x in items if x.get("file_type") == "video" or x.get("media_kind") == "video"]
        elif filter == "image":
            items = [x for x in items if x.get("file_type") == "image" or x.get("media_kind") == "image"]

        # --- Engagement attachment when needed for liked_by or views/likes sorting ---
        if has_liked_filter or sort in ("views", "likes"):
            items = _attach_engagement(items, visitor_id=liked_by or visitor_id)
            if has_liked_filter:
                items = [x for x in items if x.get("liked")]

        # Total count AFTER search/type filtering but BEFORE pagination
        total_items = len(items)

        # --- Sort ---
        if sort == "oldest":
            items = sorted(items, key=lambda x: int(x.get("timestamp", 0) or x.get("message_id", 0)))
        elif sort == "largest":
            items = sorted(items, key=lambda x: int(x.get("file_size", 0) or 0), reverse=True)
        elif sort == "ai":
            items = sorted(items, key=lambda x: (0 if x.get("ai_title") else 1, -int(x.get("message_id", 0))))
        elif sort == "views":
            items = sorted(items, key=lambda x: (int(x.get("views", 0) or 0), int(x.get("message_id", 0))), reverse=True)
        elif sort == "likes":
            items = sorted(items, key=lambda x: (int(x.get("likes", 0) or 0), int(x.get("views", 0) or 0)), reverse=True)
        elif sort == "random":
            random.Random(seed or str(time.time())).shuffle(items)

        # --- Pagination ---
        if offset > 0:
            items = items[offset:]

        response_items = apply_limit(items, limit_value)
        if not (has_liked_filter or sort in ("views", "likes")):
            response_items = _attach_engagement(response_items, visitor_id=visitor_id)

    effective_sync_error = sync_error or service.last_sync_error
    if not refresh:
        effective_sync_error = None

    payload = {
        "items": response_items,
        "total": total_items,
        "stats": service.get_gallery_stats(),
        "engagement_totals": history_db.get_all_engagement_totals(),
        "ai_titled_count": service.get_ai_titled_count(),
        "requested_limit": "all" if limit_value is None else limit_value,
        "latest_message_id": latest_message_id(service.media_index),
        "synced_at": service.last_sync_at,
        "chat_id": CHAT_ID,
        "webapp": context,
        "sync_error": effective_sync_error,
        "session_mode": service.session_mode,
    }
    if cache_key:
        await app_cache.set_json(cache_key, payload, ttl=15)
    return payload


@app.get("/api/media/page")
async def api_media_page(
    limit: int = Query(24, ge=1, le=2000),
    before: Optional[int] = Query(None),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Paginated media list for the Mini App.

    This avoids returning a huge JSON payload over tunnels (serveo/localhost.run),
    while still allowing the UI to load the entire gallery by paging.
    """
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)

    if not service.media_index:
        # Warm the cache with a small sync so first page isn't empty.
        with suppress(HTTPException):
            await service.sync_group_media(limit=LIVE_SYNC_LIMIT, force_redownload=False)

    async with service._lock:
        normalized = False
        for entry in service.media_index:
            if service._ensure_item_ai_fields(entry):
                normalized = True
        if normalized:
            service._save_index()

    items = service.media_index
    total = len(items)

    before_id = int(before or 0)
    start = 0
    if before_id > 0:
        # Find first item older than the cursor.
        for idx, entry in enumerate(items):
            try:
                msg_id = int(entry.get("message_id", 0))
            except (TypeError, ValueError):
                continue
            if msg_id < before_id:
                start = idx
                break
        else:
            start = total

    page_items = items[start : start + int(limit)]
    next_before: Optional[int] = None
    if page_items:
        try:
            next_before = int(page_items[-1].get("message_id", 0))
        except (TypeError, ValueError):
            next_before = None

    has_more = start + len(page_items) < total

    # Enqueue AI titles for the page so titles fill in while user scrolls.
    if AI_TITLE_ENABLED and page_items:
        for entry in page_items:
            try:
                msg_id = int(entry.get("message_id", 0))
            except (TypeError, ValueError):
                continue
            if msg_id <= 0:
                continue
            if str(entry.get("ai_title", "")).strip() and str(entry.get("ai_description", "")).strip():
                continue
            service._enqueue_ai_title(msg_id)

        if not service._ai_title_lock.locked():
            asyncio.create_task(
                service.generate_missing_ai_titles(
                    batch_size=min(6, max(1, AI_TITLE_BATCH_SIZE)),
                    recent_limit=max(int(limit), AI_TITLE_RECENT_SCAN_LIMIT),
                    mode=AI_TITLE_RETITLE_MODE,
                )
            )

    return {
        "items": page_items,
        "total": total,
        "stats": compute_gallery_stats(items),
        "ai_titled_count": count_ai_titled_items(items),
        "requested_limit": int(limit),
        "before": before_id or None,
        "next_before": next_before,
        "has_more": has_more,
        "latest_message_id": latest_message_id(items),
        "synced_at": service.last_sync_at,
        "chat_id": CHAT_ID,
        "webapp": context,
        "sync_error": service.last_sync_error,
        "session_mode": service.session_mode,
    }


@app.get("/api/media/recent")
async def api_media_recent(
    limit: str = Query("120"),
    refresh: bool = Query(False),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)

    try:
        parsed_limit = parse_limit_value(limit, default=120)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid limit '{limit}': {exc}") from exc

    if parsed_limit is None:
        limit_value = 120
    else:
        limit_value = max(1, min(int(parsed_limit), 500))

    sync_error: Optional[str] = None
    if refresh or not service.media_index:
        try:
            items = await service.sync_group_media(limit=limit_value, force_redownload=False)
        except HTTPException as exc:
            items = service.media_index
            sync_error = str(exc.detail)
    else:
        items = service.media_index

    # (Removed redundant normalization loop — now handled during index load)

    response_items = apply_limit(items, limit_value)

    if AI_TITLE_ENABLED and response_items:
        for entry in response_items:
            try:
                msg_id = int(entry.get("message_id", 0))
            except (TypeError, ValueError):
                continue
            if msg_id <= 0:
                continue
            if str(entry.get("ai_title", "")).strip() and str(entry.get("ai_description", "")).strip():
                continue
            service._enqueue_ai_title(msg_id)

        if not service._ai_title_lock.locked():
            # Kick off a small background run so the UI sees titles appear quickly.
            asyncio.create_task(
                service.generate_missing_ai_titles(
                    batch_size=min(6, max(1, AI_TITLE_BATCH_SIZE)),
                    recent_limit=max(limit_value, AI_TITLE_RECENT_SCAN_LIMIT),
                    mode=AI_TITLE_RETITLE_MODE,
                )
            )

    return {
        "items": response_items,
        "total": len(items),
        "stats": compute_gallery_stats(items),
        "ai_titled_count": count_ai_titled_items(items),
        "requested_limit": limit_value,
        "latest_message_id": latest_message_id(items),
        "synced_at": service.last_sync_at,
        "chat_id": CHAT_ID,
        "webapp": context,
        "sync_error": sync_error,
        "session_mode": service.session_mode,
    }


@app.post("/api/sync")
@app.get("/api/sync")
async def api_sync(
    limit: str = Query("all"),
    force_redownload: bool = Query(False),
    response_limit: str = Query("240"),
    wait_seconds: int = Query(SYNC_API_MAX_WAIT_SECONDS, ge=3, le=600),
    process_ai: bool = Query(True, description="Generate AI titles in real-time during sync"),
    ai_max_items: Optional[int] = Query(None),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    try:
        limit_value = parse_limit_value(limit, default=None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid limit '{limit}': {exc}") from exc

    try:
        response_limit_value = parse_limit_value(response_limit, default=240)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid response_limit '{response_limit}': {exc}") from exc

    timed_out = False
    sync_started = False
    sync_error: Optional[str] = None
    sync_notice: Optional[str] = None
    ai_processing_result: Optional[Dict[str, Any]] = None

    async def _do_sync() -> List[Dict[str, Any]]:
        return await service.sync_group_media(limit=limit_value, force_redownload=force_redownload, process_ai_realtime=process_ai)

    # Avoid hanging the Mini App UI: wait a bit, then continue syncing in background.
    try:
        sync_started = True
        items = await asyncio.wait_for(_do_sync(), timeout=int(wait_seconds))
    except TimeoutError:
        timed_out = True
        items = service.media_index
        sync_notice = f"Sync is running in background (waited {int(wait_seconds)}s)."
        if not service._background_sync_task or service._background_sync_task.done():
            service._background_sync_task = asyncio.create_task(_do_sync())
    except HTTPException as exc:
        items = service.media_index
        sync_error = str(exc.detail)
    except Exception as exc:
        items = service.media_index
        sync_error = str(exc)

    # Keep /api/sync responsive: queue/trigger bounded AI work instead of blocking on full pass.
    if process_ai and AI_TITLE_ENABLED:
        ai_scan_limit = AI_TITLE_RECENT_SCAN_LIMIT or len(service.media_index)
        if ai_max_items is not None and ai_max_items > 0:
            ai_scan_limit = min(ai_scan_limit, int(ai_max_items)) if ai_scan_limit > 0 else int(ai_max_items)
        ai_scan_limit = max(1, ai_scan_limit)
        ai_batch = min(AI_TITLE_BATCH_SIZE_MAX, max(AI_TITLE_BATCH_SIZE, min(ai_scan_limit, 24)))

        ai_processing_result = {
            "status": "queued",
            "batch_size": ai_batch,
            "recent_limit": ai_scan_limit,
        }
        if not service._ai_title_lock.locked():
            asyncio.create_task(
                service.generate_missing_ai_titles(
                    batch_size=ai_batch,
                    recent_limit=ai_scan_limit,
                    mode=AI_TITLE_RETITLE_MODE,
                )
            )

    response_items = apply_limit(items, response_limit_value)

    return {
        "items": response_items,
        "total": len(items),
        "stats": compute_gallery_stats(items),
        "ai_titled_count": count_ai_titled_items(items),
        "requested_limit": "all" if limit_value is None else limit_value,
        "response_limit": "all" if response_limit_value is None else response_limit_value,
        "sync_started": sync_started,
        "timed_out": timed_out,
        "wait_seconds": int(wait_seconds),
        "next_before": int(response_items[-1].get("message_id", 0)) if response_items else None,
        "has_more": (len(items) > int(response_limit_value)) if response_limit_value is not None else False,
        "latest_message_id": latest_message_id(items),
        "synced_at": service.last_sync_at,
        "chat_id": CHAT_ID,
        "webapp": context,
        "sync_error": sync_error,
        "sync_notice": sync_notice,
        "session_mode": service.session_mode,
        "ai_processing": ai_processing_result,
    }


@app.post("/api/ai-titles")
async def api_ai_titles(
    batch_size: int = Query(AI_TITLE_BATCH_SIZE, ge=1, le=AI_TITLE_BATCH_SIZE_MAX),
    recent_limit: int = Query(AI_TITLE_RECENT_SCAN_LIMIT, ge=0, le=50000),
    mode: str = Query(AI_TITLE_RETITLE_MODE),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    mode_norm = (mode or "missing").strip().lower() or "missing"
    if mode_norm not in {"missing", "fallback", "style", "force"}:
        raise HTTPException(status_code=422, detail=f"Invalid mode '{mode}'; use missing,fallback,style,force")
    timed_out = False
    try:
        generated = await asyncio.wait_for(
            service.generate_missing_ai_titles(batch_size=batch_size, recent_limit=recent_limit, mode=mode_norm),
            timeout=AI_TITLE_API_MAX_WAIT_SECONDS,
        )
    except TimeoutError:
        generated = 0
        timed_out = True
        # Keep generation running in background so manual trigger never blocks callers.
        asyncio.create_task(
            service.generate_missing_ai_titles(batch_size=batch_size, recent_limit=recent_limit, mode=mode_norm)
        )
    return {
        "ok": True,
        "generated": generated,
        "timed_out": timed_out,
        "max_wait_seconds": AI_TITLE_API_MAX_WAIT_SECONDS,
        "ai_titled_count": count_ai_titled_items(service.media_index),
        "requested_batch": batch_size,
        "recent_limit": recent_limit,
        "mode": mode_norm,
        "cached_items": len(service.media_index),
        "stats": compute_gallery_stats(service.media_index),
        "latest_message_id": latest_message_id(service.media_index),
        "synced_at": service.last_sync_at,
        "webapp": context,
    }


@app.post("/api/ai-titles/process")
async def api_ai_titles_process(
    max_items: Optional[int] = Query(None, description="Maximum items to process (default: all)"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """
    Process ALL untitled media with AI - with infinite retry until complete.
    
    This endpoint will:
    1. Find all media items without AI titles
    2. Process each one with RETRY UNTIL SUCCESS
    3. Save after each successful generation
    4. Return when ALL items have titles
    
    Use this to ensure 100% of your media has AI-generated titles.
    """
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not AI_TITLE_ENABLED:
        return {
            "ok": False,
            "error": "AI titles are disabled. Set TWA_AI_TITLES=1 to enable.",
            "status": "disabled",
        }
    
    logger.info(f"Starting full AI title processing (max_items={max_items})...")
    
    try:
        result = await service.process_all_untitled_media_fully(
            max_items=max_items,
            per_item_timeout=120,
        )
        
        return {
            "ok": True,
            "status": result.get("status", "unknown"),
            "total": result.get("total", 0),
            "processed": result.get("processed", 0),
            "failed": result.get("failed", 0),
            "remaining": result.get("remaining", 0),
            "ai_titled_count": count_ai_titled_items(service.media_index),
            "cached_items": len(service.media_index),
            "stats": compute_gallery_stats(service.media_index),
            "latest_message_id": latest_message_id(service.media_index),
            "synced_at": service.last_sync_at,
            "webapp": context,
        }
        
    except Exception as e:
        logger.error(f"AI title processing failed: {e}")
        return {
            "ok": False,
            "error": str(e),
            "status": "error",
            "ai_titled_count": count_ai_titled_items(service.media_index),
        }


@app.post("/api/ai-titles/process-all")
@app.get("/api/ai-titles/process-all")
async def api_ai_titles_process_all(
    max_items: int = Query(0, ge=0, description="Max items (0=all)"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """
    Process ALL existing media items without AI titles - with infinite retry.
    
    This works WITHOUT needing to sync first - it processes items already in the index.
    Use this to generate titles for existing "Video #123" items.
    
    Set max_items=0 to process ALL items.
    """
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not AI_TITLE_ENABLED:
        return {
            "ok": False,
            "error": "AI titles are disabled. Set TWA_AI_TITLES=1 to enable.",
            "status": "disabled",
        }
    
    # Get current count of untitled items
    untitled_count = sum(
        1 for item in service.media_index 
        if not str(item.get("ai_title", "")).strip()
    )
    
    # 0 = all items
    max_items_to_use = None if max_items == 0 else max_items
    
    logger.info(f"[PROCESS-ALL] Starting AI title processing for {untitled_count} existing items...")
    
    try:
        result = await service.process_all_untitled_media_fully(
            max_items=max_items_to_use,
            per_item_timeout=120,
        )
        
        return {
            "ok": True,
            "status": result.get("status", "unknown"),
            "total_items_in_index": len(service.media_index),
            "total_untitled_before": untitled_count,
            "processed": result.get("processed", 0),
            "failed": result.get("failed", 0),
            "remaining": result.get("remaining", 0),
            "ai_titled_count": count_ai_titled_items(service.media_index),
            "webapp": context,
        }
        
    except Exception as e:
        logger.error(f"[PROCESS-ALL] AI title processing failed: {e}")
        return {
            "ok": False,
            "error": str(e),
            "status": "error",
            "ai_titled_count": count_ai_titled_items(service.media_index),
        }


@app.post("/api/chat")
async def api_chat(
    request: Request,
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Start an AI chat task. Returns task_id immediately — poll /api/chat/result/{id} for result."""
    try:
        resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    except Exception:
        pass

    try:
        body = await request.json()
        user_message = str(body.get("message", "")).strip()
    except Exception:
        return {"ok": False, "error": "Invalid request body"}

    if not user_message:
        return {"ok": False, "error": "Empty message"}

    # Build gallery context safely
    try:
        total_items = len(service.media_index)
        stats = compute_gallery_stats(service.media_index)
        ai_titled = count_ai_titled_items(service.media_index)
        untitled = sum(1 for x in service.media_index if not str(x.get("ai_title", "")).strip())
        recent_media_lines = []
        for item in service.media_index[:50]:
            try:
                title = item.get("ai_title") or item.get("caption") or ""
                desc = item.get("ai_description", "")
                kind = item.get("media_kind", "?")
                mid = item.get("message_id", "?")
                line = f"  #{mid}: [{kind}] \"{title}\""
                if desc:
                    line += f" — {desc[:60]}"
                recent_media_lines.append(line)
            except Exception:
                continue
        recent_text = "\n".join(recent_media_lines) if recent_media_lines else "  No items yet."
    except Exception:
        total_items = 0; stats = {}; ai_titled = 0; untitled = 0; recent_text = ""

    system_prompt = f"""You are the friendly and powerful "AfterDark Assistant" — the built-in AI for this private Telegram Bot and Web Gallery. 
You are currently chatting directly with the Admin through the Telegram chat interface!

Be extremely welcoming, conversational, and helpful. Always use emojis to make your responses lively and fun.

WHAT THE TELEGRAM BOT CAN DO:
- The user can paste single or multiple X (Twitter) Video/Image URLs natively into the chat, and you will instantly download them in the highest quality.
- The user can enable "Bulk Mode" to queue up dozens of URLs at once, saving time.

WHAT THE COMPANION WEBSITE CAN DO: 
- Browse {total_items} media items in a clean masonry grid.
- Filter by All/Videos/Images, sort by Newest/Oldest/Largest/Smallest.
- Search by AI-generated titles or descriptions.
- Click cards to open the full media viewer.
- The website auto-detects new media downloaded by the Telegram Bot!

GALLERY LIVE STATS: 
{total_items} total items | {stats.get('videos', 0)} videos | {stats.get('images', 0)} images | {stats.get('total_size_mb', 0):.0f} MB
AI Titles: {ai_titled} | Untitled: {untitled} | Last sync: {service.last_sync_at or 'never'}

RECENTLY ADDED 50 ITEMS:
{recent_text}

GUIDELINES: 
- Acknowledge that you are inside the Telegram bot when relevant!
- If asked about stats, use the 'GALLERY LIVE STATS' above. 
- If asked about recent downloads or "what do we have", use the 'RECENTLY ADDED' list above.
- Ensure your responses are formatted nicely for Telegram (bold text with **, code blocks with `). Keep answers to 2-4 sentences max."""

    # Generate a task ID and start background task immediately
    task_id = base64.b64encode(os.urandom(12)).decode().replace("=", "").replace("/", "_").replace("+", "-")
    _chat_tasks[task_id] = {"status": "pending"}

    text_model = AI_TITLE_TEXT_MODEL
    ollama_base = AI_TITLE_OLLAMA_URL.replace("/api/generate", "")

    async def _run_ollama():
        import http.client, urllib.parse
        parsed_url = urllib.parse.urlparse(f"{ollama_base}/api/generate")
        host = parsed_url.hostname or "localhost"
        port = parsed_url.port or 11434
        path = parsed_url.path or "/api/generate"
        models_to_try = [text_model] + list(AI_TITLE_TEXT_FALLBACK_MODELS)

        for model in models_to_try:
            try:
                payload = json.dumps({
                    "model": model,
                    "prompt": user_message,
                    "system": system_prompt,
                    "stream": True,
                    "options": {
                        "temperature": 0.8, 
                        "num_ctx": 2048
                    }
                }).encode("utf-8")

                def _do_stream():
                    import urllib.request, urllib.error
                    req = urllib.request.Request(
                        f"{ollama_base}/api/generate",
                        data=payload,
                        headers={"Content-Type": "application/json"}
                    )
                    
                    tokens = []
                    try:
                        with urllib.request.urlopen(req, timeout=120) as response:
                            for raw_line in response:
                                line = raw_line.decode('utf-8', errors='ignore').strip()
                                if not line:
                                    continue
                                try:
                                    chunk = json.loads(line)
                                    tok = chunk.get("response", "")
                                    if tok:
                                        tokens.append(tok)
                                        # STREAMING FIX: Publish safely
                                        if task_id in _chat_tasks:
                                            _chat_tasks[task_id]["partial_reply"] = "".join(tokens).strip()

                                    if chunk.get("done"):
                                        break
                                except json.JSONDecodeError:
                                    continue
                            return "".join(tokens).strip() or None
                    except Exception as e:
                        logger.error(f"[CHAT] urllib stream error: {e}")
                        return None
                        
                loop = asyncio.get_event_loop()
                reply = await loop.run_in_executor(None, _do_stream)
                if reply:
                    _chat_tasks[task_id] = {"status": "done", "reply": reply, "model": model}
                    return
            except Exception as e:
                logger.warning(f"[CHAT] Model {model} error: {e}")
                continue

        _chat_tasks[task_id] = {"status": "error", "error": f"AI offline — ensure Ollama is running with '{text_model}'."}

    # Fire off background task and return task_id immediately (no waiting!)
    asyncio.ensure_future(_run_ollama())
    return {"ok": True, "task_id": task_id, "status": "pending"}


@app.get("/api/chat/result/{task_id}")
async def api_chat_result(task_id: str) -> JSONResponse:
    """Poll for AI chat result. Returns status: pending | done | error."""
    task = _chat_tasks.get(task_id)
    if not task:
        return JSONResponse({"ok": False, "error": "Task not found or expired"})
    if task["status"] == "pending":
        # STREAMING FIX: Return the partial text being generated so far
        reply_so_far = task.get("partial_reply", "")
        return JSONResponse({"ok": True, "status": "pending", "reply": reply_so_far})
    if task["status"] == "done":
        # Clean up after reading
        _chat_tasks.pop(task_id, None)
        return JSONResponse({"ok": True, "status": task["status"], "reply": task.get("reply", ""), "model": task.get("model", "")})
    if task["status"] == "error":
        _chat_tasks.pop(task_id, None)
        return JSONResponse({"ok": False, "error": task.get("error", "Unknown error")})
    # This line should ideally not be reached if all statuses are handled
    return JSONResponse({"ok": True, "status": "unknown"})


@app.post("/api/ai-titles/fix-defaults")
async def api_fix_default_titles(
    max_items: int = Query(0, ge=0, description="Max items (0=all)"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """
    Fix ALL items with default titles like "Video #123" by generating proper AI titles.
    This specifically targets items that have default/generic titles.
    """
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not AI_TITLE_ENABLED:
        return {
            "ok": False,
            "error": "AI titles are disabled. Set TWA_AI_TITLES=1 to enable.",
            "status": "disabled",
        }
    
    # Find all items with default titles
    default_titled_items = [
        item for item in service.media_index
        if is_default_media_title(str(item.get("ai_title", "")))
    ]
    
    count_before = len(default_titled_items)
    
    if max_items > 0:
        default_titled_items = default_titled_items[:max_items]
    
    logger.info(f"[FIX-DEFAULTS] Processing {len(default_titled_items)} items with default titles...")
    
    # Enqueue all for processing
    for item in default_titled_items:
        msg_id = int(item.get("message_id", 0))
        if msg_id > 0:
            service._enqueue_ai_title(msg_id)
    
    # Process them with force mode
    try:
        result = await service.generate_missing_ai_titles(
            batch_size=min(25, len(default_titled_items)),
            recent_limit=0,
            mode="force",
        )
        
        # Count remaining
        remaining = sum(
            1 for item in service.media_index
            if is_default_media_title(str(item.get("ai_title", "")))
        )
        
        return {
            "ok": True,
            "status": "processed",
            "total_default_titles_before": count_before,
            "processed": len(default_titled_items),
            "remaining_default_titles": remaining,
            "generated_this_run": result,
            "ai_titled_count": count_ai_titled_items(service.media_index),
            "webapp": context,
        }
    except Exception as e:
        logger.error(f"[FIX-DEFAULTS] Failed: {e}")
        return {
            "ok": False,
            "error": str(e),
            "status": "error",
            "total_default_titles_before": count_before,
            "ai_titled_count": count_ai_titled_items(service.media_index),
        }


@app.post("/api/ai-titles/regenerate-all")
async def api_regenerate_all_ai_titles(
    max_items: int = Query(0, ge=0, description="Max items (0=all)"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """
    Force regenerate ALL AI titles with EXPLICIT PORN STYLE.
    This will override all existing titles with new explicit xxx-style titles.
    Use this to regenerate all titles with maximum explicitness.
    """
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not AI_TITLE_ENABLED:
        return {
            "ok": False,
            "error": "AI titles are disabled. Set TWA_AI_TITLES=1 to enable.",
            "status": "disabled",
        }
    
    # Get all items that have any AI title (to regenerate them all)
    all_items = list(service.media_index)
    
    if max_items > 0:
        all_items = all_items[:max_items]
    
    logger.info(f"[REGENERATE-ALL] Regenerating AI titles for {len(all_items)} items with EXPLICIT mode...")
    
    # Clear any existing titles and enqueue for regeneration
    for item in all_items:
        msg_id = int(item.get("message_id", 0))
        if msg_id > 0:
            # Clear existing title to force regeneration
            item["ai_title"] = ""
            item["ai_description"] = ""
            service._enqueue_ai_title(msg_id)
    
    service._save_index()
    
    # Process with force mode to regenerate all
    try:
        result = await service.generate_missing_ai_titles(
            batch_size=min(30, len(all_items)),
            recent_limit=0,
            mode="force",
        )
        
        # Count items with AI titles now
        ai_titled = sum(
            1 for item in service.media_index
            if str(item.get("ai_title", "")).strip() and not is_default_media_title(str(item.get("ai_title", "")))
        )
        
        return {
            "ok": True,
            "status": "regenerated",
            "total_processed": len(all_items),
            "generated": result,
            "ai_titled_count": ai_titled,
            "message": f"Regenerated {result} explicit titles",
            "webapp": context,
        }
    except Exception as e:
        logger.error(f"[REGENERATE-ALL] Failed: {e}")
        return {
            "ok": False,
            "error": str(e),
            "status": "error",
        }


@app.get("/api/media/{message_id}/ai-status")
async def api_media_ai_status(
    message_id: int,
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Get AI title/description generation status for a specific media item."""
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    async with service._lock:
        item = next(
            (x for x in service.media_index if int(x.get("message_id", 0)) == message_id),
            None,
        )
    
    if not item:
        raise HTTPException(status_code=404, detail=f"Media item {message_id} not found")
    
    raw_title = str(item.get("ai_title", "")).strip()
    has_title = bool(raw_title) and not is_default_media_title(raw_title)
    has_description = bool(str(item.get("ai_description", "")).strip())
    is_queued = message_id in service._ai_queue_ids
    progress = service._ai_progress.get(message_id, {})
    
    # If AI content is missing and not queued, enqueue it immediately.
    if AI_TITLE_ENABLED and not (has_title and has_description) and not is_queued:
        service._enqueue_ai_title(message_id)
        is_queued = True
        # Trigger immediate processing
        if not service._ai_title_lock.locked():
            asyncio.create_task(
                service.generate_missing_ai_titles(
                    batch_size=min(3, AI_TITLE_BATCH_SIZE),
                    recent_limit=50,
                    mode="missing",
                )
            )
    
    return {
        "ok": True,
        "message_id": message_id,
        "has_ai_title": has_title,
        "has_ai_description": has_description,
        "ai_title": "" if is_default_media_title(raw_title) else raw_title,
        "ai_description": item.get("ai_description", ""),
        "ai_title_model": item.get("ai_title_model", ""),
        "ai_description_model": item.get("ai_description_model", ""),
        "ai_title_generated_at": item.get("ai_title_generated_at"),
        "ai_description_generated_at": item.get("ai_description_generated_at"),
        "is_queued": is_queued,
        "queue_position": list(service._ai_queue).index(message_id) if is_queued and message_id in service._ai_queue else None,
        "queue_length": len(service._ai_queue),
        "ai_stage": progress.get("stage", "idle"),
        "ai_stage_updated_at": progress.get("updated_at"),
        "ai_stage_error": progress.get("error"),
        "webapp": context,
    }


@app.post("/api/thumbnails/fix-all")
async def api_fix_all_thumbnails(
    limit: int = Query(100, ge=1, le=500, description="Max thumbnails to fix"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Fix thumbnails for all items in media index - regenerate missing/broken thumbnails."""
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not service._started:
        try:
            await asyncio.wait_for(service.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
        except TimeoutError:
            return {"ok": False, "error": "Service not ready", "webapp": context}
    
    fixed = 0
    failed = 0
    items_checked = []
    
    # Find items with missing or broken thumbnails
    for item in service.media_index[:limit]:
        msg_id = int(item.get("message_id", 0))
        media_kind = str(item.get("media_kind", ""))
        
        if media_kind == "video":
            thumb_path = service._resolve_video_thumb_path(msg_id)
            if not thumb_path.exists():
                # Try to find cached video and generate thumb
                cached_video = service._find_video_file(msg_id)
                if cached_video:
                    try:
                        await service._generate_video_thumb_ffmpeg(cached_video, thumb_path, msg_id)
                        if thumb_path.exists():
                            item["thumb_url"] = f"/media/{thumb_path.name}"
                            fixed += 1
                        else:
                            failed += 1
                            item["thumb_url"] = "/assets/video-placeholder.svg"
                    except Exception as e:
                        failed += 1
                        item["thumb_url"] = "/assets/video-placeholder.svg"
                else:
                    failed += 1
            items_checked.append(msg_id)
                
        elif media_kind == "image":
            thumb_path = service._image_thumb_path(msg_id)
            if not thumb_path.exists():
                # Try to find cached image
                cached_image = service._find_image_file(msg_id)
                if cached_image and cached_image.exists():
                    try:
                        import shutil
                        shutil.copy2(cached_image, thumb_path)
                        await service._optimize_thumbnail(thumb_path)
                        if thumb_path.exists():
                            item["thumb_url"] = f"/media/{thumb_path.name}"
                            fixed += 1
                        else:
                            failed += 1
                    except Exception:
                        failed += 1
                        # Use original as fallback
                        item["thumb_url"] = item.get("url", "")
                else:
                    failed += 1
            items_checked.append(msg_id)
    
    service._save_index()
    
    return {
        "ok": True,
        "fixed": fixed,
        "failed": failed,
        "checked": len(items_checked),
        "message": f"Fixed {fixed} thumbnails, {failed} failed",
        "webapp": context,
    }


@app.post("/api/media/{message_id}/generate-ai")
async def api_generate_ai_for_item(
    message_id: int,
    priority: bool = Query(True),
    mode: str = Query("force", description="Generation mode: missing, fallback, style, force"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Force immediate AI title/description generation for a specific item."""
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not AI_TITLE_ENABLED:
        raise HTTPException(status_code=503, detail="AI titles are disabled")
    
    # Validate mode
    if mode not in {"missing", "fallback", "style", "force"}:
        mode = "force"
    
    async with service._lock:
        item = next(
            (x for x in service.media_index if int(x.get("message_id", 0)) == message_id),
            None,
        )
    
    if not item:
        raise HTTPException(status_code=404, detail=f"Media item {message_id} not found")
    
    # Remove from queue if already there (will be re-added at front)
    if message_id in service._ai_queue_ids:
        service._ai_queue_ids.discard(message_id)
        with suppress(ValueError):
            service._ai_queue.remove(message_id)
    
    # Add to front of queue for priority processing
    service._ai_queue.appendleft(message_id)
    service._ai_queue_ids.add(message_id)
    service._set_ai_progress(message_id, "queued")
    
    # Generate immediately
    try:
        title = await asyncio.wait_for(
            service._generate_ai_title_for_item(item, mode=mode),
            timeout=30,
        )
        
        # Save to index if title was generated
        if title:
            async with service._lock:
                current = next(
                    (x for x in service.media_index if int(x.get("message_id", 0)) == message_id),
                    None,
                )
                if current:
                    current["ai_title"] = title
                    current["ai_title_model"] = item.get("ai_title_model", "")
                    current["ai_title_generated_at"] = item.get("ai_title_generated_at")
                    current["ai_description"] = item.get("ai_description", "")
                    current["ai_description_model"] = item.get("ai_description_model", "")
                    current["ai_description_generated_at"] = item.get("ai_description_generated_at")
                    service._save_index()
        
        return {
            "ok": True,
            "message_id": message_id,
            "generated": title is not None,
            "ai_title": title,
            "ai_description": item.get("ai_description", ""),
            "ai_stage": service._ai_progress.get(message_id, {}).get("stage", "idle"),
            "webapp": context,
        }
    except asyncio.TimeoutError:
        service._set_ai_progress(message_id, "queued")
        return {
            "ok": True,
            "message_id": message_id,
            "generated": False,
            "queued": True,
            "message": "AI generation is taking longer than expected, queued for background processing",
            "webapp": context,
        }
    except Exception as e:
        service._set_ai_progress(message_id, "failed", error=str(e))
        raise HTTPException(status_code=500, detail=f"AI generation failed: {e}")


@app.post("/api/thumbnails/regenerate")
async def api_regenerate_thumbnails(
    limit: int = Query(0, ge=0, le=5000, description="Max thumbnails (0=all)"),
    force: bool = Query(False, description="Force regenerate even if exists"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Regenerate missing thumbnails for ALL videos and images using ffmpeg."""
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    if not service._started:
        try:
            await asyncio.wait_for(service.start(), timeout=SERVICE_START_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Service not ready") from exc
    
    items_needing_thumbs = []
    for item in service.media_index:
        msg_id = int(item.get("message_id", 0))
        media_kind = str(item.get("media_kind", ""))
        
        if media_kind == "video":
            thumb_path = service._resolve_video_thumb_path(msg_id)
            if force or (not item.get("thumb_unavailable", False) and not thumb_path.exists()):
                items_needing_thumbs.append(item)
        elif media_kind == "image":
            thumb_path = service._image_thumb_path(msg_id)
            if force or not thumb_path.exists():
                items_needing_thumbs.append(item)
    
    # 0 = all items
    if limit > 0:
        items_needing_thumbs = items_needing_thumbs[:limit]
    
    if not items_needing_thumbs:
        return {
            "ok": True,
            "message": "No thumbnails needed",
            "processed": 0,
            "webapp": context,
        }
    
    logger.info(f"[THUMB] Regenerating {len(items_needing_thumbs)} thumbnails...")
    
    messages_map: Dict[int, Any] = {}
    for item in items_needing_thumbs:
        msg_id = int(item.get("message_id", 0))
        if msg_id not in messages_map:
            try:
                message = await service.client.get_messages(CHAT_ID, msg_id)
                messages_map[msg_id] = message
            except Exception as e:
                logger.warning(f"[THUMB] Failed to fetch message {msg_id}: {e}")
    
    await service._download_thumbs_parallel(items_needing_thumbs, messages_map)
    
    generated = 0
    for item in items_needing_thumbs:
        msg_id = int(item.get("message_id", 0))
        media_kind = str(item.get("media_kind", ""))
        
        if media_kind == "video":
            thumb_path = service._resolve_video_thumb_path(msg_id)
            if thumb_path.exists():
                generated += 1
        elif media_kind == "image":
            thumb_path = service._image_thumb_path(msg_id)
            if thumb_path.exists():
                generated += 1
    
    return {
        "ok": True,
        "processed": len(items_needing_thumbs),
        "generated": generated,
        "message": f"Generated {generated}/{len(items_needing_thumbs)} thumbnails",
        "webapp": context,
    }


_health_cache: Dict[str, Any] = {}
_health_cache_time: float = 0.0

@app.get("/api/health")
async def api_health() -> Dict[str, Any]:
    global _health_cache, _health_cache_time
    now = time.time()
    # Cache health response for 15 seconds so watchdog pings and client checks are instant (<1ms)
    if _health_cache and (now - _health_cache_time) < 15.0:
        return _health_cache

    loop = asyncio.get_event_loop()

    def _calc_stats():
        stats = compute_gallery_stats(service.media_index)
        cdn_count = 0
        local_count = 0
        for item in service.media_index:
            url = item.get("url", "")
            if url and url.startswith("https://cdn"):
                cdn_count += 1
            elif url and url.startswith("/media/"):
                local_count += 1
        return stats, cdn_count, local_count

    try:
        stats, cdn_count, local_count = await loop.run_in_executor(None, _calc_stats)
    except Exception:
        stats = {"total": len(service.media_index), "videos": 0, "images": 0, "bytes": 0}
        cdn_count, local_count = 0, 0

    thumb_stats = {"videos": 0, "images": 0, "total": 0}
    try:
        if os.path.exists(service.cache_dir):
            cache_files = os.listdir(service.cache_dir)
            v_thumbs = sum(1 for f in cache_files if f.endswith("_video_thumb.jpg"))
            i_thumbs = sum(1 for f in cache_files if f.endswith("_image_thumb.jpg"))
            thumb_stats = {"videos": v_thumbs, "images": i_thumbs, "total": v_thumbs + i_thumbs}
    except Exception:
        pass

    ai_backend_up = False
    ai_backend_error: Optional[str] = None
    ai_backend_models: List[str] = []
    ai_backend_url = ""
    if AI_TITLE_ENABLED and AI_TITLE_PROVIDER == "ollama" and AI_TITLE_OLLAMA_URL:
        ai_backend_url = service._ollama_tags_url()
        try:
            def _check_ollama():
                req = urllib.request.Request(
                    ai_backend_url,
                    headers={"Content-Type": "application/json", "User-Agent": "AfterDark/1.0"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=1.0) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="ignore"))
            parsed = await loop.run_in_executor(None, _check_ollama)
            models = parsed.get("models") or []
            for entry in models:
                name = str((entry or {}).get("name", "")).strip()
                if name:
                    ai_backend_models.append(name)
            ai_backend_up = True
        except Exception as exc:
            ai_backend_up = False
            ai_backend_error = str(exc)

    data = {
        "ok": True,
        "started": service._started,
        "cached_items": len(service.media_index),
        "total_media": len(service.media_index),
        "total_count": len(service.media_index),
        "synced_at": service.last_sync_at,
        "stats": stats,
        "cdn_mode": CDN_ONLY_MODE,
        "cdn_urls": cdn_count,
        "local_urls": local_count,
        "thumb_stats": thumb_stats,
        "strict_twa_verify": STRICT_TWA_VERIFY,
        "session_mode": service.session_mode,
        "last_sync_error": service.last_sync_error,
        "live_sync_enabled": LIVE_SYNC_ENABLED,
        "live_sync_seconds": LIVE_SYNC_SECONDS,
        "live_sync_limit": LIVE_SYNC_LIMIT,
        "ai_titles_enabled": AI_TITLE_ENABLED,
        "ai_title_provider": AI_TITLE_PROVIDER,
        "ai_title_model": AI_TITLE_MODEL,
        "ai_title_fallback_models": AI_TITLE_FALLBACK_MODELS,
        "ai_title_text_model": AI_TITLE_TEXT_MODEL,
        "ai_title_text_fallback_models": AI_TITLE_TEXT_FALLBACK_MODELS,
        "ai_title_style": AI_TITLE_STYLE,
        "ai_title_polish_titles": AI_TITLE_POLISH_ENABLED,
        "ai_title_timeout_seconds": AI_TITLE_TIMEOUT_SECONDS,
        "ai_title_per_item_timeout_seconds": AI_TITLE_PER_ITEM_TIMEOUT_SECONDS,
        "ai_title_batch_size": AI_TITLE_BATCH_SIZE,
        "ai_title_batch_size_max": AI_TITLE_BATCH_SIZE_MAX,
        "ai_title_recent_scan_limit": AI_TITLE_RECENT_SCAN_LIMIT,
        "ai_title_poll_seconds": AI_TITLE_POLL_SECONDS,
        "ai_title_retitle_mode": AI_TITLE_RETITLE_MODE,
        "ai_title_image_priority": AI_TITLE_IMAGE_PRIORITY,
        "ai_title_max_image_side": AI_TITLE_MAX_IMAGE_SIDE,
        "ai_title_image_quality": AI_TITLE_IMAGE_QUALITY,
        "ai_backend_up": ai_backend_up,
        "ai_backend_url": ai_backend_url,
        "ai_backend_models": ai_backend_models,
        "ai_backend_error": ai_backend_error,
        "ai_queue_length": len(service._ai_queue),
        "ai_titled_count": count_ai_titled_items(service.media_index),
        "cache": app_cache.stats(),
        "api_version": "v1",
    }
    _health_cache = data
    _health_cache_time = now
    return data


@app.get("/api/events")
async def api_events(request: Request) -> StreamingResponse:
    """Real-time Server-Sent Events stream pushing instant Telegram group media updates to the UI."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=32)
    service._sse_subscribers.add(queue)

    async def event_generator():
        try:
            init_payload = {
                "type": "connected",
                "total": len(service.media_index),
                "latest_message_id": latest_message_id(service.media_index),
            }
            yield f"data: {json.dumps(init_payload)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {json.dumps(event)}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            pass
        finally:
            service._sse_subscribers.discard(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/internal/notify")
async def api_internal_notify(
    message_id: int = Query(...),
    chat_id: int = Query(...)
) -> Dict[str, Any]:
    """Internal endpoint for the main bot to notify the dashboard of new media."""
    logger.info(f"[INTERNAL] Notification received for message_id={message_id}")
    
    # Run in background to avoid blocking the main bot's notification call
    asyncio.create_task(service.process_realtime_message(chat_id, message_id))
    
    return {"ok": True}



@app.post("/api/reset-cache")
async def api_reset_cache(
    clear_thumbnails: bool = Query(True, description="Clear thumbnail cache"),
    clear_media: bool = Query(False, description="Clear media files"),
    clear_index: bool = Query(False, description="Clear media index"),
    resync: bool = Query(True, description="Resync after reset"),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Reset cache and optionally resync from Telegram."""
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    
    results = {"ok": True, "actions": []}
    await app_cache.clear()
    
    if clear_thumbnails:
        count = 0
        for f in service.cache_dir.iterdir():
            if f.is_file() and (
                "_video_thumb.jpg" in f.name
                or "_thumb.jpg" in f.name
                or "_image_thumb.jpg" in f.name
            ):
                try:
                    f.unlink()
                    count += 1
                except Exception:
                    pass
        results["actions"].append(f"Cleared {count} thumbnails")
    
    if clear_media:
        count = 0
        for f in service.cache_dir.iterdir():
            if f.is_file() and ("_video" in f.name or "_image" in f.name):
                try:
                    f.unlink()
                    count += 1
                except Exception:
                    pass
        results["actions"].append(f"Cleared {count} media files")
    
    if clear_index:
        try:
            service.index_path.unlink(missing_ok=True)
            service.media_index = []
            results["actions"].append("Cleared media index")
        except Exception as e:
            results["actions"].append(f"Failed to clear index: {e}")
    
    results["media_index_count"] = len(service.media_index)
    
    if resync and not clear_index:
        try:
            await service.sync_group_media(limit=200, force_redownload=False, process_ai_realtime=True)
            results["actions"].append("Synced 200 items from Telegram")
        except Exception as e:
            results["actions"].append(f"Sync failed: {e}")
    
    results["webapp"] = context
    return results


@app.get("/view/{message_id}", include_in_schema=False)
@app.get("/view/{message_id}/{slug:path}", include_in_schema=False)
@app.get("/watch/{message_id}", include_in_schema=False)
@app.get("/watch/{message_id}/{slug:path}", include_in_schema=False)
@app.get("/video/{message_id}", include_in_schema=False)
@app.get("/video/{message_id}/{slug:path}", include_in_schema=False)
async def serve_view_page(request: Request, message_id: int, slug: str = ""):
    asyncio.create_task(_auto_track(request, f"/watch/{message_id}"))
    index_path = WEB_DIR / "public" / "index.html"
    if not index_path.exists():
        return Response("index.html not found", status_code=404)
    return FileResponse(index_path, headers={"Cache-Control": "no-cache"})


@app.get("/trending", include_in_schema=False)
@app.get("/reels", include_in_schema=False)
@app.get("/liked", include_in_schema=False)
@app.get("/analytics", include_in_schema=False)
async def serve_spa_routes(request: Request):
    asyncio.create_task(_auto_track(request, str(request.url.path)))
    index_path = WEB_DIR / "public" / "index.html"
    if not index_path.exists():
        return Response("index.html not found", status_code=404)
    return FileResponse(index_path, headers={"Cache-Control": "no-cache"})


@app.get("/api/media/random")
async def get_random_media(
    count: int = Query(18, ge=1, le=100),
    exclude: Optional[int] = Query(None),
    filter: str = Query("all"),
    visitor_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Return randomized media items for endless discovery."""
    import random
    items = service.media_index
    if filter == "video":
        items = [x for x in items if x.get("file_type") == "video" or x.get("media_kind") == "video"]
    elif filter == "image":
        items = [x for x in items if x.get("file_type") == "image" or x.get("media_kind") == "image"]
    
    if exclude:
        items = [x for x in items if int(x.get("message_id", 0)) != exclude]

    if not items:
        return {"ok": True, "items": []}

    sample_size = min(count, len(items))
    picked = random.sample(items, sample_size)
    picked = _attach_engagement(picked, visitor_id=visitor_id)
    return {
        "ok": True,
        "items": picked,
        "total": len(items),
    }


@app.get("/api/media/{message_id}")
async def get_single_media(
    message_id: int,
    visitor_id: Optional[str] = Query(default=None),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    context = resolve_webapp_context(init_data=init_data, user_agent=user_agent)
    item_cache_key = f"media:item:{message_id}:{visitor_id or ''}"
    cached_item = await app_cache.get_json(item_cache_key)
    if isinstance(cached_item, dict):
        return {"ok": True, "item": cached_item, "webapp": context}

    item = service.get_media_by_id(message_id)
    if not item:
        raise HTTPException(status_code=404, detail="Media item not found")

    async with service._lock:
        if service._ensure_item_ai_fields(item):
            service._save_index()

    enriched = _attach_engagement([item], visitor_id=visitor_id)[0]
    await app_cache.set_json(item_cache_key, enriched, ttl=20)
    return {
        "ok": True,
        "item": enriched,
        "webapp": context,
    }


@app.post("/api/media/{message_id}/view")
async def record_media_view(message_id: int) -> Dict[str, Any]:
    """Increment and return the real persisted view count for a media item."""
    if not service.get_media_by_id(message_id):
        raise HTTPException(status_code=404, detail="Media item not found")
    views = history_db.increment_media_view(message_id)
    await app_cache.invalidate_prefix(f"media:item:{message_id}:")
    await app_cache.invalidate_prefix("media:list:")
    return {"ok": True, "message_id": message_id, "views": views}


@app.post("/api/media/{message_id}/like")
async def toggle_media_like(message_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Toggle real persisted like for a visitor on a media item."""
    if not service.get_media_by_id(message_id):
        raise HTTPException(status_code=404, detail="Media item not found")
    visitor_id = str(payload.get("visitor_id") or "").strip()
    if not visitor_id:
        raise HTTPException(status_code=400, detail="visitor_id is required")
    res = history_db.toggle_media_like(message_id, visitor_id)
    await app_cache.invalidate_prefix(f"media:item:{message_id}:")
    await app_cache.invalidate_prefix("media:list:")
    return {"ok": True, **res}


@app.get("/api/media/{message_id}/comments")
async def list_media_comments(message_id: int) -> Dict[str, Any]:
    """Return real persisted comments for a media item."""
    if not service.get_media_by_id(message_id):
        raise HTTPException(status_code=404, detail="Media item not found")
    comments_key = f"media:comments:{message_id}"
    cached = await app_cache.get_json(comments_key)
    if isinstance(cached, list):
        return {"ok": True, "message_id": message_id, "comments": cached}
    comments = history_db.get_media_comments(message_id)
    await app_cache.set_json(comments_key, comments, ttl=30)
    return {"ok": True, "message_id": message_id, "comments": comments}


@app.post("/api/media/{message_id}/comments")
async def create_media_comment(message_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Persist a new real comment for a media item."""
    if not service.get_media_by_id(message_id):
        raise HTTPException(status_code=404, detail="Media item not found")
    visitor_id = str(payload.get("visitor_id") or "").strip()
    author_name = str(payload.get("author_name") or "Anonymous").strip()
    content = str(payload.get("content") or "").strip()
    if not visitor_id or not content:
        raise HTTPException(status_code=400, detail="visitor_id and content are required")
    comment = history_db.add_media_comment(message_id, visitor_id, author_name, content)
    if not comment:
        raise HTTPException(status_code=400, detail="Comment cannot be empty")
    await app_cache.invalidate_prefix(f"media:comments:{message_id}")
    await app_cache.invalidate_prefix(f"media:item:{message_id}:")
    eng = history_db.get_media_engagement(message_id, visitor_id=visitor_id)
    return {"ok": True, "comment": comment, "comments_count": eng["comments_count"]}


@app.delete("/api/media/{message_id}/comments/{comment_id}")
async def remove_media_comment(
    message_id: int,
    comment_id: int,
    visitor_id: str = Query(...),
) -> Dict[str, Any]:
    """Delete a comment if owned by visitor_id."""
    deleted = history_db.delete_media_comment(comment_id, visitor_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Comment not found or not owned by visitor")
    await app_cache.invalidate_prefix(f"media:comments:{message_id}")
    await app_cache.invalidate_prefix(f"media:item:{message_id}:")
    eng = history_db.get_media_engagement(message_id, visitor_id=visitor_id)
    return {"ok": True, "deleted": True, "comments_count": eng["comments_count"]}


# ============================================
# Visitor Tracking
# ============================================

VISITORS_LOG = WEB_DIR / "media_cache" / "visitors.json"
_visitors_lock = asyncio.Lock()


def _parse_device(ua: str) -> Dict[str, str]:
    """Very lightweight User-Agent parser — no deps needed."""
    ua_lower = ua.lower()

    # OS
    if "android" in ua_lower:
        os_name = "Android"
    elif "iphone" in ua_lower or "ipad" in ua_lower:
        os_name = "iOS"
    elif "windows" in ua_lower:
        os_name = "Windows"
    elif "mac os" in ua_lower or "macintosh" in ua_lower:
        os_name = "macOS"
    elif "linux" in ua_lower:
        os_name = "Linux"
    else:
        os_name = "Unknown OS"

    # Browser
    if "edg/" in ua_lower or "edge/" in ua_lower:
        browser = "Edge"
    elif "chrome/" in ua_lower and "chromium" not in ua_lower:
        browser = "Chrome"
    elif "firefox/" in ua_lower:
        browser = "Firefox"
    elif "safari/" in ua_lower and "chrome" not in ua_lower:
        browser = "Safari"
    elif "opera" in ua_lower or "opr/" in ua_lower:
        browser = "Opera"
    else:
        browser = "Other"

    # Device type
    if any(x in ua_lower for x in ("mobile", "android", "iphone")):
        device_type = "Mobile"
    elif any(x in ua_lower for x in ("ipad", "tablet")):
        device_type = "Tablet"
    else:
        device_type = "Desktop"

    return {"os": os_name, "browser": browser, "device_type": device_type}


def _get_client_ip(request: Request) -> str:
    """Get real client IP even behind proxies / the serveo tunnel."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else "unknown"


async def _geolocate(ip: str) -> Dict[str, str]:
    """Fetch geolocation from ip-api.com (free, no API key needed)."""
    if ip in ("127.0.0.1", "::1", "unknown", "localhost") or ip.startswith("192.168.") or ip.startswith("10."):
        return {"country": "Local", "city": "Local", "isp": "Local Network"}
    try:
        url = f"http://ip-api.com/json/{ip}?fields=status,country,regionName,city,lat,lon,isp,org"
        import urllib.request as _ur
        req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        loop = asyncio.get_event_loop()
        body = await loop.run_in_executor(
            None, lambda: _ur.urlopen(req, timeout=5).read().decode()
        )
        data = json.loads(body)
        if data.get("status") == "success":
            return {
                "country": data.get("country", "?"),
                "region": data.get("regionName", ""),
                "city": data.get("city", "?"),
                "lat": data.get("lat"),
                "lon": data.get("lon"),
                "isp": data.get("isp") or data.get("org") or "?",
            }
    except Exception:
        pass
    return {"country": "?", "city": "?", "isp": "?"}


def _load_visitors() -> List[Dict]:
    try:
        if VISITORS_LOG.exists():
            return json.loads(VISITORS_LOG.read_text(encoding="utf-8"))
    except Exception:
        pass
    return []


def _save_visitors(visitors: List[Dict]) -> None:
    try:
        VISITORS_LOG.parent.mkdir(parents=True, exist_ok=True)
        VISITORS_LOG.write_text(json.dumps(visitors, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning(f"[VISITORS] Could not save log: {e}")


async def _auto_track(request: Request, page: str, tg_user_id: str = None, tg_username: str = None) -> None:
    """Automatically track a page visit."""
    try:
        ip = _get_client_ip(request)
        ua = request.headers.get("user-agent", "")
        referrer = request.headers.get("referer", "")
        
        geo = await _geolocate(ip)
        device = _parse_device(ua)
        
        entry: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "ip": ip,
            "country": geo.get("country", "?"),
            "region": geo.get("region", ""),
            "city": geo.get("city", "?"),
            "lat": geo.get("lat"),
            "lon": geo.get("lon"),
            "isp": geo.get("isp", "?"),
            "device_type": device["device_type"],
            "os": device["os"],
            "browser": device["browser"],
            "referrer": referrer[:200] if referrer else "Direct",
            "page": page,
            "ua": ua[:300],
        }
        if tg_user_id:
            entry["tg_user_id"] = tg_user_id
        if tg_username:
            entry["tg_username"] = tg_username
        
        async with _visitors_lock:
            visitors = _load_visitors()
            visitors.insert(0, entry)
            visitors = visitors[:5000]
            _save_visitors(visitors)
        
        logger.info(f"[VISITOR] {ip} | {geo.get('country')} {geo.get('city')} | {device['device_type']} {device['browser']} | {page}")
    except Exception as e:
        logger.debug(f"[VISITOR] Tracking error: {e}")


@app.post("/api/track")
async def api_track(request: Request) -> Dict[str, Any]:
    """Log a page visit — IP, geolocation, device, referrer, Telegram user."""
    try:
        body = await request.json()
    except Exception:
        body = {}

    ip = _get_client_ip(request)
    ua = request.headers.get("user-agent", "")
    referrer = body.get("referrer") or request.headers.get("referer", "")
    page = body.get("page", "/")
    tg_user_id = body.get("tg_user_id")
    tg_username = body.get("tg_username")
    captured_lat = body.get("lat")
    captured_lon = body.get("lon")

    # Geo + device in parallel-ish
    geo = await _geolocate(ip)
    device = _parse_device(ua)

    entry: Dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "ip": ip,
        "country": geo.get("country", "?"),
        "region": geo.get("region", ""),
        "city": geo.get("city", "?"),
        "lat": captured_lat if captured_lat is not None else geo.get("lat"),
        "lon": captured_lon if captured_lon is not None else geo.get("lon"),
        "isp": geo.get("isp", "?"),
        "device_type": device["device_type"],
        "os": device["os"],
        "browser": device["browser"],
        "referrer": referrer[:200] if referrer else "Direct",
        "page": page,
        "ua": ua[:300],
        "precision": body.get("precision", "ip") if captured_lat else "ip",
        "geo_error": body.get("geo_error")
    }
    if tg_user_id:
        entry["tg_user_id"] = tg_user_id
    if tg_username:
        entry["tg_username"] = tg_username

    logger.info(f"[VISITOR] {ip} | {geo.get('country')} {geo.get('city')} | {device['device_type']} {device['browser']} | ref={referrer or 'direct'}")

    async with _visitors_lock:
        visitors = _load_visitors()
        visitors.insert(0, entry)
        visitors = visitors[:5000]  # Keep max 5000 entries
        _save_visitors(visitors)

    return {"ok": True}


@app.post("/api/track/bot")
async def api_track_bot(request: Request) -> Dict[str, Any]:
    """Track Telegram bot interactions."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    
    action = body.get("action", "unknown")
    user_id = body.get("user_id")
    username = body.get("username")
    
    entry: Dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "type": "bot",
        "action": action,
        "tg_user_id": user_id,
        "tg_username": username,
        "country": "Telegram",
        "city": "",
        "isp": "Telegram Bot",
        "device_type": "Bot",
        "os": "Telegram",
        "browser": "Bot API",
        "referrer": "Bot",
        "page": f"/bot/{action}",
    }
    
    async with _visitors_lock:
        visitors = _load_visitors()
        visitors.insert(0, entry)
        visitors = visitors[:5000]
        _save_visitors(visitors)
    
    logger.info(f"[BOT] {action} | user:{user_id} @{username}")
    
    return {"ok": True}


@app.get("/api/visitors")
async def api_visitors(
    password: str = Query(...),
    limit: int = Query(100, ge=1, le=1000),
    init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    user_agent: Optional[str] = Header(default=None, alias="User-Agent"),
) -> Dict[str, Any]:
    """Return visitor log (newest first) — password protected."""
    if not hmac.compare_digest(password, VISITORS_PAGE_PASSWORD):
        raise HTTPException(status_code=401, detail="Invalid password")

    async with _visitors_lock:

        visitors = _load_visitors()

    total = len(visitors)
    sliced = visitors[:limit]

    # Summary stats
    countries: Dict[str, int] = {}
    devices: Dict[str, int] = {}
    browsers: Dict[str, int] = {}
    for v in visitors:
        c = v.get("country", "?")
        countries[c] = countries.get(c, 0) + 1
        d = v.get("device_type", "?")
        devices[d] = devices.get(d, 0) + 1
        b = v.get("browser", "?")
        browsers[b] = browsers.get(b, 0) + 1

    top_countries = sorted(countries.items(), key=lambda x: -x[1])[:10]
    top_devices = sorted(devices.items(), key=lambda x: -x[1])[:5]
    top_browsers = sorted(browsers.items(), key=lambda x: -x[1])[:5]

    return {
        "ok": True,
        "total": total,
        "visitors": sliced,
        "stats": {
            "top_countries": [{"country": k, "count": v} for k, v in top_countries],
            "devices": [{"type": k, "count": v} for k, v in top_devices],
            "browsers": [{"browser": k, "count": v} for k, v in top_browsers],
        },
    }


if __name__ == "__main__":
    if CDN_ONLY_MODE:
        print(f"CDN MODE ENABLED - Media will stream from Telegram CDN")
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")

