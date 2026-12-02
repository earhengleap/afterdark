# afterdark.py

"""
X Video Downloader Bot - Clean Architecture Implementation
Version: 1.0.1
"""

import os
import time
import sys
import signal
import asyncio
from contextlib import suppress
import logging
import subprocess
import shutil
import atexit
import json
import urllib.request
import urllib.parse
import socket
import re
from datetime import datetime
from pathlib import Path

from pyrogram import Client, idle
from pyrogram.types import BotCommand
from pyrogram.errors import ApiIdInvalid, AuthKeyInvalid, FloodWait

# Configuration imports
from config.settings import BOT_TOKEN, API_ID, API_HASH, BOT_VERSION, BOT_NAME, VERSION_DATE, CHAT_ID
from config.paths import setup_directories

# Core functionality imports
from core.logger import setup_logger
from core.metrics import metrics, get_metrics
from core.config_validator import validate_configuration
from core.health_monitor import start_health_monitor, get_health_monitor
from core.database import history_db

# Handler imports
from handlers.command_handlers import setup_command_handlers
from handlers.callback_handlers import setup_callback_handlers
from handlers.media_sync_handler import setup_media_sync_handlers, handle_group_media

# Initialize Logger
logger = setup_logger()

# ==================== SINGLE INSTANCE LOCK ====================
import socket
import sys
import platform

def _get_running_pid() -> int:
    """Get current process PID"""
    return os.getpid()

def _is_process_running(pid: int) -> bool:
    """Check if a process with given PID is running"""
    if os.name == 'nt':
        try:
            import subprocess
            result = subprocess.run(
                ['tasklist', '/FI', f'PID eq {pid}'],
                capture_output=True,
                text=True,
                timeout=5
            )
            return str(pid) in result.stdout
        except:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

def _check_single_instance(instance_name: str = "afterdark") -> bool:
    """Ensure only one instance of the named service runs at a time"""
    pid_file = os.path.join(os.getcwd(), "data", f"{instance_name}.pid")
    os.makedirs(os.path.dirname(pid_file), exist_ok=True)
    
    current_pid = _get_running_pid()
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    system_info = platform.system()
    
    # Check for existing PID
    existing_pid = None
    if os.path.exists(pid_file):
        try:
            with open(pid_file, 'r') as f:
                existing_pid = int(f.read().strip())
        except:
            existing_pid = None
    
    # Check if existing process is still running
    if existing_pid and existing_pid != current_pid:
        if _is_process_running(existing_pid):
            logger.error("=" * 60)
            logger.error(f"  [MULTIPLE INSTANCE DETECTED: {instance_name.upper()}]")
            logger.error("=" * 60)
            logger.error(f"  Current PID:    {current_pid}")
            logger.error(f"  Running PID:    {existing_pid}")
            logger.error(f"  System:         {system_info}")
            logger.error(f"  Time:            {current_time}")
            logger.info("-" * 60)
            logger.error(f"  Another instance of {instance_name} is already running!")
            logger.error("  Please stop the existing instance first:")
            logger.error(f"     Windows: Taskkill //PID {existing_pid} //F")
            logger.error(f"     Linux:   kill -9 {existing_pid}")
            logger.error("=" * 60)
            return False
        else:
            logger.warning(f"Stale PID file found for {instance_name} (PID: {existing_pid}), cleaning up...")
            try:
                os.remove(pid_file)
            except:
                pass
    
    # Acquire lock by writing current PID
    lock_file = os.path.join(os.getcwd(), "data", f"{instance_name}.lock")
    try:
        with open(pid_file, 'w') as f:
            f.write(str(current_pid))
        with open(lock_file, 'w') as f:
            f.write(str(current_pid))
        
        atexit.register(lambda: _release_single_instance(instance_name))
        return True
        
    except Exception as e:
        logger.critical("=" * 60)
        logger.critical(f"  [FAILED TO ACQUIRE LOCK: {instance_name.upper()}]")
        logger.critical("=" * 60)
        logger.critical(f"  Error: {e}")
        logger.critical("  Please check file permissions")
        logger.critical("=" * 60)
        return False


def _release_single_instance(instance_name: str = "afterdark") -> None:
    """Release single instance PID and lock files only if owned by this process."""
    try:
        pid_file = os.path.join(os.getcwd(), "data", f"{instance_name}.pid")
        lock_file = os.path.join(os.getcwd(), "data", f"{instance_name}.lock")
        current_pid = os.getpid()
        if os.path.exists(pid_file):
            try:
                with open(pid_file, "r") as f:
                    file_pid = int(f.read().strip())
                if file_pid == current_pid:
                    os.remove(pid_file)
            except Exception:
                pass
        if os.path.exists(lock_file):
            try:
                with open(lock_file, "r") as f:
                    file_pid = int(f.read().strip())
                if file_pid == current_pid:
                    os.remove(lock_file)
            except Exception:
                pass
    except Exception:
        pass


# ==================== TWA BOOTSTRAP ====================

_aux_processes = []


def _resolve_notify_usernames() -> list[str]:
    """
    Resolve the list of Telegram usernames to notify.
    Reads from the config/config.py (NOTIFY_USERNAMES).
    """
    from config.settings import config_instance
    raw = config_instance.notify_usernames.strip()
    if raw:
        names = [n.strip() for n in raw.split(",") if n.strip()]
        if names:
            return names
    # Default: original hardcoded values as a safe fallback
    return ["@HengleapEar", "@arekushisu_2001"]


_NOTIFY_USERNAMES: list[str] = _resolve_notify_usernames()





def _is_true(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _resolve_executable(preferred_env: str, candidates: list[str]) -> str | None:
    preferred = os.getenv(preferred_env, "").strip()
    if preferred:
        return preferred

    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    return None








def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) == 0


def _is_twa_http_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=4) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
        return bool(payload.get("ok"))
    except Exception:
        return False


def _supports_ai_title_api(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media/recent?limit=1", timeout=6) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
        return isinstance(payload, dict) and "ai_titled_count" in payload
    except Exception:
        return False


def _find_available_port(start_port: int, max_candidates: int = 20) -> int:
    for candidate in range(start_port, start_port + max_candidates):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
    return start_port


def _telegram_api_post(method: str, payload: dict[str, str]) -> dict:
    data = urllib.parse.urlencode(payload).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
        data=data,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        body = response.read().decode("utf-8")
    parsed = json.loads(body)
    if not parsed.get("ok"):
        raise RuntimeError(f"Telegram API {method} failed: {parsed}")
    return parsed


def _resolve_menu_chat_ids(root_dir: Path) -> list[str]:
    max_ids_raw = os.getenv("TWA_MENU_MAX_CHATS", "25").strip()
    try:
        max_ids = max(0, int(max_ids_raw))
    except ValueError:
        max_ids = 25

    result: list[str] = []
    seen: set[str] = set()

    raw_ids = os.getenv("TWA_MENU_CHAT_IDS", "")
    for item in raw_ids.split(","):
        candidate = item.strip()
        if candidate and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)

    if max_ids and _is_true(os.getenv("TWA_MENU_USERS_AUTODETECT", "1")):
        users_dir = root_dir / "users"
        if users_dir.exists():
            for entry in sorted(users_dir.glob("*.json")):
                candidate = entry.stem.strip()
                if not candidate or not candidate.lstrip("-").isdigit():
                    continue
                if candidate in seen:
                    continue
                seen.add(candidate)
                result.append(candidate)
                if len(result) >= max_ids:
                    break

    return result[:max_ids] if max_ids else []



def _build_commands_menu_button_payload() -> dict[str, str]:
    return {"type": "commands"}


_last_notified_public_url: str | None = None


def _resolve_notify_chat_ids(root_dir: Path) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for item in os.getenv("TWA_NOTIFY_CHAT_IDS", "").split(","):
        candidate = item.strip()
        if candidate and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)

    for candidate in _resolve_menu_chat_ids(root_dir):
        if candidate and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)

    if not result:
        for uid in history_db.get_known_user_ids(limit=25):
            candidate = str(uid)
            if candidate not in seen:
                seen.add(candidate)
                result.append(candidate)

    return result


def _notify_bot_website_url(root_dir: Path, public_url: str, twa_port: int = 5000) -> None:
    """Always send the live website URL to Telegram bot users once the server & tunnel are ready."""
    global _last_notified_public_url
    if not _is_true(os.getenv("TWA_NOTIFY_URL_ON_START", "1")):
        return
    if not BOT_TOKEN:
        return

    clean_url = public_url.strip().rstrip("/") + "/"
    if not clean_url.startswith(("https://", "http://")):
        return
    if _last_notified_public_url == clean_url:
        return

    # Wait for local dashboard first, then give public HTTPS edge up to 12s to propagate before sending
    local_health = f"http://127.0.0.1:{twa_port}/api/health"
    local_ready = False
    local_deadline = time.time() + 10.0
    while time.time() < local_deadline:
        if _check_health_url(local_health, timeout=2):
            local_ready = True
            break
        time.sleep(0.5)

    if clean_url.startswith("https://"):
        tunnel_ready = False
        tunnel_deadline = time.time() + 12.0
        public_health = clean_url.rstrip("/") + "/api/health"
        while time.time() < tunnel_deadline:
            if _check_health_url(public_health, timeout=4):
                tunnel_ready = True
                break
            time.sleep(2.0)
        if not tunnel_ready and not local_ready:
            logger.warning(f"Neither local dashboard nor tunnel URL is reachable ({clean_url}); skipping Telegram notification.")
            return
        if not tunnel_ready:
            logger.info(f"Local dashboard is healthy; sending live tunnel button to Telegram despite local DNS delay ({clean_url}).")

    chat_ids = [
        cid for cid in _resolve_notify_chat_ids(root_dir)
        if os.getenv("TWA_NOTIFY_CHAT_IDS", "").strip() or str(cid).lstrip("+").isdigit()
    ]
    if not chat_ids:
        logger.info(f"Live website URL ready (no Telegram chat IDs recorded yet): {clean_url}")
        return

    text = (
        "✅ **AfterDark Website is Live!**\n\n"
        "Tap a button below to open the Mini App or launch in your browser."
    )
    reply_markup = None
    if clean_url.startswith("https://"):
        reply_markup = json.dumps({
            "inline_keyboard": [
                [{"text": "🚀 Open AfterDark", "web_app": {"url": clean_url}}],
                [{"text": "🌐 Open in Browser", "url": clean_url}],
            ]
        })

    sent = 0
    for chat_id in chat_ids:
        payload: dict[str, str] = {
            "chat_id": str(chat_id),
            "text": text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": "true",
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            _telegram_api_post("sendMessage", payload)
            sent += 1
        except Exception as e:
            logger.debug(f"Failed to send live website URL to chat_id={chat_id}: {e}")

    if sent > 0:
        _last_notified_public_url = clean_url
        logger.info(f"✅ Displayed live website URL on Telegram ({sent}/{len(chat_ids)} chat(s)): {clean_url}")


def _sync_menu_buttons(root_dir: Path, public_url: str) -> None:
    """Clear persistent Mini App menu buttons so /gallery is the primary launcher."""
    if not _is_true(os.getenv("TWA_MENU_SYNC_AUTOSTART", "1")):
        return

    menu_button = _build_commands_menu_button_payload()
    payload = {"menu_button": json.dumps(menu_button)}

    try:
        _telegram_api_post("setChatMenuButton", payload)
    except Exception as e:
        logger.warning(f"Failed to reset default Telegram menu button: {e}")

    chat_ids = _resolve_menu_chat_ids(root_dir)
    if not chat_ids:
        return

    updated = 0
    for chat_id in chat_ids:
        try:
            _telegram_api_post(
                "setChatMenuButton",
                {
                    "chat_id": str(chat_id),
                    "menu_button": json.dumps(menu_button),
                },
            )
            updated += 1
        except Exception as e:
            logger.warning(f"Failed to reset Telegram menu button for chat_id={chat_id}: {e}")

    logger.info(f"Telegram menu button reset to commands for {updated}/{len(chat_ids)} chat(s).")


def _persist_twa_public_url(root_dir: Path, public_url: str) -> None:
    normalized = public_url.rstrip("/") + "/"
    os.environ["TWA_PUBLIC_URL"] = normalized
    target = root_dir / "data" / "twa_public_url.txt"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(normalized + "\n", encoding="utf-8")
    except Exception as e:
        logger.warning(f"Failed to persist TWA public URL to {target}: {e}")


def _read_persisted_twa_public_url(root_dir: Path) -> str | None:
    target = root_dir / "data" / "twa_public_url.txt"
    try:
        if target.exists():
            content = target.read_text(encoding="utf-8").strip()
            if content:
                return content.rstrip("/")
    except Exception:
        pass
    return None


def _is_public_url_healthy(public_url: str) -> bool:
    normalized = public_url.strip().rstrip("/")
    if not normalized.startswith("https://"):
        return False

    health_url = normalized + "/api/health"
    try:
        import ssl
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(health_url, timeout=8, context=ctx) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
        return bool(payload.get("ok"))
    except Exception:
        return False


def _check_health_url(health_url: str, timeout: int = 8) -> bool:
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
        }
        req = urllib.request.Request(health_url, headers=headers)
        if health_url.startswith("https://"):
            import ssl
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as response:
                if response.status != 200:
                    return False
                payload = json.loads(response.read().decode("utf-8"))
            return bool(payload.get("ok"))
        else:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                if response.status != 200:
                    return False
                payload = json.loads(response.read().decode("utf-8"))
            return bool(payload.get("ok"))
    except Exception:
        return False


def _probe_tunnel_health(public_url: str, twa_port: int) -> bool:
    normalized = public_url.strip().rstrip("/")
    if not normalized.startswith("https://"):
        return False

    public_health_url = normalized + "/api/health"
    if _check_health_url(public_health_url, timeout=12):
        return True

    local_health_url = f"http://127.0.0.1:{twa_port}/api/health"
    return _check_health_url(local_health_url, timeout=5)


def _wait_for_public_url_health(public_url: str, timeout_seconds: int) -> bool:
    deadline = time.time() + max(1, timeout_seconds)
    consecutive_success = 0
    while time.time() < deadline:
        if _is_public_url_healthy(public_url):
            consecutive_success += 1
            # Require 3 consecutive successful checks to ensure proxy routing has stabilized 
            # across all of the tunnel provider's global edge nodes before telling the user.
            if consecutive_success >= 3:
                # Add an extra 4s buffer to prevent immediate 502 when the user clicks the link
                # (DNS/edge routes take a few seconds to fully propagate)
                time.sleep(4) 
                return True
        else:
            consecutive_success = 0
        time.sleep(2.0)
    return False


def _kill_port_process(port: int) -> bool:
    """Find and kill any process listening on the specified port."""
    try:
        import subprocess, os, time
        killed_any = False
        if os.name == 'nt':
            cmd = f'netstat -ano | findstr :{port}'
            try:
                output = subprocess.check_output(cmd, shell=True, stderr=subprocess.STDOUT).decode()
                pids_killed = set()
                for line in output.splitlines():
                    if 'LISTENING' in line:
                        parts = line.strip().split()
                        if len(parts) >= 5:
                            pid = parts[-1]
                            if pid.isdigit() and pid != '0' and pid not in pids_killed:
                                subprocess.run(['taskkill', '/F', '/T', '/PID', pid], capture_output=True, check=False)
                                pids_killed.add(pid)
                                killed_any = True
            except Exception:
                pass
        else:
            try:
                output = subprocess.check_output(f"lsof -i:{port} -t", shell=True, text=True)
                for pid in output.strip().split('\n'):
                    if pid.isdigit() and int(pid) > 0:
                        os.kill(int(pid), 9)
                        killed_any = True
            except Exception:
                pass
        if killed_any:
            time.sleep(1)
        return killed_any
    except Exception as e:
        logger.debug(f"Failed to kill process on port {port}: {e}")
        return False

def _rotate_log_file(log_path: Path, max_bytes: int = 10 * 1024 * 1024, backup_count: int = 3) -> None:
    """Rotate a log file if it exceeds max_bytes, keeping up to backup_count old files."""
    try:
        if not log_path.exists() or log_path.stat().st_size <= max_bytes:
            return
        for idx in range(backup_count - 1, 0, -1):
            src = log_path.with_name(f"{log_path.name}.{idx}")
            dst = log_path.with_name(f"{log_path.name}.{idx + 1}")
            if src.exists():
                src.replace(dst)
        if log_path.exists():
            log_path.replace(log_path.with_name(f"{log_path.name}.1"))
    except Exception as e:
        logger.debug(f"Could not rotate log {log_path}: {e}")


def _start_twa_stack() -> None:
    """Start the TWA FastAPI dashboard server. Localhost only — no tunnels."""
    if not _is_true(os.getenv("TWA_AUTOSTART", "1")):
        return

    root_dir = Path(__file__).resolve().parent
    server_script = root_dir / "dashboard/server.py"
    if not server_script.exists():
        logger.warning("TWA server script not found, skipping Mini App bootstrap")
        return

    twa_port = os.getenv("TWA_PORT", "5000").strip() or "5000"
    try:
        twa_port_int = int(twa_port)
    except ValueError:
        logger.warning(f"Invalid TWA_PORT='{twa_port}', fallback to 5000")
        twa_port = "5000"
        twa_port_int = 5000

    # If the port is already occupied, check if it's an existing healthy AfterDark server
    if _is_port_open("127.0.0.1", twa_port_int):
        if _check_health_url(f"http://127.0.0.1:{twa_port_int}/api/health", timeout=3):
            logger.info(f"✓ Dashboard server is already running and healthy on port {twa_port}. Reusing existing instance.")
            _start_frontend_dev()
            _start_auto_tunnel()
            return
        else:
            logger.info(f"Port {twa_port} occupied by unresponsive process — cleaning up...")
            _kill_port_process(twa_port_int)
            if _is_port_open("127.0.0.1", twa_port_int):
                logger.warning(f"Could not free port {twa_port}. TWA may not start correctly.")

    os.environ["TWA_PORT"] = twa_port
    server_env = os.environ.copy()
    server_env.setdefault("TELEGRAM_GALLERY_AUTH", "auto")
    server_env["TWA_PORT"] = twa_port
    if not server_env.get("TWA_AI_TEXT_MODEL", "").strip():
        server_env["TWA_AI_TEXT_MODEL"] = "dolphin-llama3:8b"
    if not server_env.get("TWA_AI_TEXT_FALLBACK_MODELS", "").strip():
        server_env["TWA_AI_TEXT_FALLBACK_MODELS"] = "gemma3:4b"

    logs_dir = root_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    dashboard_log_path = logs_dir / "dashboard_server.log"
    _rotate_log_file(dashboard_log_path, max_bytes=10 * 1024 * 1024, backup_count=3)
    # Keep file handle open for the lifetime of the subprocess
    _dashboard_log_fh = open(dashboard_log_path, "a", encoding="utf-8")
    _aux_processes.append(_dashboard_log_fh)  # store so it isn't GC'd

    server_proc = subprocess.Popen(
        [sys.executable, str(server_script)],
        cwd=str(root_dir),
        env=server_env,
        stdout=_dashboard_log_fh,
        stderr=_dashboard_log_fh,
    )

    _aux_processes.append(server_proc)

    # Actively poll until the backend is ready (up to 40 seconds)
    logger.info(f"Waiting for dashboard server to bind on port {twa_port}...")
    deadline = time.time() + 40
    backend_ready = False
    while time.time() < deadline:
        if server_proc.poll() is not None:
            logger.warning(
                f"TWA backend exited early (exit code {server_proc.returncode}). "
                f"Check logs/dashboard_server.log for details."
            )
            return
        if _is_port_open("127.0.0.1", twa_port_int):
            backend_ready = True
            break
    if not backend_ready:
        logger.warning(
            f"Dashboard server did not bind on port {twa_port} within 40 seconds. "
            f"Check logs/dashboard_server.log for errors."
        )
        return

    logger.info(f"TWA dashboard ready on http://localhost:{twa_port}")
    _start_frontend_dev()
    _start_auto_tunnel()


def _start_frontend_dev() -> None:
    """Start the Vite frontend development server if the folder exists."""
    root_dir = Path(__file__).resolve().parent
    frontend_dir = root_dir / "dashboard/frontend"
    
    if not frontend_dir.exists():
        return

    logger.info("Starting frontend development server (Vite) on http://localhost:3000...")
    
    vite_log_path = root_dir / "logs" / "vite.log"
    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    _vite_log_fh = open(vite_log_path, "a", encoding="utf-8")
    _aux_processes.append(_vite_log_fh)

    frontend_proc = subprocess.Popen(
        [npm_cmd, "run", "dev"],
        cwd=str(frontend_dir),
        stdout=_vite_log_fh,
        stderr=_vite_log_fh,
    )
    _aux_processes.append(frontend_proc)
    logger.info("Frontend dev server started — output: logs/vite.log")


def _find_cloudflared() -> str | None:
    # Check common Windows install paths and local tools directory
    root_dir = Path(__file__).resolve().parent
    candidates = [
        str(root_dir / "tools" / "cloudflared.exe"),
        str(root_dir / "tools" / "cloudflared" / "cloudflared.exe"),
        r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        r"C:\Program Files\cloudflared\cloudflared.exe",
        "cloudflared",
    ]
    for c in candidates:
        found = shutil.which(c) or (c if os.path.exists(c) else None)
        if found:
            return found
    return None


def _choose_tunnel_provider(cloudflared_exe: str | None, configured: str) -> str:
    return "cloudflared"


def _read_tunnel_url_from_log(log_paths, timeout: int = 30, proc: subprocess.Popen | None = None) -> str | None:
    """Parse the HTTPS tunnel URL from one or more log files (cloudflare or lhr.life)."""
    import time as _time
    if isinstance(log_paths, Path):
        log_paths = [log_paths]
    deadline = _time.time() + timeout
    # Match Cloudflare quick-tunnel subdomains (excluding api./www.) and localhost.run URLs
    url_re = re.compile(r"https://(?!api\.|www\.)[a-zA-Z0-9\-]+\.(trycloudflare\.com|lhr\.life)")
    while _time.time() < deadline:
        for log_path in log_paths:
            try:
                if log_path.exists():
                    text = log_path.read_text(encoding="utf-8", errors="ignore")
                    match = url_re.search(text)
                    if match:
                        return match.group(0)
            except Exception:
                pass
        if proc is not None and proc.poll() is not None:
            break
        _time.sleep(0.8)
    return None


def _empty_ssh_config_path(root_dir: Path) -> Path:
    target = root_dir / "data" / "empty_ssh_config"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_text("", encoding="utf-8")
    return target


def _build_localhostrun_command(root_dir: Path, twa_port: int) -> list[str]:
    ssh_config_path = _empty_ssh_config_path(root_dir)
    return [
        "ssh",
        "-F", str(ssh_config_path),
        "-o", "StrictHostKeyChecking=no",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-o", "IdentitiesOnly=yes",
        "-R", f"80:127.0.0.1:{twa_port}",
        "nokey@localhost.run",
    ]


def _resolve_ca_bundle() -> str | None:
    explicit = os.getenv("TWA_CLOUDFLARE_CA_POOL", "").strip()
    if explicit and os.path.exists(explicit):
        return explicit

    root_dir = Path(__file__).resolve().parent
    combined_path = root_dir / "data" / "ca_bundle.pem"
    try:
        pem_parts: list[str] = []
        try:
            import certifi
            ca_path = certifi.where()
            if ca_path and os.path.exists(ca_path):
                pem_parts.append(Path(ca_path).read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            pass

        if os.name == "nt":
            import ssl
            for store in ("ROOT", "CA"):
                try:
                    for der_bytes, enc_type, _trust in ssl.enum_certificates(store):
                        if enc_type == "x509_asn":
                            pem_parts.append(ssl.DER_cert_to_PEM_cert(der_bytes))
                except Exception:
                    pass

        if pem_parts:
            combined_path.parent.mkdir(parents=True, exist_ok=True)
            combined_path.write_text("\n".join(pem_parts), encoding="utf-8")
            return str(combined_path)
    except Exception:
        pass
    return None


def _build_cloudflared_command(cloudflared_exe: str, twa_port: int) -> list[str]:
    protocol = os.getenv("TWA_CLOUDFLARE_PROTOCOL", "auto").strip() or "auto"
    tunnel_token = os.getenv("TWA_CLOUDFLARE_TOKEN", "").strip()
    ca_pool = _resolve_ca_bundle()
    extra_args = ["--origin-ca-pool", ca_pool] if ca_pool else []
    if tunnel_token:
        return [
            cloudflared_exe,
            "tunnel",
            "--no-autoupdate",
            "--protocol", protocol,
            *extra_args,
            "run",
            "--token", tunnel_token,
        ]
    return [
        cloudflared_exe,
        "tunnel",
        "--no-autoupdate",
        "--protocol", protocol,
        *extra_args,
        "--url",
        f"http://127.0.0.1:{twa_port}",
    ]


def _start_auto_tunnel() -> None:
    """Start a Cloudflare Tunnel and keep it alive."""
    if not _is_true(os.getenv("TWA_TUNNEL_AUTOSTART", "1")):
        logger.info("TWA_TUNNEL_AUTOSTART=0 — skipping tunnel.")
        return

    explicit_url = os.getenv("TWA_PUBLIC_URL", "").strip()
    twa_port = int(os.getenv("TWA_PORT", "5000") or "5000")
    if explicit_url.startswith("https://"):
        logger.info(f"TWA_PUBLIC_URL set explicitly — skipping auto-tunnel: {explicit_url[:60]}")
        _persist_twa_public_url(Path(__file__).resolve().parent, explicit_url)
        import threading
        threading.Thread(
            target=_notify_bot_website_url,
            args=(Path(__file__).resolve().parent, explicit_url, twa_port),
            daemon=True,
            name="twa-url-notifier",
        ).start()
        return

    root_dir = Path(__file__).resolve().parent
    logs_dir = root_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    cloudflared_exe = _find_cloudflared()
    ssh_exe = shutil.which("ssh")
    configured_provider = os.getenv("TWA_TUNNEL_PROVIDER", "auto").strip().lower() or "auto"
    if configured_provider == "localhost.run":
        initial_provider = "localhost.run" if ssh_exe else None
    elif configured_provider == "cloudflared":
        initial_provider = "cloudflared" if cloudflared_exe else None
    else:
        initial_provider = "cloudflared" if cloudflared_exe else ("localhost.run" if ssh_exe else None)

    if not initial_provider:
        logger.warning("Neither cloudflared nor ssh was found. Auto-tunnel is disabled.")
        return

    def _wait_tunnel_registered(log_paths, timeout: int = 20, proc: subprocess.Popen | None = None) -> bool:
        import time as _time
        deadline = _time.time() + timeout
        while _time.time() < deadline:
            for lp in log_paths:
                try:
                    if lp.exists():
                        txt = lp.read_text(encoding="utf-8", errors="ignore")
                        if "Registered tunnel connection" in txt:
                            return True
                except Exception:
                    pass
            if proc is not None and proc.poll() is not None:
                break
            _time.sleep(0.5)
        return False

    def _launch_tunnel(provider_name: str, log_fh, err_fh):
        if provider_name == "localhost.run":
            cmd = _build_localhostrun_command(root_dir, twa_port)
            return subprocess.Popen(cmd, stdout=log_fh, stderr=err_fh)
        cmd = _build_cloudflared_command(cloudflared_exe, twa_port)
        env = os.environ.copy()
        ca_pool = _resolve_ca_bundle()
        if ca_pool:
            env.setdefault("SSL_CERT_FILE", ca_pool)
        return subprocess.Popen(cmd, stdout=log_fh, stderr=err_fh, env=env)

    def _tunnel_worker():
        import time as _time
        active_provider = initial_provider
        consecutive_failures = 0

        while True:
            logger.info(f"Starting {active_provider} tunnel...")
            log_path = logs_dir / "tunnel.log"
            err_path = logs_dir / "tunnel_err.log"
            for f in (log_path, err_path):
                try:
                    f.write_text("", encoding="utf-8")
                except Exception:
                    pass

            proc = None
            try:
                log_fh = open(log_path, "a", encoding="utf-8")
                err_fh = open(err_path, "a", encoding="utf-8")
                _aux_processes.extend([log_fh, err_fh])
                proc = _launch_tunnel(active_provider, log_fh, err_fh)
                _aux_processes.append(proc)
                log_paths = [log_path, err_path]
            except Exception as e:
                logger.warning(f"{active_provider} failed to launch: {e}. Retrying...")
                consecutive_failures += 1
                if configured_provider == "auto" and active_provider == "cloudflared" and ssh_exe:
                    logger.info("Switching tunnel fallback to localhost.run (SSH)...")
                    active_provider = "localhost.run"
                    _time.sleep(2)
                else:
                    _time.sleep(min(60, 5 * consecutive_failures))
                continue

            public_url = _read_tunnel_url_from_log(log_paths, timeout=45, proc=proc)
            if public_url:
                if active_provider == "cloudflared":
                    registered = _wait_tunnel_registered(log_paths, timeout=20, proc=proc)
                else:
                    registered = proc.poll() is None

                if registered:
                    consecutive_failures = 0
                    logger.info(f"✅ Tunnel active ({active_provider}): {public_url}")
                    _persist_twa_public_url(root_dir, public_url)
                    try:
                        _time.sleep(2)
                        _sync_menu_buttons(root_dir, public_url)
                        logger.info("✅ Telegram persistent menu button cleared; use /gallery for a fresh Mini App link")
                    except Exception as e:
                        logger.warning(f"Menu button sync failed: {e}")
                    _notify_bot_website_url(root_dir, public_url, twa_port=twa_port)
                    while proc.poll() is None:
                        _time.sleep(60)
                        if proc.poll() is not None:
                            break
                        if not _check_health_url(f"http://127.0.0.1:{twa_port}/api/health", timeout=5):
                            logger.warning(f"Local dashboard on port {twa_port} is busy or unreachable; keeping tunnel alive.")
                else:
                    consecutive_failures += 1
                    logger.warning(f"{active_provider} created {public_url} but failed to register edge connection.")
                    with suppress(Exception):
                        proc.terminate()
            else:
                consecutive_failures += 1
                logger.warning(f"{active_provider} did not return a valid tunnel URL.")

            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            finally:
                for fh in (log_fh, err_fh):
                    try:
                        fh.close()
                    except Exception:
                        pass

            # Automatic failover in auto mode when cloudflared fails (e.g., api.trycloudflare.com TLS/rate limit)
            if configured_provider == "auto":
                if active_provider == "cloudflared" and ssh_exe:
                    logger.warning("Cloudflare quick tunnel unavailable — failing over to localhost.run (SSH)...")
                    active_provider = "localhost.run"
                    _time.sleep(2)
                    continue
                if active_provider == "localhost.run" and cloudflared_exe and consecutive_failures >= 2:
                    logger.warning("localhost.run exited — retrying cloudflared...")
                    active_provider = "cloudflared"
                    consecutive_failures = 0

            backoff = min(45, 5 * max(1, consecutive_failures))
            logger.warning(f"Tunnel process exited — restarting in {backoff}s...")
            _time.sleep(backoff)

    import threading
    t = threading.Thread(target=_tunnel_worker, daemon=True, name="tunnel-watchdog")
    t.start()
    logger.info(f"Tunnel watchdog started ({initial_provider}).")


def _stop_aux_processes() -> None:
    """Forcefully stop all auxiliary processes and close log file handles."""
    for proc in reversed(_aux_processes):
        try:
            # File handles stored alongside processes — just close them
            if hasattr(proc, 'write') and hasattr(proc, 'close'):
                try:
                    proc.close()
                except Exception:
                    pass
                continue

            if proc and proc.poll() is None:
                if os.name == 'nt':
                    # On Windows, taskkill /T /F ensures the entire process tree (e.g. npm -> node) is killed
                    try:
                        subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], 
                                     capture_output=True, check=False)
                    except Exception:
                        proc.terminate()
                else:
                    proc.terminate()
                
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except:
                        pass
        except Exception:
            try:
                if proc and hasattr(proc, 'kill'):
                    proc.kill()
            except Exception:
                pass

    _aux_processes.clear()

# Register cleanup on any exit
atexit.register(_stop_aux_processes)


# ==================== PYROGRAM CLIENT ====================


def _build_bot_client() -> Client:
    # --- Smart Session Logic ---
    # Default to file-based sessions on local/Windows to prevent FloodWait during restarts.
    is_local = os.name == 'nt' or os.getenv("IS_LOCAL", "0") == "1"
    session_in_memory_default = "0" if is_local else "1"
    
    session_name = os.getenv("BOT_SESSION_NAME", "afterdark_bot").strip() or "afterdark_bot"
    session_in_memory = os.getenv("BOT_SESSION_IN_MEMORY", session_in_memory_default).strip().lower() in {"1", "true", "yes", "on"}
    session_workdir = os.getenv("BOT_SESSION_WORKDIR", "data").strip()
    
    if not os.path.exists(session_workdir):
        os.makedirs(session_workdir, exist_ok=True)

    client_kwargs = {
        "api_id": API_ID,
        "api_hash": API_HASH,
        "bot_token": BOT_TOKEN,
        "in_memory": session_in_memory,
        "workdir": session_workdir,
    }

    if session_in_memory:
        logger.info("Using in-memory bot session (BOT_SESSION_IN_MEMORY=1).")
    else:
        logger.info(f"Using file-based bot session '{session_name}' in '{session_workdir}/'.")

    return Client(session_name, **client_kwargs)


app = _build_bot_client()

# ==================== SHUTDOWN HANDLER ====================

async def shutdown(signal_name, loop):
    """Enhanced graceful shutdown handler with timeout and cleanup"""
    logger.info(f"Received signal {signal_name}: Initiating graceful shutdown...")
    
    # Set shutdown timeout
    shutdown_timeout = 30
    
    try:
        # Stop accepting new requests
        logger.info("Stopping bot client...")
        await asyncio.wait_for(app.stop(), timeout=10)
        logger.info("✓ Telegram client stopped successfully")
    except asyncio.TimeoutError:
        logger.error("â±ï¸ Timeout while stopping client - forcing shutdown")
    except Exception as e:
        logger.warning(f"âš ï¸ Error stopping client: {e}")
    
    # Cancel all running tasks gracefully
    tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if tasks:
        logger.info(f"Cancelling {len(tasks)} pending tasks...")
        
        for task in tasks:
            task.cancel()
        
        # Wait for tasks to complete cancellation
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=10
            )
            logger.info("✓ All tasks cancelled successfully")
        except asyncio.TimeoutError:
            logger.warning("â±ï¸ Some tasks did not cancel in time")
    
    # Log final metrics
    logger.info("📊 Final metrics:")
    logger.info(f"\n{metrics.get_summary()}")
    
    logger.info("Goodbye! 👋")
    _stop_aux_processes()
    loop.stop()

def handle_exception(loop, context):
    msg = context.get("exception", context["message"])
    logger.error(f"Unhandled exception: {msg}")

# ==================== MAIN ENTRY POINT ====================

def print_banner():
    """Print a professional startup rectangle with runtime metadata."""
    import sys

    if (sys.stdout.encoding or "").lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    width = 84
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pid = os.getpid()
    system = platform.system()
    workdir = os.getcwd()

    def _line(text: str) -> str:
        return f"| {text:<{width - 4}} |"

    try:
        top = "+" + ("=" * (width - 2)) + "+"
        sep = "|" + ("-" * (width - 2)) + "|"
        print(f"\n\033[1;36m{top}\033[0m")
        print(f"\033[1;36m{_line('AfterDark'.center(width - 4))}\033[0m")
        print(f"\033[1;36m{_line('Production Ready - Stable Build'.center(width - 4))}\033[0m")
        print(f"\033[1;36m{sep}\033[0m")
        print(f"\033[1;37m{_line(f'Bot Name : {BOT_NAME}')}\033[0m")
        print(f"\033[1;37m{_line(f'Version  : {BOT_VERSION}')}\033[0m")
        print(f"\033[1;37m{_line(f'Release  : {VERSION_DATE}')}\033[0m")
        print(f"\033[1;37m{_line(f'PID      : {pid}')}\033[0m")
        print(f"\033[1;37m{_line(f'System   : {system}')}\033[0m")
        print(f"\033[1;37m{_line(f'Started  : {now}')}\033[0m")
        print(f"\033[1;37m{_line(f'Workdir  : {workdir}')}\033[0m")
        print(f"\033[1;36m{top}\033[0m")
    except UnicodeEncodeError:
        print("\n+===============================+")
        print("|           AfterDark          |")
        print("|-------------------------------|")
        print(f"| Version : {BOT_VERSION:<20} |")
        print(f"| Started : {now:<20} |")
        print("+===============================+\n")

async def sync_group_history(client: Client):
    """
    Skipped: Delegate history sync to the website dashboard (User Session).
    The bot only handles real-time link processing to avoid method restrictions.
    """
    logger.info("ℹ️ History sync delegated to website (User Session).")


def run_web_only(port: int = 5000) -> None:
    """Run only the Web Dashboard (FastAPI) and frontend dev server, without Telegram bot or tunnel."""
    if not _check_single_instance("afterdark_web"):
        return

    root_dir = Path(__file__).resolve().parent
    server_script = root_dir / "dashboard/server.py"
    if not server_script.exists():
        logger.error("TWA server script not found at dashboard/server.py")
        return

    width = 84
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pid = os.getpid()
    top = "+" + ("=" * (width - 2)) + "+"
    sep = "|" + ("-" * (width - 2)) + "|"
    print(f"\n\033[1;36m{top}\033[0m")
    print(f"\033[1;36m| {'AfterDark Web Gallery (Local Mode)'.center(width - 4)} |\033[0m")
    print(f"\033[1;36m| {'Independent Local Web Server — No Bot, No Tunnels'.center(width - 4)} |\033[0m")
    print(f"\033[1;36m{sep}\033[0m")
    print(f"\033[1;37m| Local Website : http://localhost:{port:<50} |\033[0m")
    print(f"\033[1;37m| Vite Dev      : http://localhost:3000{' ' * 43} |\033[0m")
    print(f"\033[1;37m| PID           : {pid:<64} |\033[0m")
    print(f"\033[1;37m| Started       : {now:<64} |\033[0m")
    print(f"\033[1;36m{top}\033[0m\n")

    if _is_port_open("127.0.0.1", port):
        if not _check_health_url(f"http://127.0.0.1:{port}/api/health", timeout=2):
            logger.info(f"Port {port} occupied — cleaning up old process...")
            _kill_port_process(port)

    os.environ["TWA_PORT"] = str(port)
    os.environ["TWA_TUNNEL_AUTOSTART"] = "0"
    os.environ["TWA_SYNC_TELEGRAM"] = "0"

    server_env = os.environ.copy()
    server_env["TWA_PORT"] = str(port)
    server_env["TWA_TUNNEL_AUTOSTART"] = "0"
    server_env["TWA_SYNC_TELEGRAM"] = "0"

    logs_dir = root_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    dashboard_log_path = logs_dir / "dashboard_server.log"
    _dashboard_log_fh = open(dashboard_log_path, "a", encoding="utf-8")
    _aux_processes.append(_dashboard_log_fh)

    server_proc = subprocess.Popen(
        [sys.executable, str(server_script)],
        cwd=str(root_dir),
        env=server_env,
        stdout=_dashboard_log_fh,
        stderr=_dashboard_log_fh,
    )
    _aux_processes.append(server_proc)

    _start_frontend_dev()

    logger.info(f"🚀 AfterDark Web Server is LIVE at http://localhost:{port}")
    logger.info("Press Ctrl+C to stop.")

    try:
        while server_proc.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("\nStopping AfterDark Web Server...")
    finally:
        _stop_aux_processes()
        _release_single_instance("afterdark_web")
        logger.info("Web server shutdown complete.")


def run_miniapp_only(port: int = 5001) -> None:
    """Run only the Telegram Mini App server and Cloudflare Tunnel, independent of Bot and Local Website."""
    if not _check_single_instance("afterdark_miniapp"):
        return

    root_dir = Path(__file__).resolve().parent
    server_script = root_dir / "dashboard/server.py"
    if not server_script.exists():
        logger.error("TWA server script not found at dashboard/server.py")
        return

    width = 84
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pid = os.getpid()
    top = "+" + ("=" * (width - 2)) + "+"
    sep = "|" + ("-" * (width - 2)) + "|"
    print(f"\n\033[1;36m{top}\033[0m")
    print(f"\033[1;36m| {'AfterDark Mini App (TWA + Tunnel)'.center(width - 4)} |\033[0m")
    print(f"\033[1;36m| {'Independent Mini App Server — No Bot, No Local Vite'.center(width - 4)} |\033[0m")
    print(f"\033[1;36m{sep}\033[0m")
    print(f"\033[1;37m| Mini App Port : http://127.0.0.1:{port:<47} |\033[0m")
    print(f"\033[1;37m| PID           : {pid:<64} |\033[0m")
    print(f"\033[1;37m| Started       : {now:<64} |\033[0m")
    print(f"\033[1;36m{top}\033[0m\n")

    if _is_port_open("127.0.0.1", port):
        if not _check_health_url(f"http://127.0.0.1:{port}/api/health", timeout=2):
            logger.info(f"Port {port} occupied — cleaning up old process...")
            _kill_port_process(port)

    os.environ["TWA_PORT"] = str(port)
    os.environ["TWA_TUNNEL_AUTOSTART"] = "1"
    os.environ.setdefault("TWA_SYNC_TELEGRAM", "1")

    server_env = os.environ.copy()
    server_env["TWA_PORT"] = str(port)
    server_env.setdefault("TELEGRAM_GALLERY_AUTH", "auto")

    logs_dir = root_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    miniapp_log_path = logs_dir / "miniapp_server.log"
    _rotate_log_file(miniapp_log_path, max_bytes=10 * 1024 * 1024, backup_count=3)
    _miniapp_log_fh = open(miniapp_log_path, "a", encoding="utf-8")
    _aux_processes.append(_miniapp_log_fh)

    server_proc = subprocess.Popen(
        [sys.executable, str(server_script)],
        cwd=str(root_dir),
        env=server_env,
        stdout=_miniapp_log_fh,
        stderr=_miniapp_log_fh,
    )
    _aux_processes.append(server_proc)

    logger.info(f"Waiting for Mini App server to bind on port {port}...")
    deadline = time.time() + 40
    backend_ready = False
    while time.time() < deadline:
        if server_proc.poll() is not None:
            logger.warning(f"Mini App server exited early (code {server_proc.returncode}). Check logs/miniapp_server.log.")
            _stop_aux_processes()
            _release_single_instance("afterdark_miniapp")
            return
        if _is_port_open("127.0.0.1", port):
            backend_ready = True
            break
        time.sleep(0.5)

    if not backend_ready:
        logger.warning(f"Mini App server did not bind on port {port} within 40s.")
        _stop_aux_processes()
        _release_single_instance("afterdark_miniapp")
        return

    logger.info(f"✓ Mini App backend ready on http://127.0.0.1:{port}")
    _start_auto_tunnel()
    logger.info("Press Ctrl+C to stop.")

    try:
        while server_proc.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("\nStopping AfterDark Mini App...")
    finally:
        _stop_aux_processes()
        _release_single_instance("afterdark_miniapp")
        logger.info("Mini App shutdown complete.")


async def main(instance_name: str = "afterdark"):
    """Main bot entry point with enhanced error handling and monitoring"""
    print_banner()
    if not _check_single_instance(instance_name):
        return

    # Step 1: Validate configuration
    logger.info("Validating configuration...")
    try:
        validate_configuration(raise_on_error=True)
        logger.info("✓ Configuration validated successfully")
    except ValueError as e:
        logger.critical(f"Configuration validation failed: {e}")
        return
    
    # Step 2: Setup directories
    logger.info("Initializing system directories...")
    setup_directories()
    logger.info("✓ Directories initialized")
    
    # Step 3: Setup handlers
    logger.info("Setting up command and callback handlers...")
    setup_command_handlers(app)
    setup_callback_handlers(app)
    setup_media_sync_handlers(app)
    logger.info("✓ Handlers configured")

    # Step 3.5: Start Mini App dashboard (localhost only)
    try:
        _start_twa_stack()
    except Exception as e:
        logger.warning(f"TWA bootstrap failed, continuing bot-only mode: {e}")

    
    # Step 4: Start bot with retry logic
    logger.info("Connecting to Telegram API...")
    max_retries = 3
    retry_count = 0
    
    while retry_count < max_retries:
        try:
            await app.start()
            me = await app.get_me()
            
            # Set bot commands for autocomplete
            await app.set_bot_commands([
                BotCommand("start", "Start the bot"),
                BotCommand("help", "Get help instructions"),
                BotCommand("stats", "View download statistics"),
                BotCommand("videy", "View your Videy CDN links"),
                BotCommand("version", "Check bot version"),
                BotCommand("health", "System health status"),
                BotCommand("cleanup", "View & manage disk storage"),
                BotCommand("chat", "Chat with the AI Assistant"),
                BotCommand("get_following", "Scrape a Twitter user's following list"),
                BotCommand("x_media", "Download media from an X username"),
                BotCommand("redgifs_media", "Download all gifs from a RedGifs username")
            ])
            
            logger.info(f"✅ Bot '{me.first_name}' (@{me.username}) is now LIVE!")
            logger.info(f"🆔 Bot ID: {me.id}")
            logger.info(f"📅 Start Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            logger.info("⌨️ Press Ctrl+C to stop")
            
            # Start Group History Sync in background
            asyncio.create_task(sync_group_history(app))

            # Step 5: Start health monitoring
            logger.info("Starting health monitor...")
            asyncio.create_task(start_health_monitor(app, interval=300))

            # Start periodic media auto-cleanup
            from core.media_cleaner import start_auto_cleanup
            asyncio.create_task(start_auto_cleanup())
            logger.info("Auto-cleanup task scheduled")
            
            # Step 6: Log initial metrics
            logger.info("📊 Metrics tracking enabled")
            
            # Keep the bot running
            await idle()
            break
            
        except (ApiIdInvalid, AuthKeyInvalid) as e:
            logger.critical("âŒ Invalid API_ID, API_HASH, or BOT_TOKEN")
            logger.critical("Please check your .env configuration file")
            return
            
        except ConnectionError as e:
            retry_count += 1
            if retry_count < max_retries:
                wait_time = 2 ** retry_count
                logger.warning(
                    f"âš ï¸ Connection failed (attempt {retry_count}/{max_retries}). "
                    f"Retrying in {wait_time}s..."
                )
                await asyncio.sleep(wait_time)
            else:
                logger.critical(f"âŒ Failed to connect after {max_retries} attempts")
                return
                
        except FloodWait as e:
            logger.warning(f"⚠️ Telegram FloodWait: Must wait {e.value} seconds before retrying...")
            await asyncio.sleep(e.value)
            continue
        except Exception as e:
            if "database is locked" in str(e).lower():
                retry_count += 1
                if retry_count < max_retries:
                    wait_time = 2 ** retry_count
                    logger.warning(
                        f"Pyrogram session database is locked (attempt {retry_count}/{max_retries}). "
                        f"Retrying in {wait_time}s..."
                    )
                    await asyncio.sleep(wait_time)
                    continue
                logger.critical(
                    "Failed to start bot because session database remained locked. "
                    "If another bot instance is running, stop it and retry. "
                    "Tip: keep BOT_SESSION_IN_MEMORY=1 to avoid file lock issues."
                )
                return
            logger.critical(f"Critical system failure: {e}", exc_info=True)
            metrics.increment_errors("critical_startup_error")
            return
            
    # Cleanup on exit
    try:
        if app.is_connected:
            logger.info("Disconnecting bot...")
            await app.stop()
            logger.info("✓ Bot disconnected")
    except Exception as e:
        logger.error(f"Error during cleanup: {e}")
    finally:
        _stop_aux_processes()
        _release_single_instance(instance_name)
        logger.info("Bot execution ended")


def main_bot_entry(instance_name: str = "afterdark") -> None:
    """Entry point for running the bot with proper async lifecycle and signal handling."""
    loop = asyncio.get_event_loop()
    
    def handle_exception(loop, context):
        msg = context.get("exception", context["message"])
        logger.error(f"Caught exception: {msg}")
        
    async def shutdown(signal_name, loop):
        logger.info(f"Received exit signal {signal_name}...")
        try:
            if app.is_connected:
                logger.info("Disconnecting bot...")
                await app.stop()
                logger.info("✓ Bot disconnected")
        except Exception as e:
            logger.error(f"Error during shutdown disconnect: {e}")
        finally:
            _stop_aux_processes()
            _release_single_instance(instance_name)
            
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        
        await asyncio.gather(*tasks, return_exceptions=True)
        loop.stop()

    if os.name != 'nt':
        signals = (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
        for s in signals:
            loop.add_signal_handler(
                s, lambda s=s: asyncio.create_task(shutdown(s.name, loop)))
    
    loop.set_exception_handler(handle_exception)

    try:
        loop.run_until_complete(main(instance_name=instance_name))
    except KeyboardInterrupt:
        logger.warning("\nBot stopped by user interrupt (KeyboardInterrupt)")
        try:
            if loop.is_running():
                loop.create_task(shutdown("SIGINT", loop))
            else:
                loop.run_until_complete(shutdown("SIGINT", loop))
        except Exception as e:
            logger.critical(f"Error executing emergency shutdown: {e}")
            _stop_aux_processes()
            _release_single_instance(instance_name)
    finally:
        _release_single_instance(instance_name)
        logger.info("System shutdown complete")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="AfterDark Service Launcher")
    parser.add_argument("--web-only", action="store_true", help="Run only the local web dashboard and frontend")
    parser.add_argument("--miniapp-only", action="store_true", help="Run only the Telegram Mini App server and Cloudflare tunnel")
    parser.add_argument("--bot-only", action="store_true", help="Run only the Telegram bot")
    parser.add_argument("--no-tunnel", action="store_true", help="Run bot + local web dashboard without Cloudflare tunnel")
    parser.add_argument("--port", type=int, default=5000, help="Web dashboard port (default: 5000)")
    parser.add_argument("--miniapp-port", type=int, default=int(os.getenv("TWA_MINIAPP_PORT", "5001") or "5001"), help="Mini App port (default: 5001)")
    args = parser.parse_args()

    if args.web_only:
        run_web_only(port=args.port)
        sys.exit(0)

    if args.miniapp_only:
        run_miniapp_only(port=args.miniapp_port)
        sys.exit(0)

    if args.no_tunnel:
        os.environ["TWA_TUNNEL_AUTOSTART"] = "0"

    if args.bot_only:
        os.environ["TWA_AUTOSTART"] = "0"
        os.environ["TWA_TUNNEL_AUTOSTART"] = "0"
        main_bot_entry(instance_name="afterdark_bot")
        sys.exit(0)

    main_bot_entry(instance_name="afterdark")



