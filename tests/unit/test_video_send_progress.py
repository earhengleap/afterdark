import unittest
import asyncio
from unittest.mock import AsyncMock, MagicMock
from core.formatting.formatters import Formatter
from resources.keyboards import Keyboards
from pyrogram.types import InlineKeyboardMarkup

class TestVideoSendProgress(unittest.TestCase):
    def test_formatter_size(self):
        self.assertEqual(Formatter.size(1024 * 1024), "1.00 MB")
        self.assertEqual(Formatter.size(500 * 1024), "0.49 MB")
        self.assertEqual(Formatter.size(2 * 1024 * 1024 * 1024), "2.00 GB")

    def test_single_video_upload_keyboard(self):
        kb = Keyboards.single_video_upload("12345_v_1", user_id=12345)
        self.assertIsInstance(kb, InlineKeyboardMarkup)
        self.assertEqual(len(kb.inline_keyboard), 1)
        self.assertEqual(len(kb.inline_keyboard[0]), 1)
        self.assertEqual(kb.inline_keyboard[0][0].callback_data, "upload_single_12345_v_1")

    def test_suppress_stdout_spam_handles_none(self):
        from core.logger import SuppressStdoutSpam
        suppressor = SuppressStdoutSpam(None)
        # Should not raise AttributeError when writing or flushing with None stdout
        suppressor.write("test message")
        suppressor.flush()
        # Non-existent attribute access should return a callable or None, not raise
        result = suppressor.fileno()
        self.assertIsNone(result)

if __name__ == "__main__":
    unittest.main()
