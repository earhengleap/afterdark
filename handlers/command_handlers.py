import os
import re
import asyncio
import logging
import time
import json
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Optional, List, Dict, Tuple, Any
from pyrogram import Client, enums, filters
from pyrogram.types import Message, InputMediaPhoto, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from datetime import datetime

from config.settings import BOT_VERSION, VERSION_DATE, BOT_NAME, BOT_TOKEN, WEB_APP_URL, COOKIE_FILE
from core.log_manager import LogManager
from core.file_manager import FileManager
from core.metrics import metrics

logger = logging.getLogger("XVideoBot")


async def track_bot_action(action: str, user_id: int, username: str = None):
    """Track bot actions to visitors log (non-blocking)."""
    def _post() -> None:
        try:
            track_url = f"{WEB_APP_URL}/api/track/bot"
            data = json.dumps({
                "action": action,
                "user_id": user_id,
                "username": username,
            }).encode('utf-8')
            req = urllib.request.Request(
                track_url,
                data=data,
                headers={'Content-Type': 'application/json'},
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            logger.debug(f"Bot tracking error: {e}")

    # Fire-and-forget: run the blocking HTTP POST in a thread pool
    # so it never blocks the asyncio event loop.
    asyncio.create_task(asyncio.to_thread(_post))
from core.parsing.url_extractor import URLExtractor
from core.downloader import VideoDownloader
from core.image_downloader import ImageDownloader
from core.database import history_db
from core.uploader import safe_edit_text
from core.videy_uploader import VideyUploader
from core.videy_links import add_videy_link, get_videy_links
from core.media.video_processor import VideoProcessor
from core.formatting.videy_formatter import format_videy_message
from core.formatting.formatters import Formatter
from handlers.ai_handler import AIHandler
from resources.messages import Messages
from resources.keyboards import Keyboards
from users.users import log_user_action

from core.get_following_service import get_following_list, parse_cookies
from core.x_media_service import XMediaService
from core.reddit_service import RedditService
from core.redgifs_media_service import RedGifsMediaService
from models.enums import user_downloads
# Get logger
logger = logging.getLogger("AfterDark")

async def get_remote_file_size(url: str) -> float:
    """Get remote file size in MB via HEAD request"""
    try:
        req = urllib.request.Request(url, method='HEAD')
        req.add_header('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
        response = await asyncio.to_thread(urllib.request.urlopen, req, timeout=5)
        size_bytes = int(response.headers.get('Content-Length', 0))
        return size_bytes / (1024 * 1024)
    except Exception as e:
        logger.warning(f"Failed to get remote file size for {url}: {e}")
        return 0.0

async def send_direct_video_to_user(video_url: str, message: Message, user_id: int, username: str, app: Client):
    """Send a video directly from a URL to the user without downloading"""
    logger.info(f"Sending direct video from {video_url} to user {user_id}...")
    
    file_name = video_url.split('/')[-1] if '/' in video_url else "video.mp4"
    file_size_mb = await get_remote_file_size(video_url)
    formatted_url = format_url_for_display(video_url)
    if "videy.co" in (video_url or "").lower():
        add_videy_link(user_id, video_url, video_url)
    
    caption = (
        f"🎬 **Direct Download Successful**\n\n"
        f"🔗 **Source:** {formatted_url}\n"
        f"📁 **File:** `{file_name}`\n"
        f"💾 **Estimated Size:** {file_size_mb:.2f} MB\n"
        f"📥 **Requested by:** {username}\n"
        f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
        f"✅ X Video Downloader Bot"
    )
    
    status_msg = await message.reply_text(
        f"📤 **Sending video directly...**\n\n"
        f"🔗 `{video_url[:50]}...`\n"
        f"⏳ Telegram is processing the URL, please wait..."
    )
    
    try:
        await app.send_video(
            chat_id=message.chat.id,
            video=video_url,
            supports_streaming=True,
            caption=caption
        )
        
        # Track successful video send
        metrics.increment_videos(1)
        # We estimate bytes for metrics
        metrics.download_completed(success=True, bytes_downloaded=int(file_size_mb * 1024 * 1024))
        
        logger.info(f"Sent direct video to user {user_id}: {file_name}")
        await status_msg.delete()
        
    except Exception as e:
        logger.error(f"Error sending direct video: {e}")
        await safe_edit_text(
            status_msg,
            f"❌ **Error Sending Direct Video**\n\n"
            f"🔗 **URL:** `{video_url}`\n"
            f"⚠️ **Error:** {str(e)[:100]}\n\n"
            f"Telegram server might have rejected the direct link."
        )


def _read_cached_twa_public_url() -> str | None:
    custom_path = os.getenv("TWA_PUBLIC_URL_FILE", "").strip()
    if custom_path:
        target = Path(custom_path).expanduser()
    else:
        target = Path(__file__).resolve().parent.parent / "data" / "twa_public_url.txt"

    try:
        if not target.exists():
            return None
        url = target.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        return None

    if url.startswith("https://"):
        return url.rstrip("/") + "/"
    return None


def _is_twa_public_url_healthy(url: str) -> bool:
    normalized = url.strip().rstrip("/")
    if not normalized.startswith("https://"):
        return False

    health_url = normalized + "/api/health"
    try:
        import ssl
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(health_url, timeout=5, context=ctx) as response:
            if response.status != 200:
                return False
            body = json.loads(response.read().decode("utf-8"))
        return bool(body.get("ok"))
    except Exception:
        # Local ISP DNS may not resolve *.trycloudflare.com yet even while the tunnel is live for Telegram;
        # fall back to verifying the local dashboard server on TWA_PORT is healthy.
        twa_port = os.getenv("TWA_PORT", "5000").strip() or "5000"
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{twa_port}/api/health", timeout=2) as resp:
                if resp.status == 200:
                    body = json.loads(resp.read().decode("utf-8"))
                    return bool(body.get("ok"))
        except Exception:
            pass
        return False


def _discover_twa_public_url() -> str | None:
    explicit_url = os.getenv("TWA_PUBLIC_URL", "").strip()
    if explicit_url.startswith("https://"):
        if _is_twa_public_url_healthy(explicit_url):
            return explicit_url.rstrip("/") + "/"
        logger.warning(f"Ignoring unhealthy explicit TWA_PUBLIC_URL: {explicit_url[:50]}...")

    cached_url = _read_cached_twa_public_url()
    if cached_url:
        if _is_twa_public_url_healthy(cached_url):
            return cached_url
        logger.warning(f"Ignoring unhealthy cached TWA_PUBLIC_URL: {cached_url[:50]}...")

    return None


def _set_chat_menu_button(chat_id: int, web_app_url: str, text: str = "Open AfterDark") -> None:
    menu_button = {
        "type": "web_app",
        "text": text,
        "web_app": {"url": web_app_url.rstrip("/") + "/"},
    }
    payload = urllib.parse.urlencode(
        {
            "chat_id": str(chat_id),
            "menu_button": json.dumps(menu_button),
        }
    ).encode("utf-8")

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{BOT_TOKEN}/setChatMenuButton",
        data=payload,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        body = json.loads(response.read().decode("utf-8"))

    if not body.get("ok"):
        raise RuntimeError(f"setChatMenuButton failed: {body}")


async def _refresh_menu_for_chat(chat_id: int) -> None:
    if not str(chat_id).strip():
        return

    web_app_url = await asyncio.to_thread(_discover_twa_public_url)
    if not web_app_url:
        return

    try:
        await asyncio.to_thread(_set_chat_menu_button, chat_id, web_app_url)
        logger.info(f"Mini App menu refreshed for chat {chat_id}: {web_app_url}")
    except Exception as exc:
        logger.warning(f"Mini App menu refresh failed for chat {chat_id}: {exc}")


def _mini_app_inline_keyboard(web_app_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Open AfterDark (Mini App)",
                    web_app=WebAppInfo(url=web_app_url.rstrip("/") + "/"),
                )
            ]
        ]
    )

def get_version_info() -> str:
    """Get formatted version information"""
    from config.settings import CHANGELOG
    
    features = CHANGELOG.get(BOT_VERSION, [])
    features_text = "\n".join([f"• {feature}" for feature in features])
    
    return f"""🎬 **{BOT_NAME}**

📦 **Version:** {BOT_VERSION}
📅 **Release Date:** {VERSION_DATE}

**Features in this version:**
{features_text}

━━━━━━━━━━━━━━━━━━━━
*Stable Release • Production Ready*"""


def get_save_folder_display(file_path: str) -> str:
    """Return a human-readable platform save folder from a file path.
    
    Examples:
        .../media/videos/X/01-video.mp4   → 📂 media/videos/X/
        .../media/images/Reddit/01-a.jpg  → 📂 media/images/Reddit/
    """
    try:
        from config.paths import DOWNLOAD_FOLDER, IMAGES_FOLDER
        norm = os.path.normpath(file_path)
        folder = os.path.dirname(norm)
        # Try expressing as relative to the project root (cwd)
        try:
            rel = os.path.relpath(folder, os.getcwd())
        except ValueError:
            rel = folder
        return f"📂 `{rel}`"
    except Exception:
        return ""


def get_platform_from_url(url: str) -> str:
    """Return a platform display label from a URL string."""
    u = (url or "").lower()
    if 'x.com' in u or 'twitter.com' in u:
        return '𝕏 (Twitter)'
    if 'reddit.com' in u or 'redd.it' in u:
        return 'Reddit'
    if 'redgifs.com' in u:
        return 'RedGifs'
    if '91porn' in u or '91.porn' in u:
        return '91Porn'
    if 'papalah.com' in u:
        return 'Papalah'
    if 'bad.news' in u:
        return 'Bad.news'
    if 'videy.co' in u:
        return 'Videy'
    return 'Unknown'



def extract_x_username_and_url(url: str) -> tuple:
    """Extract X/Twitter username and profile URL from post URL"""
    try:
        patterns = [
            r'(?:https?://)?(?:x\.com|twitter\.com)/([a-zA-Z0-9_]+)(?:/status/\d+)?',
            r'(?:https?://)?(?:x\.com|twitter\.com)/([a-zA-Z0-9_]+)/?$'
        ]
        
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                username = match.group(1)
                profile_url = f"https://x.com/{username}"
                return f"@{username}", profile_url
        
        return "Unknown User", url
    except Exception:
        return "Unknown User", url

def format_url_for_display(url: str) -> str:
    """Format URL in code blocks for easy copying"""
    return f"```\n{url}\n```"

def build_status_callback(status_msg: Message, title: str):
    """Build a throttled async status callback for dynamic progress updates."""
    state = {"last_ts": 0.0, "last_pct": -1, "tick": 0}
    spinner = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]

    async def _callback(percent: int, stage: str):
        now = time.time()
        # Throttle frequent updates to avoid Telegram flood limits (1.25s interval).
        if percent < 100 and (now - state["last_ts"]) < 1.25:
            return
        state["tick"] += 1

        clamped = max(0, min(100, int(percent)))
        filled = int((clamped / 100) * 12)
        bar = ("▰" * filled) + ("▱" * (12 - filled))
        spin = spinner[state["tick"] % len(spinner)] if clamped < 100 else "✅"
        
        text = (
            f"⚡ **AFTERDARK MEDIA ENGINE**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 **Task:** {title}\n"
            f"🔄 **Status:** `{spin}` {stage}\n\n"
            f"`{bar}` **{clamped}%**\n\n"
            f"⏳ *Processing and packaging high-fidelity assets...*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        try:
            await status_msg.edit_text(text, disable_web_page_preview=True)
            state["last_ts"] = now
            state["last_pct"] = clamped
        except Exception:
            pass

    return _callback

async def send_videos_to_user(video_paths: list, message: Message, user_id: int, x_username: str, url: str, username: str, app: Client, status_msg: Optional[Message] = None):
    """Send multiple videos to user with proper formatting and live upload progress"""
    global user_downloads
    
    total_videos = len(video_paths)
    formatted_url = format_url_for_display(url)
    bulk_videy_links = []
    
    logger.info(f"Sending {total_videos} video(s) to user {user_id}...")
    
    for idx, video_path in enumerate(video_paths, 1):
        try:
            if not os.path.exists(video_path):
                logger.warning(f"Video file not found: {video_path}")
                continue
            
            file_size = os.path.getsize(video_path) / (1024 * 1024)
            file_name = os.path.basename(video_path)
            
            try:
                width, height = await asyncio.to_thread(VideoProcessor.get_resolution, video_path)
                if not width or not height:
                    width, height = 720, 1280
                resolution_text = f"{width}x{height}"
            except Exception:
                width, height = 720, 1280
                resolution_text = "Unknown"
            
            # Store video path for upload functionality
            video_key = f"{user_id}_v_{idx}"
            user_downloads[video_key] = video_path
            
            # Create caption based on source
            is_reddit = "reddit.com" in url or "redd.it" in url
            
            if is_reddit:
                # x_username is passed as "subreddit" or "author" from text_handler
                source_label = "Reddit"
                author_prefix = "" # We'll handle prefix in source_display
                source_display = x_username
            else:
                source_label = "X User"
                author_prefix = "@"
                source_display = f"{author_prefix}{x_username}"
            
            platform_label = get_platform_from_url(url)
            save_folder = get_save_folder_display(video_path)

            if total_videos > 1:
                caption = (
                    f"🎬 **Video {idx}/{total_videos}**\n\n"
                    f"🌐 **Platform:** {platform_label}\n"
                    f"👤 **{source_label}:** {source_display}\n"
                    f"🔗 **Source:** {formatted_url}\n"
                    f"📁 **File:** `{file_name}`\n"
                    f"📏 **Resolution:** {resolution_text}\n"
                    f"💾 **Size:** {file_size:.2f} MB\n"
                    f"📥 **Downloaded by:** {username}\n"
                    f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n"
                    f"🗂️ **Saved to:** {save_folder}\n\n"
                    f"✅ AfterDark Video Bot"
                )
            else:
                caption = (
                    f"🎬 **Download Successful**\n\n"
                    f"🌐 **Platform:** {platform_label}\n"
                    f"👤 **{source_label}:** {source_display}\n"
                    f"🔗 **Source:** {formatted_url}\n"
                    f"📁 **File:** `{file_name}`\n"
                    f"📏 **Resolution:** {resolution_text}\n"
                    f"💾 **Size:** {file_size:.2f} MB\n"
                    f"📥 **Downloaded by:** {username}\n"
                    f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n"
                    f"🗂️ **Saved to:** {save_folder}\n\n"
                    f"✅ AfterDark Video Bot"
                )

            videy_cdn_url = await VideyUploader.upload_video(video_path)
            if videy_cdn_url:
                add_videy_link(user_id, videy_cdn_url, url)
                if total_videos == 1:
                    caption += f"\n\nCDN: `{videy_cdn_url}`"
                else:
                    bulk_videy_links.append(videy_cdn_url)
                logger.info(f"Videy CDN link created for user {user_id}: {videy_cdn_url}")
            else:
                logger.info(f"Videy CDN link not created for {file_name}")

            # Generate thumbnail for better UX
            thumb_path = None
            try:
                from core.media.video_processor import VideoProcessor
                generated_thumb = await VideoProcessor.generate_thumbnail(video_path)
                if generated_thumb and os.path.exists(generated_thumb) and os.path.getsize(generated_thumb) > 0:
                    thumb_path = generated_thumb
            except Exception as e:
                logger.debug(f"Failed to generate thumbnail: {e}")

            # Real-time Telegram upload progress tracking
            last_upload_edit = [0.0]
            upload_spinner = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
            spin_idx = [0]

            async def _telegram_upload_progress(current: int, total_b: int):
                try:
                    now = time.time()
                    if (now - last_upload_edit[0]) < 1.25 and current < total_b:
                        return
                    last_upload_edit[0] = now
                    spin_idx[0] += 1
                    pct = int((current / total_b) * 100) if total_b > 0 else 0
                    filled = int((pct / 100) * 12)
                    bar = ("▰" * filled) + ("▱" * (12 - filled))
                    sp = upload_spinner[spin_idx[0] % len(upload_spinner)]

                    clean_name = os.path.basename(video_path)
                    if len(clean_name) > 32:
                        clean_name = clean_name[:29] + "..."

                    try:
                        curr_str = Formatter.size(current)
                        tot_str = Formatter.size(total_b)
                    except Exception:
                        curr_str = f"{current / (1024*1024):.1f} MB"
                        tot_str = f"{total_b / (1024*1024):.1f} MB"

                    up_text = (
                        f"⚡ **AFTERDARK DISPATCHER**\n"
                        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"📦 **Queue Item:** `{idx}/{total_videos}`\n"
                        f"🎬 **File:** `{clean_name}`\n"
                        f"🔄 **Status:** `{sp}` Uploading to Telegram...\n\n"
                        f"`{bar}` **{pct}%**\n\n"
                        f"💾 **Uploaded:** `{curr_str}` / `{tot_str}`\n"
                        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                        f"🚀 *Delivering video stream directly to your chat...*"
                    )
                    if status_msg:
                        await status_msg.edit_text(up_text, disable_web_page_preview=True)
                except Exception:
                    pass

            try:
                try:
                    await app.send_chat_action(message.chat.id, enums.ChatAction.UPLOAD_VIDEO)
                except Exception:
                    pass
                sent_msg = await app.send_video(
                    chat_id=message.chat.id,
                    video=video_path,
                    thumb=thumb_path,
                    width=width,
                    height=height,
                    supports_streaming=True,
                    caption=caption,
                    reply_markup=Keyboards.single_video_upload(video_key, user_id=user_id),
                    progress=_telegram_upload_progress if status_msg else None
                )
            finally:
                if thumb_path and os.path.exists(thumb_path):
                    try:
                        os.remove(thumb_path)
                    except Exception as e:
                        logger.debug(f"Failed to cleanup thumbnail: {e}")
            
            # Track successful video send
            file_size_bytes = os.path.getsize(video_path)
            metrics.increment_videos(1)
            metrics.download_completed(success=True, bytes_downloaded=file_size_bytes)
            # Start auto-upload timer ONLY for single video
            # For bulk, we'll do it on the summary message
            if total_videos == 1:
                from core.auto_scheduler import AutoScheduler
                await AutoScheduler.start_timer(
                    client=app,
                    message=sent_msg,
                    user_id=user_id,
                    content_type="video_single",
                    content_path=video_path,
                    duration=120
                )
            
            logger.info(f"Sent video {idx}/{total_videos}: {file_name}")
            
        except Exception as e:
            logger.error(f"Error sending video {idx}/{total_videos}: {e}", exc_info=True)
            await message.reply_text(
                f"❌ **Error Sending Video {idx}/{total_videos}**\n\n"
                f"📁 **File:** `{os.path.basename(video_path)}`\n"
                f"⚠️ **Error:** {str(e)[:100]}\n\n"
                f"The video was downloaded but couldn't be sent."
            )

    if total_videos > 1 and bulk_videy_links:
        unique_links = list(dict.fromkeys(bulk_videy_links))
        lines = [f"{i}. `{link}`" for i, link in enumerate(unique_links, 1)]
        header = "🔗 **Bulk Videy Links**\n\n"
        max_len = 3800
        current = header

        for line in lines:
            entry = line + "\n"
            if len(current) + len(entry) > max_len:
                await message.reply_text(current, disable_web_page_preview=False)
                current = header + entry
            else:
                current += entry

        if current.strip():
            await message.reply_text(current, disable_web_page_preview=False)

    # Clean up status message now that delivery is complete
    if status_msg:
        try:
            await status_msg.delete()
        except Exception:
            pass

async def process_shared_url(client: Client, message: Message, url: str, user_id: int, username: str):
    """
    Process URL shared via deep link and auto-download content
    
    Args:
        client: Pyrogram client
        message: Message object
        url: The X/Twitter URL to download
        user_id: User ID
        username: Username
    """
    try:
        # Try video download first
        status_msg = await message.reply_text(
            f"⚡ **AFTERDARK DOWNLOAD ENGINE**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 **Target:** `{url[:50]}...`\n"
            f"🔄 **Status:** `⠋` Initializing shared download...\n\n"
            f"`▰▱▱▱▱▱▱▱▱▱▱▱` **10%**\n\n"
            f"⏳ *Preparing real-time media stream pipeline...*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            disable_web_page_preview=True
        )
        
        # Extract X Username for caption
        x_username, profile_url = extract_x_username_and_url(url)
        
        video_paths, video_info = await VideoDownloader.download_with_progress(
            url=url,
            status_msg=status_msg,
            index=1,
            total=1,
            user_id=user_id
        )
        
        if video_paths and len(video_paths) > 0:
            # Use existing send function which handles formatting, upload progress, and buttons
            try:
                await send_videos_to_user(video_paths, message, user_id, x_username, url, username, client, status_msg=status_msg)
            except Exception as e:
                logger.error(f"Error sending video: {e}")
                await safe_edit_text(status_msg, f"❌ Error sending video: {str(e)[:100]}")
            return
        
        # Try image download
        await safe_edit_text(status_msg, "🖼️ **Trying image download...**")
        image_cb = build_status_callback(status_msg, "🖼️ Downloading Images")
        image_paths, image_info = await ImageDownloader.download(
            url,
            message,
            status_callback=image_cb,
            index=1,
            total=1,
        )
        
        if image_paths and len(image_paths) > 0:
            await safe_edit_text(status_msg, f"📤 **Sending {len(image_paths)} image(s)...**")
            
            # Send images as media group
            media_group = [InputMediaPhoto(img) for img in image_paths[:10]]
            await client.send_media_group(message.chat.id, media_group)
            
            await safe_edit_text(
                status_msg,
                f"✅ **Download Complete!**\n\n"
                f"📥 {len(image_paths)} image(s) sent successfully!"
            )
            return
        
        # No content found
        await safe_edit_text(
            status_msg,
            f"❌ **No Media Found**\n\n"
            f"The URL doesn't contain any downloadable videos or images.\n\n"
            f"Please try a different X post."
        )
        
    except Exception as e:
        logger.error(f"Error processing shared URL: {e}")
        await message.reply_text(
            f"❌ **Download Failed**\n\n"
            f"Error: {str(e)[:100]}\n\n"
            f"Please try again or use a different URL."
        )

def setup_command_handlers(app: Client):
    """Setup all command handlers"""
    
    @app.on_message(filters.private & filters.command("start"))
    async def start_handler(client: Client, message: Message) -> None:
        """Handle /start command with deep link support"""
        from core.database import history_db
        user_id = message.from_user.id
        user_name = message.from_user.first_name
        username = message.from_user.username

        # Refresh per-chat Mini App URL to prevent stale tunnel links.
        await _refresh_menu_for_chat(user_id)
        
        # Track metrics
        metrics.increment_commands("start")
        metrics.add_user(user_id)
        
        # Track bot action
        await track_bot_action("start", user_id, username)
        
        # Check for deep link parameter
        if len(message.command) > 1:
            param = message.command[1]
            
            # Import deep link helper
            from core.parsing.deep_link import DeepLinkHelper
            
            # Try to decode URL from deep link
            decoded_url = DeepLinkHelper.decode_url(param)
            
            if decoded_url:
                # Check for bulk mode
                is_bulk_mode = history_db.get_setting(user_id, "bulk_mode", "0") == "1"
                
                if is_bulk_mode:
                    history_db.add_to_queue(user_id, decoded_url)
                    queue_count = history_db.get_queue_count(user_id)
                    
                    await message.reply_text(
                        f"📦 **Added to Bulk Queue**\n\n"
                        f"🔗 Source: `{decoded_url[:50]}...`\n"
                        f"📊 **Queue Size:** {queue_count}\n\n"
                        f"__Link saved for later processing.__",
                        reply_markup=Keyboards.bulk_queue_menu(queue_count, True, user_id=user_id)
                    )
                    return

                # Auto-download from shared X link
                await message.reply_text(
                    f"🎯 **Auto-Download Started!**\n\n"
                    f"✨ Received from X Share!\n"
                    f"🔗 Processing: `{decoded_url[:50]}...`\n\n"
                    f"⏳ Please wait..."
                )
                
                # Process the URL automatically
                await process_shared_url(client, message, decoded_url, user_id, message.from_user.username or user_name)
                return
        
        # Normal start message with integrated Mini App dashboard button
        history_db.set_setting(user_id, "last_start_at", str(int(time.time())))
        web_app_url = await asyncio.to_thread(_discover_twa_public_url)
        keyboard = Keyboards.main_menu(user_id=user_id, web_app_url=web_app_url)
        welcome_text = Messages.welcome(user_name, user_id=user_id)
        version_footer = f"\n\n📦 **Version {BOT_VERSION}** • {VERSION_DATE}"
        await message.reply_text(welcome_text + version_footer, reply_markup=keyboard)

    @app.on_message(filters.private & filters.command(["gallery", "twa", "app"]))
    async def gallery_command_handler(client: Client, message: Message) -> None:
        """Handle /gallery command to open the Mini App"""
        user_id = message.from_user.id
        metrics.increment_commands("gallery")
        
        web_app_url = await asyncio.to_thread(_discover_twa_public_url)
        if web_app_url:
            await message.reply_text(
                "🚀 **AfterDark**\n\nTap below to launch the Mini App inside Telegram.",
                reply_markup=_mini_app_inline_keyboard(web_app_url),
            )
        else:
            await message.reply_text(
                "❌ **Mini App Not Ready**\n\nThe dashboard server or tunnel might be starting up. Please try again in a moment."
            )

    @app.on_message(filters.private & filters.command(["visitors", "stats_web", "logs"]))
    async def visitors_command_handler(client: Client, message: Message) -> None:
        """Handle /visitors command to open Analytics"""
        user_id = message.from_user.id
        metrics.increment_commands("visitors_web")
        
        web_app_url = await asyncio.to_thread(_discover_twa_public_url)
        if web_app_url:
            from dashboard.server import VISITORS_PAGE_PASSWORD
            # Deep link directly to the visitors page with the password
            analytics_url = web_app_url.rstrip("/") + f"/visitors?password={urllib.parse.quote(VISITORS_PAGE_PASSWORD)}"
            
            await message.reply_text(
                "📈 **Visitor Analytics**\n\nOpen the live tracking dashboard:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("Open Analytics", web_app=WebAppInfo(url=analytics_url))]
                ]),
            )
        else:
            await message.reply_text("❌ Dashboard URL not found. Ensure the bot is running on a public tunnel.")

    @app.on_message(filters.private & filters.command("help"))


    async def help_handler(client: Client, message: Message) -> None:
        """Handle /help command"""
        metrics.increment_commands("help")
        
        text = Messages.help_text()
        keyboard = Keyboards.back_to_main(user_id=message.from_user.id)
        await message.reply_text(text, reply_markup=keyboard)

    @app.on_message(filters.private & filters.command(["videy", "links"]))
    async def videy_links_handler(client: Client, message: Message) -> None:
        """Handle /videy command - read-only list of user's generated Videy links."""
        user_id = message.from_user.id
        metrics.increment_commands("videy")
        links = get_videy_links(user_id)

        if not links:
            await message.reply_text(
                "🔗 **Videy Links**\n\nNo links found yet.\n\nDownload a video first, then run `/videy`.",
                disable_web_page_preview=False,
            )
            return

        links = list(reversed(links))
        per_page = 10
        page = 1
        total_count = len(links)
        total_pages = max(1, (total_count + per_page - 1) // per_page)
        page_entries = links[:per_page]
        text = format_videy_message(page_entries, page, total_pages, total_count)
        keyboard = Keyboards.videy_pagination(page, total_pages, user_id=user_id)
        await message.reply_text(text, reply_markup=keyboard, disable_web_page_preview=False)

    @app.on_message(filters.private & filters.command(["stats", "stat"]))
    async def stats_handler(client: Client, message: Message) -> None:
        """Handle /stats command - Enhanced with bot metrics"""
        metrics.increment_commands("stats")
        
        stats_info = LogManager.get_stats()
        log = stats_info['log_data']
        
        sync_status = ""
        if not stats_info['synced']:
            sync_status = f"\n\n⚠️ Log entries: {stats_info['log_entries']} | Folder videos: {stats_info['actual_videos']}"
        
        # Add bot metrics
        bot_metrics = f"\n\n{metrics.get_summary()}"
        
        text = Messages.stats_text(log) + sync_status + bot_metrics
        keyboard = Keyboards.back_to_main(user_id=message.from_user.id)
        await message.reply_text(text, reply_markup=keyboard)

    @app.on_message(filters.private & filters.command(["version", "ver"]))
    async def version_handler(client: Client, message: Message) -> None:
        """Handle /version command"""
        metrics.increment_commands("version")
        
        version_text = get_version_info()
        keyboard = Keyboards.back_to_main(user_id=message.from_user.id)
        await message.reply_text(version_text, reply_markup=keyboard)
    
    @app.on_message(filters.private & filters.command(["health", "status"]))
    async def health_handler(client: Client, message: Message) -> None:
        """Handle /health command - Show bot health and system metrics"""
        metrics.increment_commands("health")
        
        from core.health_monitor import get_health_monitor
        
        # Create health monitor and check health
        health_monitor = get_health_monitor(app)
        health_data = await health_monitor.check_health()
        
        # Get health summary
        summary = health_monitor.get_health_summary()
        
        # Just show health summary without rate limits
        text = summary
        keyboard = Keyboards.back_to_main(user_id=message.from_user.id)
        await message.reply_text(text, reply_markup=keyboard)

    @app.on_message(filters.private & filters.command("get_following"))
    async def get_following_handler(client: Client, message: Message) -> None:
        """Handle /get_following command"""
        if len(message.command) < 2:
            await message.reply_text("⚠️ Please provide a username. Usage: `/get_following elonmusk`")
            return
            
        username = message.command[1].strip().replace("@", "")
        
        cookies_file = COOKIE_FILE
        if not os.path.exists(cookies_file):
            await message.reply_text("❌ System error: Cookie file missing. Cannot authenticate with Twitter.")
            return

        status_msg = await message.reply_text(f"🔍 **Starting scrape for @{username}...**\n\n⏳ Initializing...")
        
        try:
            cookies = parse_cookies(cookies_file)
            if not cookies.get('auth_token') or not cookies.get('ct0'):
                await status_msg.edit_text("❌ Authentication Error: Cookies are invalid or expired.")
                return

            def update_progress(msg: str):
                # Only update occasionally to avoid flood wait, or just log it
                # We'll rely on the background thread printing to console for detailed logs
                pass

            # Run synchronous scraping in a thread pool
            following_list = await asyncio.to_thread(
                get_following_list, 
                username, 
                cookies, 
                True, # resume mode
                update_progress
            )
            
            if following_list is None:
                await status_msg.edit_text(f"❌ Failed to get following list for @{username}. They might be suspended, private, or the cookies are expired.")
                return
                
            await status_msg.edit_text(f"✅ Scraping completed for @{username}. Found {len(following_list)} users. Preparing files...")

            txt_file = f"{username}_following.txt"
            json_file = f"{username}_following.json"
            
            # Send the files to the user
            docs_to_send = []
            if os.path.exists(txt_file):
                docs_to_send.append(txt_file)
            if os.path.exists(json_file):
                docs_to_send.append(json_file)
                
            for doc in docs_to_send:
                await message.reply_document(document=doc, caption=f"📑 Result for @{username}")
                # Optional: Delete the file after sending
                # try:
                #    os.remove(doc)
                # except Exception:
                #    pass
                
            # Clear state file if it exists
            state_file = f"{username}_state.json"
            if os.path.exists(state_file):
                try:
                    os.remove(state_file)
                except:
                    pass
                
        except Exception as e:
            logger.error(f"Scrape error: {e}")
            await status_msg.edit_text(f"❌ An error occurred during scraping: {str(e)[:100]}")


    @app.on_message(filters.private & filters.command(["x_media", "xmedia"]))
    async def x_media_handler(client: Client, message: Message) -> None:
        """Handle /x_media <username> [limit|all] [order] command.

        Order values: newest (default), oldest, random.
        """
        if len(message.command) < 2:
            await message.reply_text(
                "Examples:\n"
                "/x_media LZYWT02\n"
                "/x_media LZYWT02 10\n"
                "/x_media LZYWT02 oldest\n"
                "/x_media LZYWT02 10 oldest\n"
                "/x_media LZYWT02 random\n"
                "/x_media LZYWT02 all oldest\n\n"
                "Order: newest (default), oldest, random"
            )
            return

        username = message.command[1].strip().replace("@", "")
        limit = None
        order = "newest"
        valid_orders = {"newest", "oldest", "random"}

        for token in message.command[2:]:
            tok = token.strip().lower()
            if tok in valid_orders:
                order = tok
            elif tok == "all":
                limit = None
            else:
                try:
                    n = int(tok)
                    if n <= 0:
                        raise ValueError
                    limit = n
                except ValueError:
                    await message.reply_text(
                        f"Invalid argument: '{token}'.\n\n"
                        "Usage: /x_media <username> [limit|all] [order]\n"
                        "Order can be: newest, oldest, random"
                    )
                    return

        status_msg = await message.reply_text(
            f"Scanning media timeline...\n\n"
            f"Username: @{username}\n"
            f"Source: https://x.com/{username}/media\n"
            f"Limit: {limit if limit else 'ALL'}\n"
            f"Order: {order}\n\n"
            f"Collecting media posts..."
        )

        try:
            media_data = await XMediaService.fetch_media_data(
                username=username,
                limit=limit,
                cookies_file=COOKIE_FILE,
                order=order,
            )
            urls = media_data.get("post_urls", [])
            # Ensure /x_media never downloads the same status URL twice.
            urls = list(dict.fromkeys(urls))
            video_count = int(media_data.get("video_count", 0) or 0)
            image_count = int(media_data.get("image_count", 0) or 0)
            if not urls:
                await status_msg.edit_text(
                    f"No media posts found for @{username}.\n\n"
                    f"Make sure the account exists, is public, and cookies are valid."
                )
                return

            logger.info(
                f"/x_media scrape success for @{username}: posts={len(urls)}, videos={video_count}, images={image_count}, limit={limit or 'ALL'}, order={order}"
            )
            for link in urls:
                logger.info(f"/x_media link @{username}: {link}")

            await status_msg.edit_text(
                f"X Media Scrape Completed\n\n"
                f"Username: @{username}\n"
                f"Posts found: {len(urls)}\n"
                f"Videos found: {video_count}\n"
                f"Images found: {image_count}\n"
                f"Limit: {limit if limit else 'ALL'}\n"
                f"Order: {order}\n\n"
                f"Preparing links and starting download..."
            )

            max_len = 3800
            header = f"Media Post Links for @{username} ({order})\n\n"
            chunk = header
            for idx, link in enumerate(urls, 1):
                line = f"{idx}. {link}\n"
                if len(chunk) + len(line) > max_len:
                    await message.reply_text(chunk, disable_web_page_preview=True)
                    chunk = header + line
                else:
                    chunk += line
            if chunk.strip():
                await message.reply_text(chunk, disable_web_page_preview=True)

            await VideoDownloader.download_multiple(urls, message, message.from_user.id, status_msg)
        except Exception as e:
            logger.error(f"/x_media failed for @{username}: {e}", exc_info=True)
            await status_msg.edit_text(f"Failed to process /x_media: {str(e)[:200]}")

    @app.on_message(filters.private & filters.command(["redgifs_media", "redgifsmedia"]))
    async def redgifs_media_handler(client: Client, message: Message) -> None:
        """Handle /redgifs_media <username> [limit] command."""
        if len(message.command) < 2:
            await message.reply_text(
                "Example:\n"
                "/redgifs_media mae_triana\n"
                "/redgifs_media mae_triana 10\n\n"
                "Tip: No limit downloads ALL media starting from the very first video!"
            )
            return

        username = message.command[1].strip().replace("@", "")
        limit = None
        order = "oldest" # Default to oldest first as requested ("from the first begin")
        
        # Parse arguments
        for arg in message.command[2:]:
            try:
                limit = int(arg)
            except ValueError:
                if arg.lower() in ["recent", "newest"]:
                    order = "recent"
                elif arg.lower() in ["oldest", "first"]:
                    order = "oldest"

        status_msg = await message.reply_text(
            f"Scanning RedGifs profile...\n\n"
            f"User: {username}\n"
            f"Source: https://www.redgifs.com/users/{username}\n"
            f"Order: {'Chronological (Oldest First)' if order == 'oldest' else 'Recent First'}\n"
            f"Collecting account statistics..."
        )

        try:
            # 1. Fetch Stats
            stats = await RedGifsMediaService.get_user_stats(username)
            error = stats.get("error")
            
            if error or (stats.get("gifs") == 0 and stats.get("images") == 0):
                # If stats are 0, it might be a typo or private
                error_prefix = f"Failed to fetch content for {username}."
                if error == "User not found" or (not error and stats.get("gifs") == 0):
                    error_msg = f"❌ **User Not Found**: {username}\n\nPlease check the spelling. (Tip: Did you mean `remetskomna`?)"
                else:
                    error_msg = f"{error_prefix}\nReason: {error if error else 'No public media found'}"
                await status_msg.edit_text(error_msg)
                return

            gif_count = stats.get("gifs", 0)
            img_count = stats.get("images", 0)
            total_count = gif_count + img_count
            
            await status_msg.edit_text(
                f"📊 **RedGifs Account Metadata**\n\n"
                f"👤 **User:** {username}\n"
                f"📂 **Total Media:** {total_count}\n"
                f"📹 **Videos:** {gif_count}\n"
                f"🖼️ **Images:** {img_count}\n\n"
                f"**Limit:** {limit if limit else 'ALL (Oldest First)'}\n"
                f"**Order:** {order}\n\n"
                f"Collecting media links..."
            )

            # 2. Fetch Media (Currently only fetches GIFs/Videos as per current service implementation)
            media_data = await RedGifsMediaService.fetch_user_media(
                username=username,
                limit=limit,
                order=order
            )
            urls = media_data.get("post_urls", [])
            # Deduplicate
            urls = list(dict.fromkeys(urls))
            video_count = len(urls)
            
            if not urls:
                await status_msg.edit_text(
                    f"No media posts found for {username}.\n"
                    f"Account reported {gif_count} videos, but none could be retrieved. (Maybe private?)"
                )
                return

            logger.info(
                f"/redgifs_media scrape success for {username}: posts={len(urls)}, limit={limit or 'ALL'}, order={order}"
            )

            await status_msg.edit_text(
                f"✅ **RedGifs Profile Selected**\n\n"
                f"👤 **User:** {username}\n"
                f"📹 **Videos found:** {video_count}\n"
                f"📅 **Order:** {order}\n"
                f"📊 **Range:** Starting from the {'first' if order == 'oldest' else 'latest'} video\n\n"
                f"🚀 Initiating download sequence..."
            )

            max_len = 3800
            header = f"RedGifs media links for {username} ({order}):\n\n"
            chunk = header
            for idx, link in enumerate(urls, 1):
                line = f"{idx}. {link}\n"
                if len(chunk) + len(line) > max_len:
                    await message.reply_text(chunk, disable_web_page_preview=True)
                    chunk = header + line
                else:
                    chunk += line
            if chunk.strip() and chunk != header:
                await message.reply_text(chunk, disable_web_page_preview=True)

            await VideoDownloader.download_multiple(urls, message, message.from_user.id, status_msg)
        except Exception as e:
            logger.error(f"/redgifs_media failed for {username}: {e}", exc_info=True)
            await status_msg.edit_text(f"Failed to process /redgifs_media: {str(e)[:200]}")

    @app.on_message(filters.private & filters.command(["papalah_media", "papalahmedia"]))
    async def papalah_media_handler(client: Client, message: Message) -> None:
        """Handle /papalah_media <user_id> [limit] command."""
        if len(message.command) < 2:
            await message.reply_text(
                "Example:\n"
                "/papalah_media 102812\n"
                "/papalah_media 102812 10\n\n"
                "Tip: The ID is the number found in their profile URL (e.g. papalah.com/v/102812)"
            )
            return

        username = message.command[1].strip()
        limit = None
        
        # Parse limit if provided
        if len(message.command) >= 3:
            try:
                limit = int(message.command[2])
            except ValueError:
                pass

        status_msg = await message.reply_text(
            f"Scanning Papalah profile...\n\n"
            f"User ID: {username}\n"
            f"Source: https://www.papalah.com/v/{username}\n\n"
            f"Collecting media links..."
        )

        try:
            # Fetch Media via Playwright stealth scraper
            media_data = await PapalahService.scrape_user_media(
                username=username,
                limit=limit
            )
            
            err = media_data.get("error")
            if err:
                await status_msg.edit_text(f"❌ **Error:** {err}")
                return

            urls = media_data.get("post_urls", [])
            video_count = len(urls)
            
            if not urls:
                await status_msg.edit_text(
                    f"No media posts found for user {username}.\n"
                    f"Make sure the User ID is correct or that they have public uploads."
                )
                return

            logger.info(
                f"/papalah_media scrape success for {username}: posts={len(urls)}, limit={limit or 'ALL'}"
            )

            await status_msg.edit_text(
                f"✅ **Papalah Profile Selected**\n\n"
                f"👤 **User ID:** {username}\n"
                f"📹 **Videos found:** {video_count}\n"
                f"📊 **Limit:** {limit if limit else 'ALL'}\n\n"
                f"🚀 Initiating download sequence..."
            )

            max_len = 3800
            header = f"Papalah media links for {username}:\n\n"
            chunk = header
            for idx, link in enumerate(urls, 1):
                line = f"{idx}. {link}\n"
                if len(chunk) + len(line) > max_len:
                    await message.reply_text(chunk, disable_web_page_preview=True)
                    chunk = header + line
                else:
                    chunk += line
            if chunk.strip() and chunk != header:
                await message.reply_text(chunk, disable_web_page_preview=True)

            await VideoDownloader.download_multiple(urls, message, message.from_user.id, status_msg)
        except Exception as e:
            logger.error(f"/papalah_media failed for {username}: {e}", exc_info=True)
            await status_msg.edit_text(f"Failed to process /papalah_media: {str(e)[:200]}")

    @app.on_message(filters.command(["cleanup", "storage"]) & filters.private)
    async def cleanup_handler(client: Client, message: Message) -> None:
        """Show disk usage report and offer cleanup options."""
        from core.media_cleaner import get_disk_report, delete_old_files, AUTO_CLEANUP_MIN_AGE_DAYS
        from resources.keyboards import Keyboards

        user_id = message.from_user.id
        status_msg = await message.reply_text("🔍 Scanning media folders...")

        try:
            # get_disk_report does blocking I/O — run in thread
            report = await asyncio.to_thread(get_disk_report)
            await status_msg.edit_text(
                report,
                reply_markup=Keyboards.cleanup_menu(user_id, AUTO_CLEANUP_MIN_AGE_DAYS),
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.error(f"/cleanup failed: {e}")
            await status_msg.edit_text(f"❌ Could not scan storage: {e}")

    @app.on_message(filters.command(["chat", "ai", "ask"]) & filters.private)
    async def chat_handler(client: Client, message: Message) -> None:
        """Handle explicit AI chat commands"""
        # Remove the command part (e.g. "/chat ")
        text = message.text.split(" ", 1)
        if len(text) < 2 or not text[1].strip():
            await message.reply_text("Please provide a message. Example: `/chat What can you do?`")
            return
            
        user_prompt = text[1].strip()
        await AIHandler.process_chat(client, message, user_prompt)

    @app.on_message(filters.private & filters.text)
    async def text_handler(client: Client, message: Message) -> None:
        """Handle text messages (URLs) - NOW SUPPORTS MULTIPLE VIDEOS PER URL"""
        global user_downloads
        text = message.text.strip()
        username = message.from_user.username or message.from_user.first_name
        user_id = message.from_user.id
        
        # Track user
        metrics.add_user(user_id)
        metrics.increment_commands("download_request")
        
        # Track bot action
        await track_bot_action("download", user_id, message.from_user.username)

        urls = URLExtractor.extract(text)

        # Never treat our own AfterDark website/tunnel links as downloadable video URLs
        own_twa_url = (_read_cached_twa_public_url() or "").rstrip("/").lower()
        filtered_urls = []
        skipped_own_twa = False
        for u in urls:
            low = u.lower()
            if (
                ".trycloudflare.com" in low
                or ".lhr.life" in low
                or (own_twa_url and low.startswith(own_twa_url))
            ):
                skipped_own_twa = True
                continue
            filtered_urls.append(u)
        urls = filtered_urls

        if skipped_own_twa and not urls:
            web_app_url = await asyncio.to_thread(_discover_twa_public_url)
            if web_app_url:
                await message.reply_text(
                    "🚀 **AfterDark Website**\n\nTap below to open the Mini App.",
                    reply_markup=_mini_app_inline_keyboard(web_app_url),
                )
            else:
                await message.reply_text("⚠️ This is an AfterDark tunnel link and is not a downloadable video.")
            return

        if not urls:
            # If there are no URLs, assume the user is trying to chat with the AI natively
            await AIHandler.process_chat(client, message, text)
            return
            
        # Check for Bulk Mode (Global Setting)
        from core.database import history_db
        is_bulk_mode = history_db.get_setting(user_id, "bulk_mode", "0") == "1"
        
        if is_bulk_mode:
            # Add all extracted URLs to queue
            for url in urls:
                history_db.add_to_queue(user_id, url)
                
            queue_count = history_db.get_queue_count(user_id)
            
            await message.reply_text(
                f"📦 **Added to Bulk Queue**\n\n"
                f"📊 **Added:** {len(urls)} links\n"
                f"🔢 **Total in Queue:** {queue_count}\n\n"
                f"__Links saved. Use /bulk_queue or menu to process.__",
                reply_markup=Keyboards.bulk_queue_menu(queue_count, True, user_id=user_id)
            )
            return
        
        # Bulk download (multiple URLs in one message)
        if len(urls) > 1:
            # Track download attempt
            metrics.increment_downloads()
            
            detection_msg = await message.reply_text(
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"🔗 **Bulk Download Detected**\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"🔢 **Links:** `{len(urls)}`\n"
                f"👤 **From:** {username}\n"
                f"🕒 **Time:** `{datetime.now().strftime('%H:%M:%S')}`\n\n"
                f"⚙️ **Status:** `Initializing…`",
                disable_web_page_preview=True
            )
            
            await VideoDownloader.download_multiple(urls, message, user_id, detection_msg)
            return
        
        # Single URL download - NOW HANDLES REDDIT
        url = urls[0]

        # ── Deduplication guard ───────────────────────────────────────────────
        # If this exact URL was already downloaded successfully by this user
        # in the last 5 minutes, skip re-downloading and show a quick notice.
        from core.database import history_db as _hdb
        if _hdb.is_recent_duplicate(user_id, url, within_seconds=300):
            await message.reply_text(
                f"⚡ **Already Downloaded Recently**\n\n"
                f"🔗 `{url[:60]}{'...' if len(url) > 60 else ''}`\n\n"
                f"This URL was downloaded successfully in the last 5 minutes.\n"
                f"Check your recent messages above, or send again to force re-download.",
                disable_web_page_preview=True,
                reply_markup=Keyboards.back_to_main(user_id=user_id)
            )
            return
        # ─────────────────────────────────────────────────────────────────────

        # Reddit Handler
        # Reddit Handler - PARITY UPGRADE
        if RedditService.is_reddit_url(url):
            status_msg = await message.reply_text(
                f"🔍 **Reddit URL Detected**\n\n"
                f"🔗 **URL:** `{url[:50]}...`\n"
                f"👤 **Requested by:** {username}\n"
                f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"⏳ Analyzing Reddit media content...",
                disable_web_page_preview=True
            )
            
            paths, content_type, info = await RedditService.download_reddit_media(url, user_id)
            
            if paths:
                total_items = len(paths)
                total_size = sum(os.path.getsize(p) for p in paths if os.path.exists(p)) / (1024 * 1024)
                
                author = info.get("author", "Unknown")
                subreddit = info.get("subreddit", "Unknown")
                title = info.get("title", "")
                reddit_display = f"r/{subreddit}" if subreddit != "Unknown" else "Reddit"
                
                await status_msg.edit_text(
                    f"✅ **Reddit Download Complete**\n\n"
                    f"👤 **Author:** u/{author}\n"
                    f"📍 **Subreddit:** {reddit_display}\n"
                    f"📊 **Items Found:** {total_items}\n"
                    f"💾 **Total Size:** {total_size:.2f} MB\n"
                    f"🕒 **Completed:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                    f"📤 Sending {total_items} item(s) to you individually...",
                    disable_web_page_preview=True
                )
                
                # State for callbacks
                if content_type == "video":
                    user_downloads[f"{user_id}_bulk_videos"] = paths
                else:
                    user_downloads[user_id] = paths
                
                # Send items INDIVIDUALLY per user request
                if content_type == "video":
                    # send_videos_to_user already sends individually with live upload progress
                    reddit_label = f"u/{author}"
                    if subreddit != "Unknown":
                        reddit_label += f" in r/{subreddit}"
                    await send_videos_to_user(paths, message, user_id, reddit_label, url, username, client, status_msg=status_msg)
                else:
                    await status_msg.delete()
                    # Send images individually (avoiding ImageDownloader.send_images_to_user which groups them)
                    for i, img_path in enumerate(paths, 1):
                        try:
                            if os.path.exists(img_path):
                                # Add simple caption to each image for premium feel
                                caption = (
                                    f"🖼️ **Reddit Image {i}/{len(paths)}**\n"
                                    f"👤 **Author:** u/{author}\n"
                                    f"📍 **Source:** {reddit_display}\n"
                                    f"🔗 [Post Link]({url})"
                                )
                                await client.send_photo(
                                    chat_id=message.chat.id, 
                                    photo=img_path,
                                    caption=caption
                                )
                                await asyncio.sleep(0.5)
                        except Exception as e:
                            logger.error(f"Error sending Reddit image: {e}")

                # Send summary with "Upload to Group" button (Parity with X)
                kb = Keyboards.bulk_download_complete_mixed(user_id, paths if content_type=="video" else [], paths if content_type=="image" else [])
                if content_type == "image" and len(paths) == 1:
                    kb = Keyboards.image_actions_with_upload(user_id)
                elif content_type == "video" and len(paths) == 1:
                    # For single video, we usually use video_actions_with_upload but bulk_download_complete_mixed works too
                    pass

                summary_msg = await message.reply_text(
                    f"✅ **Reddit Media Sent Successfully**\n\n"
                    f"👤 **Author:** u/{author}\n"
                    f"📍 **From:** {reddit_display}\n"
                    f"📝 **Title:** {title[:100]}{'...' if len(title) > 100 else ''}\n"
                    f"📊 **Total Items:** {total_items}\n"
                    f"💾 **Total Size:** {total_size:.2f} MB\n\n"
                    f"What would you like to do next?",
                    reply_markup=kb,
                    disable_web_page_preview=True
                )
                
                # Start Auto-Upload Timer (Parity with X)
                from core.auto_scheduler import AutoScheduler
                await AutoScheduler.start_timer(
                    client=client,
                    message=summary_msg,
                    user_id=user_id,
                    content_type="video_bulk" if content_type == "video" else "image_bulk",
                    content_path=paths,
                    duration=120
                )

                await log_user_action(user_id, username, url, "success", f"reddit({content_type})")
                return
            else:
                await log_user_action(user_id, username, url, "failed", "reddit_no_media")
                return

        # bad.news Handler
        if "bad.news/t/" in url.lower():
            status_msg = await message.reply_text(
                f"🔍 **BadNews URL Detected**\n\n"
                f"🔗 **URL:** `{url[:50]}...`\n"
                f"👤 **Requested by:** {username}\n"
                f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"⏳ Initializing mirror download...",
                disable_web_page_preview=True
            )
            
            paths, info = await VideoDownloader.download_with_progress(
                url=url,
                status_msg=status_msg,
                user_id=user_id
            )
            
            if paths:
                total_size = sum(os.path.getsize(p) for p in paths if os.path.exists(p)) / (1024 * 1024)
                title = info.get("title", "Video")
                
                await send_videos_to_user(paths, message, user_id, "BadNews Mirror", url, username, client, status_msg=status_msg)
                await log_user_action(user_id, username, url, "success", "bad_news")
                return
            else:
                await safe_edit_text(status_msg, "❌ **BadNews Download Failed**\n\nCould not extract video from this link.")
                await log_user_action(user_id, username, url, "failed", "bad_news_no_media")
                return

        # Papalah Handler
        if "papalah.com/v/" in url.lower():
            status_msg = await message.reply_text(
                f"🔍 **Papalah URL Detected**\n\n"
                f"🔗 **URL:** `{url[:50]}...`\n"
                f"👤 **Requested by:** {username}\n"
                f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"⏳ Initializing direct download...",
                disable_web_page_preview=True
            )
            
            paths, info = await VideoDownloader.download_with_progress(
                url=url,
                status_msg=status_msg,
                user_id=user_id
            )
            
            if paths:
                total_size = sum(os.path.getsize(p) for p in paths if os.path.exists(p)) / (1024 * 1024)
                title = info.get("title", "Video")
                
                await send_videos_to_user(paths, message, user_id, "Papalah User", url, username, client, status_msg=status_msg)
                await log_user_action(user_id, username, url, "success", "papalah")
                return
            else:
                await safe_edit_text(status_msg, "❌ **Papalah Download Failed**\n\nCould not extract video. Link may be dead or restricted.")
                await log_user_action(user_id, username, url, "failed", "papalah_no_media")
                return

        # RedGifs Handler
        if "redgifs.com/watch/" in url.lower():
            status_msg = await message.reply_text(
                f"🔍 **RedGifs Link Detected**\n\n"
                f"🔗 **URL:** `{url[:50]}...`\n"
                f"👤 **Requested by:** {username}\n"
                f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"⏳ Initializing RedGifs extraction...",
                disable_web_page_preview=True
            )
            
            paths, info = await VideoDownloader.download_with_progress(
                url=url,
                status_msg=status_msg,
                user_id=user_id
            )
            
            if paths:
                total_size = sum(os.path.getsize(p) for p in paths if os.path.exists(p)) / (1024 * 1024)
                # RedGifs usually provides username/title in info
                author = info.get("userName") if info else "RedGifs User"
                if not author: author = "RedGifs User"
                
                await send_videos_to_user(paths, message, user_id, author, url, username, client, status_msg=status_msg)
                await log_user_action(user_id, username, url, "success", "redgifs")
                return
            else:
                await safe_edit_text(status_msg, "❌ **RedGifs Download Failed**\n\nCould not extract video content.")
                await log_user_action(user_id, username, url, "failed", "redgifs_no_media")
                return

        x_username, profile_url = extract_x_username_and_url(url)
        formatted_url = format_url_for_display(url)
        
        # Create clickable username link
        if x_username != "Unknown User":
            clickable_username = f"[{x_username}]({profile_url})"
        else:
            clickable_username = "Unknown User"
        
        # Initial analysis message
        status_msg = await message.reply_text(
            f"⚡ **AFTERDARK DOWNLOAD ENGINE**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 **Creator:** {clickable_username}\n"
            f"🔗 **Target:** {formatted_url}\n"
            f"🔄 **Status:** `⠋` Initializing stream extraction...\n\n"
            f"`▰▱▱▱▱▱▱▱▱▱▱▱` **10%**\n\n"
            f"⏳ *Preparing real-time media stream pipeline...*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            disable_web_page_preview=True
        )
        
        # Check user intent
        user_intent = "auto"
        if hasattr(message, 'reply_to_message') and message.reply_to_message:
            reply_text = message.reply_to_message.text or ""
            if "Download Video" in reply_text:
                user_intent = "video"
            elif "Download Images" in reply_text:
                user_intent = "images"
        
        if "x.com" in url or "twitter.com" in url:
            if user_intent == "video" or user_intent == "auto":
                # Check for cdn.videy.co links in tweet text first
                videy_url = URLExtractor.get_videy_link_from_x_tweet(url)
                
                download_url = url
                video_source = "X"
                source_check_msg = ""
                
                if videy_url:
                    download_url = videy_url
                    video_source = "Videy (cDNA)"
                    source_check_msg = f"\n🔗 **Videy Link:** Found in tweet caption"
                    logger.info(f"Found videy link in tweet: {videy_url}")
                
                # Use the existing status_msg for progress
                
                # FIXED: download() now returns a LIST of video paths
                video_paths, video_info = await VideoDownloader.download_with_progress(
                    url=download_url,
                    status_msg=status_msg,
                    index=1,
                    total=1,
                    user_id=user_id
                )
                
                # FIXED: Check if video_paths is a list and has items
                if video_paths and isinstance(video_paths, list) and len(video_paths) > 0:
                    # Video download successful - HANDLE MULTIPLE VIDEOS
                    total_videos = len(video_paths)
                    total_size = sum(os.path.getsize(vp) for vp in video_paths if os.path.exists(vp)) / (1024 * 1024)
                    
                    source_note = f"\n📍 **Source:** {video_source}" if video_source != "X" else ""
                    
                    # Send all videos with dynamic live upload progress on status_msg
                    await send_videos_to_user(video_paths, message, user_id, x_username, url, username, app, status_msg=status_msg)
                    
                    # Send summary message after all videos (if multiple)
                    if total_videos > 1:
                        user_downloads[f"{user_id}_bulk_videos"] = video_paths
                        
                        summary_msg = await message.reply_text(
                            f"✅ **All Videos Sent Successfully**\n\n"
                            f"👤 **X User:** {clickable_username}\n"
                            f"🔗 **Source:** {formatted_url}\n"
                            f"🎬 **Total Videos:** {total_videos}\n"
                            f"💾 **Total Size:** {total_size:.2f} MB\n"
                            f"📥 **Downloaded by:** {username}\n\n"
                            f"What would you like to do next?",
                            reply_markup=Keyboards.bulk_download_complete_mixed(user_id, video_paths, []),
                            disable_web_page_preview=False
                        )
                        
                        from core.auto_scheduler import AutoScheduler
                        await AutoScheduler.start_timer(
                            client=app,
                            message=summary_msg,
                            user_id=user_id,
                            content_type="video_bulk",
                            content_path=video_paths,
                            duration=120
                        )
                    
                    source_info = f" (via {video_source})" if video_source != "X" else ""
                    await log_user_action(user_id, username, url, "success", f"video({total_videos}){source_info}")
                    logger.info(f"Successfully sent {total_videos} video(s) from: {url}{source_info}")
                    
                elif user_intent == "auto":
                    # Video not found, try images (only in auto mode)
                    await safe_edit_text(
                        status_msg,
                        f"🖼️ **No Video Found - Checking Images**\n\n"
                        f"👤 **X User:** {clickable_username}\n"
                        f"🔗 **URL:** {formatted_url}\n"
                        f"📥 **Requested by:** {username}\n"
                        f"⚠️ **Status:** No video content found\n"
                        f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                        f"⏳ Searching for images...",
                        disable_web_page_preview=False
                    )
                    image_cb = build_status_callback(status_msg, "🖼️ Downloading Images")
                    image_paths, image_info = await ImageDownloader.download(
                        url,
                        message,
                        status_callback=image_cb,
                        index=1,
                        total=1,
                    )
                    
                    if image_paths and len(image_paths) > 0:
                        # Image download successful
                        try:
                            user_downloads[user_id] = image_paths
                            
                            total_size = sum(os.path.getsize(img) for img in image_paths) / (1024 * 1024)
                            
                            await safe_edit_text(
                                status_msg,
                                f"✅ **Images Download Complete**\n\n"
                                f"👤 **X User:** {clickable_username}\n"
                                f"🔗 **URL:** {formatted_url}\n"
                                f"🖼️ **Total Images:** {len(image_paths)}\n"
                                f"💾 **Total Size:** {total_size:.2f} MB\n"
                                f"📥 **Downloaded by:** {username}\n"
                                f"🕒 **Completed:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                                f"📤 Sending images to you...",
                                disable_web_page_preview=False
                            )
                            
                            await status_msg.delete()
                            
                            # Send images in groups of 10
                            await ImageDownloader.send_images_to_user(image_paths, message, user_id)
                            
                            try:
                                sent_msg = await message.reply_text(
                                    f"✅ **Images Download Successful**\n\n"
                                    f"👤 **X User:** {clickable_username}\n"
                                    f"🔗 **Source:** {formatted_url}\n"
                                    f"🖼️ **Images Found:** {len(image_paths)}\n"
                                    f"💾 **Total Size:** {total_size:.2f} MB\n"
                                    f"📥 **Downloaded by:** {username}\n\n"
                                    f"What would you like to do next?",
                                    reply_markup=Keyboards.image_actions_with_upload(user_id),
                                    disable_web_page_preview=False
                                )
                                from core.auto_scheduler import AutoScheduler
                                await AutoScheduler.start_timer(
                                    client=app,
                                    message=sent_msg,
                                    user_id=user_id,
                                    content_type="image_bulk",
                                    content_path=image_paths,
                                    duration=120
                                )
                                await log_user_action(user_id, username, url, "success", "image")
                                logger.info(f"Image download successful for {url} - Sent {len(image_paths)} images")
                            except Exception as e:
                                logger.error(f"Error post-image download menu: {e}")
                                
                        except Exception as e:
                            logger.error(f"Error handling images: {e}")
                            await message.reply_text("❌ An error occurred while processing the images.")
                    else:
                        # Nothing found
                        await safe_edit_text(
                            status_msg,
                            f"❌ **No Media Found**\n\n"
                            f"👤 **X User:** {clickable_username}\n"
                            f"🔗 **URL:** {formatted_url}\n"
                            f"📥 **Requested by:** {username}\n\n"
                            f"The URL doesn't contain any downloadable videos or images.\n\n"
                            f"Please make sure the content is not private restricted or a text-only post.",
                            disable_web_page_preview=False
                        )
                        await log_user_action(user_id, username, url, "failed", "no_media")
            elif user_intent == "images":
                # User explicitly requested images only
                await safe_edit_text(
                    status_msg,
                    f"🖼️ **Image Download Started**\n\n"
                    f"👤 **X User:** {clickable_username}\n"
                    f"🔗 **URL:** {formatted_url}\n"
                    f"📥 **Requested by:** {username}\n"
                    f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                    f"⏳ Searching for images...",
                    disable_web_page_preview=False
                )
                image_cb = build_status_callback(status_msg, "🖼️ Downloading Images")
                image_paths, image_info = await ImageDownloader.download(
                    url,
                    message,
                    status_callback=image_cb,
                    index=1,
                    total=1,
                )
                
                if image_paths and len(image_paths) > 0:
                    try:
                        user_downloads[user_id] = image_paths
                        
                        total_size = sum(os.path.getsize(img) for img in image_paths) / (1024 * 1024)
                        
                        await safe_edit_text(
                            status_msg,
                            f"✅ **Images Download Complete**\n\n"
                            f"👤 **X User:** {clickable_username}\n"
                            f"🔗 **URL:** {formatted_url}\n"
                            f"🖼️ **Total Images:** {len(image_paths)}\n"
                            f"💾 **Total Size:** {total_size:.2f} MB\n"
                            f"📥 **Downloaded by:** {username}\n"
                            f"🕒 **Completed:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                            f"📤 Sending images to you...",
                            disable_web_page_preview=False
                        )
                        
                        await status_msg.delete()
                        
                        # Send images in groups of 10
                        await ImageDownloader.send_images_to_user(image_paths, message, user_id)
                        
                        try:
                            sent_msg = await message.reply_text(
                                f"✅ **Images Download Successful**\n\n"
                                f"👤 **X User:** {clickable_username}\n"
                                f"🔗 **Source:** {formatted_url}\n"
                                f"🖼️ **Images Found:** {len(image_paths)}\n"
                                f"💾 **Total Size:** {total_size:.2f} MB\n"
                                f"📥 **Downloaded by:** {username}\n\n"
                                f"What would you like to do next?",
                                reply_markup=Keyboards.image_actions_with_upload(user_id),
                                disable_web_page_preview=False
                            )
                            from core.auto_scheduler import AutoScheduler
                            await AutoScheduler.start_timer(
                                client=app,
                                message=sent_msg,
                                user_id=user_id,
                                content_type="image_bulk",
                                content_path=image_paths,
                                duration=120
                            )
                            await log_user_action(user_id, username, url, "success", "image")
                        except Exception as e:
                            logger.error(f"Error post-image download menu: {e}")
                    except Exception as e:
                        logger.error(f"Error handling images: {e}")
                        await message.reply_text("❌ An error occurred while processing the images.")
                else:
                    await safe_edit_text(
                        status_msg,
                        f"❌ **No Images Found**\n\n"
                        f"👤 **X User:** {clickable_username}\n"
                        f"🔗 **URL:** {formatted_url}\n"
                        f"📥 **Requested by:** {username}\n\n"
                        f"Could not find any downloadable images in this post.",
                        disable_web_page_preview=False
                    )
                    await log_user_action(user_id, username, url, "failed", "no_images")
        elif "videy.co" in url:
            # Direct video download bypass
            await status_msg.delete()
            await send_direct_video_to_user(url, message, user_id, username, app)
            await log_user_action(user_id, username, url, "success", "direct_video")
        
        elif user_intent == "images":
            # User explicitly wants images
            await safe_edit_text(
                status_msg,
                f"🖼️ **Image Download Requested**\n\n"
                f"👤 **X User:** {clickable_username}\n"
                f"🔗 **URL:** {formatted_url}\n"
                f"📥 **Requested by:** {username}\n"
                f"🕒 **Time:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"⏳ Checking for image content...",
                disable_web_page_preview=False
            )
            image_cb = build_status_callback(status_msg, "🖼️ Downloading Images")
            image_paths, image_info = await ImageDownloader.download(
                url,
                message,
                status_callback=image_cb,
                index=1,
                total=1,
            )
            
            if image_paths and len(image_paths) > 0:
                try:
                    user_downloads[user_id] = image_paths
                    
                    total_size = sum(os.path.getsize(img) for img in image_paths) / (1024 * 1024)
                    
                    await safe_edit_text(
                        status_msg,
                        f"✅ **Images Download Complete**\n\n"
                        f"👤 **X User:** {clickable_username}\n"
                        f"🔗 **URL:** {formatted_url}\n"
                        f"🖼️ **Total Images:** {len(image_paths)}\n"
                        f"💾 **Total Size:** {total_size:.2f} MB\n"
                        f"📥 **Downloaded by:** {username}\n"
                        f"🕒 **Completed:** {datetime.now().strftime('%H:%M:%S')}\n\n"
                        f"📤 Sending images to you...",
                        disable_web_page_preview=False
                    )
                    
                    await status_msg.delete()
                    
                    # Send images individually to avoid Pyrogram media group bug
                    for img_path in image_paths:
                        try:
                            if os.path.exists(img_path):
                                await app.send_photo(chat_id=message.chat.id, photo=img_path)
                                await asyncio.sleep(0.5)
                        except Exception as e:
                            logger.error(f"Error sending image: {e}")
                    
                    try:
                        sent_msg = await message.reply_text(
                            f"✅ **Images Download Successful**\n\n"
                            f"👤 **X User:** {clickable_username}\n"
                            f"🔗 **Source:** {formatted_url}\n"
                            f"🖼️ **Images Found:** {len(image_paths)}\n"
                            f"💾 **Total Size:** {total_size:.2f} MB\n"
                            f"📥 **Downloaded by:** {username}\n\n"
                            f"What would you like to do next?",
                            reply_markup=Keyboards.image_actions_with_upload(user_id),
                            disable_web_page_preview=False
                        )
                        from core.auto_scheduler import AutoScheduler
                        await AutoScheduler.start_timer(
                            client=app,
                            message=sent_msg,
                            user_id=user_id,
                            content_type="image_bulk",
                            content_path=image_paths,
                            duration=120
                        )
                        await log_user_action(user_id, username, url, "success", "image")
                    except Exception as e:
                        logger.error(f"Error sending confirmation message: {e}")
                    
                except Exception as e:
                    try:
                        await safe_edit_text(
                            status_msg,
                            f"❌ **Image Send Failed**\n\n"
                            f"⚠️ **Error:** {str(e)[:100]}",
                            disable_web_page_preview=False
                        )
                    except:
                        pass
                    await log_user_action(user_id, username, url, "failed", "image")
            else:
                # Try video as fallback
                await safe_edit_text(
                    status_msg,
                    f"🎬 **No Images Found - Checking Video**\n\n"
                    f"👤 **X User:** {clickable_username}\n"
                    f"🔗 **URL:** {formatted_url}\n\n"
                    f"⏳ Searching for video...",
                    disable_web_page_preview=False
                )
                video_paths, video_info = await VideoDownloader.download_with_progress(
                    url=url,
                    status_msg=status_msg,
                    index=1,
                    total=1,
                    user_id=user_id
                )
                
                if video_paths and isinstance(video_paths, list) and len(video_paths) > 0:
                    total_videos = len(video_paths)
                    total_size = sum(os.path.getsize(vp) for vp in video_paths if os.path.exists(vp)) / (1024 * 1024)
                    
                    await safe_edit_text(
                        status_msg,
                        f"✅ **Video Found Instead**\n\n"
                        f"🎬 **Videos:** {total_videos}\n"
                        f"💾 **Size:** {total_size:.2f} MB\n\n"
                        f"📤 Sending video(s)...",
                        disable_web_page_preview=False
                    )
                    
                    await status_msg.delete()
                    await send_videos_to_user(video_paths, message, user_id, x_username, url, username, app)
                    await log_user_action(user_id, username, url, "success", "video")
                else:
                    await safe_edit_text(
                        status_msg,
                        f"❌ **No Media Found**\n\n"
                        f"⚠️ No images or videos found at this URL.",
                        disable_web_page_preview=False
                    )
                    await log_user_action(user_id, username, url, "failed", "unknown")
        else:
            # Non-X/Twitter URL
            await safe_edit_text(
                status_msg,
                f"🎬 **Video Download Started**\n\n"
                f"🔗 **URL:** {formatted_url}\n"
                f"📥 **Requested by:** {username}\n"
                f"⏳ Processing...",
                disable_web_page_preview=False
            )
            
            video_paths, video_info = await VideoDownloader.download_with_progress(
                url=url,
                status_msg=status_msg,
                index=1,
                total=1,
                user_id=user_id
            )
            
            if video_paths and isinstance(video_paths, list) and len(video_paths) > 0:
                await status_msg.delete()
                await send_videos_to_user(video_paths, message, user_id, x_username, url, username, app)
                await log_user_action(user_id, username, url, "success", "video")
            else:
                await safe_edit_text(
                    status_msg,
                    f"❌ **Download Failed**\n\n"
                    f"🔗 **URL:** {formatted_url}\n"
                    f"⚠️ Could not download video from this URL.",
                    disable_web_page_preview=False
                )
                await log_user_action(user_id, username, url, "failed", "unknown")







