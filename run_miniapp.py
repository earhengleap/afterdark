#!/usr/bin/env python3
"""
AfterDark - Standalone Telegram Mini App (TWA + Cloudflare Tunnel)
Runs ONLY the Mini App backend on port 5001 and the Cloudflare tunnel,
completely independent from the Local Website (port 5000) and the Telegram Bot.
"""
import sys
import os
from pathlib import Path

# Add root directory to sys.path
root_dir = Path(__file__).resolve().parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from afterdark import run_miniapp_only

if __name__ == "__main__":
    port = int(os.getenv("TWA_MINIAPP_PORT", "5001") or "5001")
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    run_miniapp_only(port=port)
