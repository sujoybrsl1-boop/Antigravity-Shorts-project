"""YouTube Data API v3 OAuth 2.0 integration, duplicate checks, DST scheduling, and safety gate."""

from __future__ import annotations

import json
import logging
import os
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import requests

from config.settings import Settings
from shorts_automation.db import AutomationDB
from shorts_automation.scheduler import ScheduleSlot, next_publish_slot

logger = logging.getLogger("shorts_automation.youtube")

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_READONLY_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
OAUTH_SCOPES = [YOUTUBE_UPLOAD_SCOPE, YOUTUBE_READONLY_SCOPE]
GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
YOUTUBE_RESUMABLE_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
)
YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"


class SafetyGateError(RuntimeError):
    """Raised when an upload violates the first-video approval or auto-publish lock."""


class DuplicateUploadError(RuntimeError):
    """Raised when a video or topic has already been uploaded."""


class OAuthConfigError(RuntimeError):
    """Raised when YouTube OAuth client secrets or tokens are missing."""


class YouTubeUploader:
    """Secure OAuth 2.0 YouTube Data API v3 uploader with strict safety gates."""

    def __init__(self, settings: Settings, db: AutomationDB) -> None:
        self.settings = settings
        self.db = db

    def has_oauth_client_config(self) -> bool:
        if self.settings.youtube_client_id and self.settings.youtube_client_secret:
            return True
        return self.settings.youtube_client_secrets_file.exists()

    def has_refresh_token(self) -> bool:
        if (
            self.settings.youtube_client_id
            and self.settings.youtube_client_secret
            and self.settings.youtube_refresh_token
        ):
            return True
        if self.settings.youtube_token_file.exists():
            try:
                data = json.loads(self.settings.youtube_token_file.read_text(encoding="utf-8"))
                return bool(data.get("refresh_token") or data.get("token"))
            except Exception:
                return False
        return False

    def _load_client_credentials(self) -> tuple[str, str, str, str]:
        if self.settings.youtube_client_id and self.settings.youtube_client_secret:
            return (
                self.settings.youtube_client_id,
                self.settings.youtube_client_secret,
                GOOGLE_AUTH_URI,
                GOOGLE_TOKEN_URI,
            )
        secrets_file = self.settings.youtube_client_secrets_file
        if not secrets_file.exists():
            raise OAuthConfigError(
                f"Missing Google OAuth client secrets file at {secrets_file}. "
                "Copy config/client_secrets.example.json or set YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET."
            )
        raw = json.loads(secrets_file.read_text(encoding="utf-8"))
        section = raw.get("installed") or raw.get("web") or raw
        client_id = section.get("client_id", "").strip()
        client_secret = section.get("client_secret", "").strip()
        if not client_id or not client_secret or "YOUR_GOOGLE_OAUTH" in client_id:
            raise OAuthConfigError(f"OAuth client_secrets file {secrets_file} contains placeholder values.")
        return (
            client_id,
            client_secret,
            section.get("auth_uri", GOOGLE_AUTH_URI),
            section.get("token_uri", GOOGLE_TOKEN_URI),
        )

    def run_interactive_oauth(self, open_browser: bool = False, port: int = 8765) -> Path:
        """Run OAuth 2.0 Installed App flow and persist token JSON securely outside git."""
        client_id, client_secret, auth_uri, token_uri = self._load_client_credentials()
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        state = secrets.token_urlsafe(24)

        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        consent_url = f"{auth_uri}?{urllib.parse.urlencode(params)}"

        received: dict[str, str] = {}

        class _CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if "code" in qs:
                    received["code"] = qs["code"][0]
                    received["state"] = qs.get("state", [""])[0]
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(
                        b"<h2>YouTube OAuth authorized!</h2><p>You may return to the terminal.</p>"
                    )
                else:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b"Missing authorization code.")

            def log_message(self, format: str, *args: Any) -> None:
                return

        print("\nOpen this URL in your browser to authorize YouTube upload access:\n")
        print(consent_url)
        print(f"\nListening for callback on {redirect_uri} ...")

        if open_browser:
            import webbrowser
            webbrowser.open(consent_url)

        server = HTTPServer(("127.0.0.1", port), _CallbackHandler)
        server.timeout = 180
        server.handle_request()
        server.server_close()

        code = received.get("code")
        if not code:
            raise OAuthConfigError("Did not receive authorization code before timeout.")
        if received.get("state") != state:
            raise OAuthConfigError("OAuth state mismatch; aborting.")

        token_resp = requests.post(
            token_uri,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=20.0,
        )
        token_resp.raise_for_status()
        tok_data = token_resp.json()

        token_payload = {
            "token": tok_data["access_token"],
            "refresh_token": tok_data.get("refresh_token", ""),
            "token_uri": token_uri,
            "client_id": client_id,
            "client_secret": client_secret,
            "scopes": OAUTH_SCOPES,
        }
        token_file = self.settings.youtube_token_file
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(json.dumps(token_payload, indent=2), encoding="utf-8")
        os.chmod(token_file, 0o600)
        self.db.log_event(None, "oauth_setup", "ok", f"Saved OAuth token to {token_file}")
        return token_file

    def get_access_token(self) -> str:
        """Obtain a fresh OAuth access token using stored refresh_token or env vars."""
        if (
            self.settings.youtube_client_id
            and self.settings.youtube_client_secret
            and self.settings.youtube_refresh_token
        ):
            return self._refresh_access_token(
                client_id=self.settings.youtube_client_id,
                client_secret=self.settings.youtube_client_secret,
                refresh_token=self.settings.youtube_refresh_token,
                token_uri=GOOGLE_TOKEN_URI,
            )

        token_file = self.settings.youtube_token_file
        if not token_file.exists():
            raise OAuthConfigError(
                f"OAuth token file not found at {token_file}. Run `python scripts/setup_oauth.py` first."
            )
        data = json.loads(token_file.read_text(encoding="utf-8"))
        refresh_token = data.get("refresh_token", "").strip()
        client_id = data.get("client_id", "").strip()
        client_secret = data.get("client_secret", "").strip()
        token_uri = data.get("token_uri", GOOGLE_TOKEN_URI)

        if not refresh_token or not client_id or not client_secret:
            if data.get("token"):
                return str(data["token"])
            raise OAuthConfigError("Stored OAuth token lacks refresh_token/client credentials.")

        access_token = self._refresh_access_token(client_id, client_secret, refresh_token, token_uri)
        data["token"] = access_token
        token_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return access_token

    @staticmethod
    def _refresh_access_token(
        client_id: str, client_secret: str, refresh_token: str, token_uri: str
    ) -> str:
        resp = requests.post(
            token_uri,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=20.0,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "access_token" not in payload:
            raise OAuthConfigError("Token refresh succeeded without returning access_token.")
        return str(payload["access_token"])

    def build_upload_metadata(
        self,
        video_record: dict[str, Any],
        mode: str = "scheduled",
        slot: ScheduleSlot | None = None,
    ) -> dict[str, Any]:
        """Build YouTube API snippet+status payload while strictly enforcing safety gates."""
        if video_record.get("youtube_video_id"):
            raise DuplicateUploadError(
                f"Video '{video_record['id']}' was already uploaded as {video_record['youtube_video_id']}."
            )
        if self.db.is_video_duplicate(video_record.get("video_sha256", ""), exclude_video_id=video_record["id"]):
            raise DuplicateUploadError(
                f"Duplicate video file hash detected for '{video_record['id']}'."
            )

        # Requirement #12 safety enforcement
        first_approved = self.db.is_first_video_approved() or self.settings.first_video_approved_env
        auto_ok, gate_reason = self.db.can_auto_publish(self.settings)

        if mode == "private_test":
            # Private test upload is strictly private (no publishAt, never public!)
            privacy_status = "private"
            publish_at = None
        elif mode in {"scheduled", "public"}:
            if self.settings.require_first_video_approval and not first_approved:
                raise SafetyGateError(
                    "Public or scheduled publishing is BLOCKED until you approve your first test video. "
                    "Use the dashboard or `approve` command first, or upload with `--private-test`."
                )
            if not video_record.get("approved"):
                raise SafetyGateError(
                    f"Video '{video_record['id']}' has not been approved for publishing yet."
                )
            if mode == "scheduled":
                if not auto_ok and self.settings.target_privacy_status == "public":
                    raise SafetyGateError(gate_reason)
                if slot is None:
                    slot = next_publish_slot(
                        hour=self.settings.schedule_hour,
                        minute=self.settings.schedule_minute,
                        tz_name=self.settings.schedule_timezone,
                        taken_local_dates=self.db.get_taken_schedule_dates(),
                    )
                # YouTube Data API v3 requires privacyStatus="private" when publishAt is set
                privacy_status = "private"
                publish_at = slot.publish_at_iso
            else:
                if not auto_ok:
                    raise SafetyGateError(gate_reason)
                privacy_status = self.settings.target_privacy_status
                publish_at = None
        else:
            raise ValueError(f"Unsupported upload mode: {mode}")

        status_body: dict[str, Any] = {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        }
        if publish_at:
            status_body["publishAt"] = publish_at

        return {
            "snippet": {
                "title": video_record["seo_title"][:100],
                "description": video_record["seo_description"][:5000],
                "tags": video_record.get("tags", [])[:30],
                "categoryId": "27",  # Education
                "defaultLanguage": "en-US",
                "defaultAudioLanguage": "en-US",
            },
            "status": status_body,
        }

    def check_remote_duplicate(self, access_token: str, title: str) -> str | None:
        """Check authenticated channel videos for an identical title before uploading."""
        try:
            resp = requests.get(
                YOUTUBE_SEARCH_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                params={
                    "part": "snippet",
                    "forMine": "true",
                    "type": "video",
                    "q": title[:60],
                    "maxResults": 10,
                },
                timeout=15.0,
            )
            if resp.status_code != 200:
                return None
            norm_target = " ".join(title.lower().split())
            for item in resp.json().get("items", []):
                found = " ".join(str(item.get("snippet", {}).get("title", "")).lower().split())
                if found == norm_target:
                    return str(item["id"]["videoId"])
        except Exception as exc:
            logger.debug("Remote duplicate check skipped: %s", exc)
        return None

    def upload_video(
        self,
        video_id: str,
        mode: str = "scheduled",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        video = self.db.get_video(video_id)
        if not video:
            raise KeyError(f"Video not found: {video_id}")

        video_path = Path(video["video_path"])
        if not video_path.exists():
            raise FileNotFoundError(f"Rendered video file missing: {video_path}")

        slot: ScheduleSlot | None = None
        if mode == "scheduled":
            slot = next_publish_slot(
                hour=self.settings.schedule_hour,
                minute=self.settings.schedule_minute,
                tz_name=self.settings.schedule_timezone,
                taken_local_dates=self.db.get_taken_schedule_dates(),
            )

        metadata = self.build_upload_metadata(video, mode=mode, slot=slot)
        publish_at = metadata["status"].get("publishAt")
        privacy = metadata["status"]["privacyStatus"]

        if dry_run:
            self.db.log_event(
                video_id,
                "youtube_upload_dry_run",
                "ok",
                f"mode={mode} privacy={privacy} publishAt={publish_at or 'none'}",
            )
            return {
                "dry_run": True,
                "video_id": video_id,
                "mode": mode,
                "metadata": metadata,
                "scheduled_for_ny": slot.local_dt.isoformat() if slot else None,
            }

        access_token = self.get_access_token()
        existing_remote = self.check_remote_duplicate(access_token, video["seo_title"])
        if existing_remote:
            raise DuplicateUploadError(
                f"YouTube channel already contains video '{video['seo_title']}' (ID: {existing_remote})."
            )

        file_size = video_path.stat().st_size
        init_resp = requests.post(
            YOUTUBE_RESUMABLE_UPLOAD_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(file_size),
                "X-Upload-Content-Type": "video/mp4",
            },
            json=metadata,
            timeout=30.0,
        )
        init_resp.raise_for_status()
        upload_url = init_resp.headers.get("Location")
        if not upload_url:
            raise RuntimeError("YouTube resumable upload did not return an upload Location URL.")

        chunk_size = 4 * 1024 * 1024
        uploaded_json: dict[str, Any] | None = None
        with open(video_path, "rb") as f:
            offset = 0
            while offset < file_size:
                chunk = f.read(chunk_size)
                end = offset + len(chunk) - 1
                put_resp = requests.put(
                    upload_url,
                    headers={
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{file_size}",
                        "Content-Type": "video/mp4",
                    },
                    data=chunk,
                    timeout=120.0,
                )
                if put_resp.status_code in (200, 201):
                    uploaded_json = put_resp.json()
                    break
                if put_resp.status_code != 308:
                    put_resp.raise_for_status()
                offset = end + 1

        if not uploaded_json or not uploaded_json.get("id"):
            raise RuntimeError("YouTube upload finished without returning a video ID.")

        yt_id = str(uploaded_json["id"])
        yt_url = f"https://www.youtube.com/shorts/{yt_id}"
        self.db.mark_uploaded(
            video_id=video_id,
            youtube_video_id=yt_id,
            youtube_url=yt_url,
            privacy_status=privacy,
            scheduled_for_utc=publish_at,
            scheduled_for_ny=slot.local_dt.isoformat() if slot else None,
            scheduled_local_date=slot.local_date_str if slot else None,
        )
        logger.info("Uploaded %s -> %s (privacy=%s, publishAt=%s)", video_id, yt_url, privacy, publish_at)
        return {
            "dry_run": False,
            "video_id": video_id,
            "youtube_video_id": yt_id,
            "youtube_url": yt_url,
            "privacy_status": privacy,
            "publish_at_utc": publish_at,
            "scheduled_for_ny": slot.local_dt.isoformat() if slot else None,
        }
