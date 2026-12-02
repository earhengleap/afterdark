#!/usr/bin/env python3
"""
AfterDark - Standalone Telegram Bot
Runs ONLY the Telegram Bot, completely independent from the Local Website and Mini App.
"""
import sys
import os
from pathlib import Path

# Add root directory to sys.path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

# Strictly isolate the Bot from starting the web server or tunnel
os.environ["TWA_AUTOSTART"] = "0"
os.environ["TWA_TUNNEL_AUTOSTART"] = "0"

from afterdark import main_bot_entry

if __name__ == "__main__":
    main_bot_entry(instance_name="afterdark_bot")
