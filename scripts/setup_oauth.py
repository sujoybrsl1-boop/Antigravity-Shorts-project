#!/usr/bin/env python3
"""Interactive YouTube Data API v3 OAuth 2.0 setup helper."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from config.settings import load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.youtube_uploader import YouTubeUploader


def main() -> int:
    parser = argparse.ArgumentParser(description="Authorize YouTube Data API v3 OAuth 2.0")
    parser.add_argument("--browser", action="store_true", help="Open consent URL in default browser")
    parser.add_argument("--port", type=int, default=8765, help="Local OAuth callback port")
    args = parser.parse_args()

    settings = load_settings(root=ROOT)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)
    token_path = uploader.run_interactive_oauth(open_browser=args.browser, port=args.port)
    print(f"\nSuccess! OAuth refresh token saved securely to: {token_path}")
    print("Remember: automatic public publishing remains DISABLED until you approve your first test Short.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
