#!/usr/bin/env python3
"""
AfterDark - Standalone Local Web Gallery
Runs the local website on http://localhost:5000 and Vite dev server on http://localhost:3000.
Runs completely independently without Telegram bot, FloodWait, or tunnels.
"""
import sys
from pathlib import Path

# Add root directory to sys.path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from afterdark import run_web_only

if __name__ == "__main__":
    port = 5000
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    run_web_only(port=port)
