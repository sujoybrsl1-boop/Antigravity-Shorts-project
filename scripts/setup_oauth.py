#!/usr/bin/env python3
"""Interactive YouTube Data API v3 OAuth 2.0 setup helper (Android/Termux friendly)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from config.settings import load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.youtube_uploader import YouTubeUploader


def _sync_secrets_to_github(token_path: Path, repo: str | None = None) -> None:
    data = json.loads(token_path.read_text(encoding="utf-8"))
    mapping = {
        "YOUTUBE_CLIENT_ID": data.get("client_id", ""),
        "YOUTUBE_CLIENT_SECRET": data.get("client_secret", ""),
        "YOUTUBE_REFRESH_TOKEN": data.get("refresh_token", ""),
    }
    for name, value in mapping.items():
        if not value:
            raise RuntimeError(f"Cannot sync {name}: missing in {token_path}")
        cmd = ["gh", "secret", "set", name]
        if repo:
            cmd.extend(["--repo", repo])
        subprocess.run(cmd, input=value, text=True, check=True)
        print(f"Synced GitHub Actions secret: {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Authorize YouTube Data API v3 OAuth 2.0")
    parser.add_argument("--browser", action="store_true", help="Open consent URL in default browser")
    parser.add_argument(
        "--manual",
        action="store_true",
        help="Paste redirected callback URL or authorization code manually (recommended on Android)",
    )
    parser.add_argument("--port", type=int, default=8765, help="Local OAuth callback port")
    parser.add_argument(
        "--sync-github",
        action="store_true",
        help="Upload OAuth credentials securely to GitHub Actions secrets via `gh secret set` (never prints values)",
    )
    parser.add_argument("--repo", default=None, help="Optional owner/repo for --sync-github")
    args = parser.parse_args()

    settings = load_settings(root=ROOT)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)

    if args.sync_github and settings.youtube_token_file.exists():
        token_path = settings.youtube_token_file
    else:
        token_path = uploader.run_interactive_oauth(
            open_browser=args.browser, port=args.port, manual=args.manual
        )
        print(f"\nSuccess! OAuth refresh token saved securely to: {token_path}")

    if args.sync_github:
        _sync_secrets_to_github(token_path, repo=args.repo)

    print("Remember: automatic public publishing remains DISABLED until you approve your first test Short.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
