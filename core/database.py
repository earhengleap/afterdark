"""
SQLite database manager for download history
"""

import sqlite3
import os
import time
from contextlib import contextmanager
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from core.logger import setup_logger

logger = setup_logger("HistoryDB")


class HistoryDB:
    """Manage download history in SQLite database"""

    def __init__(self, db_path: str = 'data/history.db'):
        self.db_path = db_path
        self._totals_cache: Optional[Tuple[float, Dict[str, int]]] = None
        self._ensure_data_directory()
        self.init_database()

    def _ensure_data_directory(self):
        """Create data directory if it doesn't exist"""
        data_dir = os.path.dirname(self.db_path)
        if data_dir and not os.path.exists(data_dir):
            os.makedirs(data_dir)
            logger.info(f"Created data directory: {data_dir}")

    @contextmanager
    def _get_conn(self):
        """
        Context-manager that yields a connection and guarantees it is
        closed (and committed on success / rolled-back on error) even if
        an exception is raised mid-operation.

        WAL mode is applied once per connection so concurrent readers
        don't block the writer on an async event-loop.
        """
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA busy_timeout=5000")  # Wait up to 5 s on lock
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_database(self):
        """Create tables and indexes if they don't exist"""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()

                # Create download_history table
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS download_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        url TEXT NOT NULL,
                        source_username TEXT,
                        filename TEXT,
                        status TEXT,
                        content_type TEXT,
                        file_size INTEGER,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                        error_message TEXT
                    )
                ''')

                # Create download_queue table
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS download_queue (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        url TEXT NOT NULL,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                ''')

                # Create user_settings table
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS user_settings (
                        user_id INTEGER NOT NULL,
                        key TEXT NOT NULL,
                        value TEXT,
                        PRIMARY KEY (user_id, key)
                    )
                ''')

                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS group_sync_state (
                        chat_id INTEGER PRIMARY KEY,
                        last_message_id INTEGER NOT NULL DEFAULT 0,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                ''')

                # Create indexes for better performance
                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_user_timestamp
                    ON download_history(user_id, timestamp DESC)
                ''')

                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_filename
                    ON download_history(filename)
                ''')

                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_user_username
                    ON download_history(user_id, source_username)
                ''')

                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_history_url
                    ON download_history(user_id, url, timestamp DESC)
                ''')

                # Real media engagement tables (views, likes, comments)
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS media_views (
                        message_id INTEGER PRIMARY KEY,
                        views INTEGER NOT NULL DEFAULT 0,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                ''')

                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS media_likes (
                        message_id INTEGER NOT NULL,
                        visitor_id TEXT NOT NULL,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (message_id, visitor_id)
                    )
                ''')

                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS media_comments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        message_id INTEGER NOT NULL,
                        visitor_id TEXT NOT NULL,
                        author_name TEXT NOT NULL,
                        content TEXT NOT NULL,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                ''')

                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_media_likes_msg
                    ON media_likes(message_id)
                ''')

                cursor.execute('''
                    CREATE INDEX IF NOT EXISTS idx_media_comments_msg
                    ON media_comments(message_id, created_at DESC)
                ''')

            logger.info("Database initialized successfully")
        except Exception as e:
            logger.error(f"Database initialization failed: {e}")

    # ==================== SYNC METHODS ====================

    def get_sync_state(self, chat_id: int) -> int:
        """Get the last processed message ID for a chat"""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT last_message_id FROM group_sync_state WHERE chat_id = ?",
                    (chat_id,)
                )
                row = cursor.fetchone()
                return row[0] if row else 0
        except Exception as e:
            logger.error(f"Error getting sync state for {chat_id}: {e}")
            return 0

    def update_sync_state(self, chat_id: int, message_id: int):
        """Update the last processed message ID for a chat"""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO group_sync_state (chat_id, last_message_id, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(chat_id) DO UPDATE SET
                        last_message_id = MAX(last_message_id, excluded.last_message_id),
                        updated_at = CURRENT_TIMESTAMP
                ''', (chat_id, message_id))
        except Exception as e:
            logger.error(f"Error updating sync state for {chat_id}: {e}")

    # ==================== SETTINGS METHODS ====================

    def set_setting(self, user_id: int, key: str, value: str) -> bool:
        """Set a user setting"""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    'INSERT OR REPLACE INTO user_settings (user_id, key, value) VALUES (?, ?, ?)',
                    (user_id, key, str(value))
                )
            return True
        except Exception as e:
            logger.error(f"Failed to set setting: {e}")
            return False

    def get_setting(self, user_id: int, key: str, default: str = None) -> str:
        """Get a user setting"""
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    'SELECT value FROM user_settings WHERE user_id = ? AND key = ?',
                    (user_id, key)
                )
                result = cursor.fetchone()
            return result[0] if result else default
        except Exception as e:
            logger.error(f"Failed to get setting: {e}")
            return default

    # ==================== QUEUE METHODS ====================

    def add_to_queue(self, user_id: int, url: str) -> bool:
        """Add URL to user's download queue"""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    'INSERT INTO download_queue (user_id, url) VALUES (?, ?)',
                    (user_id, url)
                )
            return True
        except Exception as e:
            logger.error(f"Failed to add to queue: {e}")
            return False

    def get_queue(self, user_id: int) -> List[str]:
        """Get all URLs in user's queue"""
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    'SELECT url FROM download_queue WHERE user_id = ? ORDER BY timestamp ASC',
                    (user_id,)
                )
                rows = cursor.fetchall()
            return [row[0] for row in rows]
        except Exception as e:
            logger.error(f"Failed to get queue: {e}")
            return []

    def clear_queue(self, user_id: int) -> bool:
        """Clear user's queue"""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    'DELETE FROM download_queue WHERE user_id = ?',
                    (user_id,)
                )
            return True
        except Exception as e:
            logger.error(f"Failed to clear queue: {e}")
            return False

    def get_queue_count(self, user_id: int) -> int:
        """Get count of items in queue"""
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    'SELECT COUNT(*) FROM download_queue WHERE user_id = ?',
                    (user_id,)
                )
                count = cursor.fetchone()[0]
            return count
        except Exception as e:
            logger.error(f"Failed to get queue count: {e}")
            return 0

    # ==================== HISTORY METHODS ====================

    def add_entry(self, user_id: int, url: str, source_username: Optional[str],
                  filename: Optional[str], status: str, content_type: str,
                  file_size: int = 0, error_message: Optional[str] = None) -> bool:
        """
        Add a download history entry

        Args:
            user_id: Telegram user ID
            url: Download URL
            source_username: Source username (e.g., @elonmusk)
            filename: Downloaded filename
            status: 'success' or 'failed'
            content_type: 'video', 'image', or 'unknown'
            file_size: File size in bytes
            error_message: Error message if failed

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_conn() as conn:
                conn.execute(
                    '''INSERT INTO download_history
                       (user_id, url, source_username, filename, status, content_type, file_size, error_message)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                    (user_id, url, source_username, filename, status, content_type, file_size, error_message)
                )
            logger.debug(f"Added history entry: user={user_id}, url={url[:50]}..., status={status}")
            return True
        except Exception as e:
            logger.error(f"Failed to add history entry: {e}")
            return False

    def is_recent_duplicate(self, user_id: int, url: str, within_seconds: int = 300) -> bool:
        """
        Check if the same URL was already downloaded successfully by this user
        within the given time window.  Use this to avoid redundant re-downloads.

        Args:
            user_id: Telegram user ID
            url: Download URL to check
            within_seconds: Look-back window in seconds (default 5 minutes)

        Returns:
            True if a successful download exists in the window, False otherwise
        """
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    '''SELECT COUNT(*) FROM download_history
                       WHERE user_id = ?
                         AND url = ?
                         AND status = 'success'
                         AND timestamp >= datetime('now', ? || ' seconds')''',
                    (user_id, url, f"-{within_seconds}")
                )
                count = cursor.fetchone()[0]
            return count > 0
        except Exception as e:
            logger.error(f"Failed to check duplicate: {e}")
            return False

    def get_user_history(self, user_id: int, limit: int = 10, offset: int = 0) -> List[Dict]:
        """
        Get paginated history for a user

        Args:
            user_id: Telegram user ID
            limit: Number of entries to retrieve
            offset: Offset for pagination

        Returns:
            List of history entries as dictionaries
        """
        try:
            with self._get_conn() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.execute(
                    '''SELECT * FROM download_history
                       WHERE user_id = ?
                       ORDER BY timestamp DESC
                       LIMIT ? OFFSET ?''',
                    (user_id, limit, offset)
                )
                rows = cursor.fetchall()

            return [
                {
                    'id': row['id'],
                    'user_id': row['user_id'],
                    'url': row['url'],
                    'source_username': row['source_username'],
                    'filename': row['filename'],
                    'status': row['status'],
                    'content_type': row['content_type'],
                    'file_size': row['file_size'],
                    'timestamp': datetime.fromisoformat(row['timestamp']),
                    'error_message': row['error_message'],
                }
                for row in rows
            ]
        except Exception as e:
            logger.error(f"Failed to get history: {e}")
            return []

    def get_all_user_history(self, user_id: int) -> List[Dict]:
        """
        Get ALL history for a user (for export)

        Args:
            user_id: Telegram user ID

        Returns:
            List of all history entries
        """
        try:
            with self._get_conn() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.execute(
                    '''SELECT * FROM download_history
                       WHERE user_id = ?
                       ORDER BY timestamp DESC''',
                    (user_id,)
                )
                rows = cursor.fetchall()

            return [
                {
                    'id': row['id'],
                    'user_id': row['user_id'],
                    'url': row['url'],
                    'source_username': row['source_username'],
                    'filename': row['filename'],
                    'status': row['status'],
                    'content_type': row['content_type'],
                    'file_size': row['file_size'],
                    'timestamp': datetime.fromisoformat(row['timestamp']),
                    'error_message': row['error_message'],
                }
                for row in rows
            ]
        except Exception as e:
            logger.error(f"Failed to get all history: {e}")
            return []

    def get_total_count(self, user_id: int) -> int:
        """
        Get total number of entries for a user

        Args:
            user_id: Telegram user ID

        Returns:
            Total count of history entries
        """
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    'SELECT COUNT(*) FROM download_history WHERE user_id = ?',
                    (user_id,)
                )
                count = cursor.fetchone()[0]
            return count
        except Exception as e:
            logger.error(f"Failed to get count: {e}")
            return 0

    def clear_user_history(self, user_id: int) -> bool:
        """
        Clear all history for a user

        Args:
            user_id: Telegram user ID

        Returns:
            True if successful, False otherwise
        """
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    'DELETE FROM download_history WHERE user_id = ?',
                    (user_id,)
                )
                deleted_count = cursor.rowcount
            logger.info(f"Cleared {deleted_count} history entries for user {user_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to clear history: {e}")
            return False

    # ==================== REAL MEDIA ENGAGEMENT (VIEWS, LIKES, COMMENTS) ====================

    def increment_media_view(self, message_id: int) -> int:
        """Increment real view count for a media item and return updated views."""
        try:
            with self._get_conn() as conn:
                conn.execute(
                    '''
                    INSERT INTO media_views (message_id, views, updated_at)
                    VALUES (?, 1, CURRENT_TIMESTAMP)
                    ON CONFLICT(message_id) DO UPDATE SET
                        views = views + 1,
                        updated_at = CURRENT_TIMESTAMP
                    ''',
                    (int(message_id),),
                )
                row = conn.execute(
                    "SELECT views FROM media_views WHERE message_id = ?",
                    (int(message_id),),
                ).fetchone()
                return int(row[0]) if row else 1
        except Exception as e:
            logger.error(f"Failed to increment media view for {message_id}: {e}")
            return 0

    def toggle_media_like(self, message_id: int, visitor_id: str) -> Dict[str, object]:
        """Toggle like for a visitor on a media item and return updated count + state."""
        vid = (visitor_id or "anonymous").strip()[:128]
        mid = int(message_id)
        try:
            with self._get_conn() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM media_likes WHERE message_id = ? AND visitor_id = ?",
                    (mid, vid),
                ).fetchone()
                if existing:
                    conn.execute(
                        "DELETE FROM media_likes WHERE message_id = ? AND visitor_id = ?",
                        (mid, vid),
                    )
                    liked = False
                else:
                    conn.execute(
                        "INSERT INTO media_likes (message_id, visitor_id) VALUES (?, ?)",
                        (mid, vid),
                    )
                    liked = True
                row = conn.execute(
                    "SELECT COUNT(*) FROM media_likes WHERE message_id = ?",
                    (mid,),
                ).fetchone()
                likes = int(row[0]) if row else 0
                return {"message_id": mid, "likes": likes, "liked": liked}
        except Exception as e:
            logger.error(f"Failed to toggle like for {message_id}: {e}")
            return {"message_id": mid, "likes": 0, "liked": False}

    def get_media_comments(self, message_id: int, limit: int = 100) -> List[Dict]:
        """Fetch real persisted comments for a media item (newest first)."""
        mid = int(message_id)
        try:
            with self._get_conn() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    '''
                    SELECT id, message_id, visitor_id, author_name, content, created_at
                    FROM media_comments
                    WHERE message_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    ''',
                    (mid, limit),
                ).fetchall()
                return [dict(r) for r in rows]
        except Exception as e:
            logger.error(f"Failed to load comments for {message_id}: {e}")
            return []

    def add_media_comment(
        self,
        message_id: int,
        visitor_id: str,
        author_name: str,
        content: str,
    ) -> Optional[Dict]:
        """Insert a real comment for a media item and return the created row."""
        mid = int(message_id)
        vid = (visitor_id or "anonymous").strip()[:128]
        author = (author_name or "Anonymous").strip()[:60] or "Anonymous"
        text = (content or "").strip()[:1000]
        if not text:
            return None
        try:
            with self._get_conn() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.execute(
                    '''
                    INSERT INTO media_comments (message_id, visitor_id, author_name, content)
                    VALUES (?, ?, ?, ?)
                    ''',
                    (mid, vid, author, text),
                )
                row = conn.execute(
                    '''
                    SELECT id, message_id, visitor_id, author_name, content, created_at
                    FROM media_comments
                    WHERE id = ?
                    ''',
                    (cursor.lastrowid,),
                ).fetchone()
                return dict(row) if row else None
        except Exception as e:
            logger.error(f"Failed to add comment for {message_id}: {e}")
            return None

    def delete_media_comment(self, comment_id: int, visitor_id: str) -> bool:
        """Delete a comment if owned by the requesting visitor_id."""
        vid = (visitor_id or "").strip()[:128]
        if not vid:
            return False
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    "DELETE FROM media_comments WHERE id = ? AND visitor_id = ?",
                    (int(comment_id), vid),
                )
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Failed to delete comment {comment_id}: {e}")
            return False

    def get_media_engagement(self, message_id: int, visitor_id: Optional[str] = None) -> Dict:
        """Return real views, likes, liked status, and comments_count for a single item."""
        res = self.get_bulk_media_engagement([int(message_id)], visitor_id=visitor_id)
        return res.get(int(message_id), {"views": 0, "likes": 0, "liked": False, "comments_count": 0})

    def get_bulk_media_engagement(
        self,
        message_ids: List[int],
        visitor_id: Optional[str] = None,
    ) -> Dict[int, Dict]:
        """Batch-fetch real views, likes, liked state, and comments_count for many items."""
        if not message_ids:
            return {}
        unique_ids = list({int(mid) for mid in message_ids if mid is not None})
        if not unique_ids:
            return {}

        stats: Dict[int, Dict] = {
            mid: {"views": 0, "likes": 0, "liked": False, "comments_count": 0}
            for mid in unique_ids
        }
        placeholders = ",".join("?" for _ in unique_ids)
        try:
            with self._get_conn() as conn:
                for mid, views in conn.execute(
                    f"SELECT message_id, views FROM media_views WHERE message_id IN ({placeholders})",
                    unique_ids,
                ):
                    if mid in stats:
                        stats[mid]["views"] = int(views or 0)

                for mid, likes in conn.execute(
                    f"SELECT message_id, COUNT(*) FROM media_likes WHERE message_id IN ({placeholders}) GROUP BY message_id",
                    unique_ids,
                ):
                    if mid in stats:
                        stats[mid]["likes"] = int(likes or 0)

                for mid, cnt in conn.execute(
                    f"SELECT message_id, COUNT(*) FROM media_comments WHERE message_id IN ({placeholders}) GROUP BY message_id",
                    unique_ids,
                ):
                    if mid in stats:
                        stats[mid]["comments_count"] = int(cnt or 0)

                if visitor_id:
                    vid = visitor_id.strip()[:128]
                    for (mid,) in conn.execute(
                        f"SELECT message_id FROM media_likes WHERE visitor_id = ? AND message_id IN ({placeholders})",
                        [vid, *unique_ids],
                    ):
                        if mid in stats:
                            stats[mid]["liked"] = True
        except Exception as e:
            logger.error(f"Failed to fetch bulk media engagement: {e}")

        return stats

    def get_known_user_ids(self, limit: int = 25) -> List[int]:
        """Return distinct Telegram user IDs that have interacted with the bot."""
        seen: set[int] = set()
        result: List[int] = []
        try:
            with self._get_conn() as conn:
                for table in ("user_settings", "download_history", "download_queue"):
                    for (uid,) in conn.execute(
                        f"SELECT DISTINCT user_id FROM {table} WHERE user_id > 0 LIMIT ?",
                        (limit,),
                    ):
                        uid_int = int(uid)
                        if uid_int not in seen:
                            seen.add(uid_int)
                            result.append(uid_int)
                            if len(result) >= limit:
                                return result
        except Exception as e:
            logger.debug(f"Failed to fetch known user IDs: {e}")
        return result

    def get_all_engagement_totals(self) -> Dict[str, int]:
        """Return total views, likes, and comments across all media (with fast 3s TTL cache)."""
        now = time.monotonic()
        if self._totals_cache and (now - self._totals_cache[0]) < 3.0:
            return dict(self._totals_cache[1])
        try:
            with self._get_conn() as conn:
                views = conn.execute("SELECT COALESCE(SUM(views), 0) FROM media_views").fetchone()[0]
                likes = conn.execute("SELECT COUNT(*) FROM media_likes").fetchone()[0]
                comments = conn.execute("SELECT COUNT(*) FROM media_comments").fetchone()[0]
                res = {
                    "total_views": int(views or 0),
                    "total_likes": int(likes or 0),
                    "total_comments": int(comments or 0),
                }
                self._totals_cache = (now, res)
                return dict(res)
        except Exception as e:
            logger.error(f"Failed to fetch engagement totals: {e}")
            return {"total_views": 0, "total_likes": 0, "total_comments": 0}


# Global database instance
history_db = HistoryDB()
