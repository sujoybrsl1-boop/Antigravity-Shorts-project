import json
import socket
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from config.settings import load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.pipeline import main as cli_main
from shorts_automation.youtube_uploader import (
    DuplicateUploadError,
    OAuthConfigError,
    SafetyGateError,
    YouTubeUploader,
)


def _seed_video(db: AutomationDB, tmp_path, vid="vid-1"):
    mp4 = tmp_path / f"{vid}.mp4"
    mp4.write_bytes(b"fake-mp4-data")
    db.save_video(
        {
            "id": vid,
            "topic_slug": f"slug-{vid}",
            "topic_title": "D.B. Cooper",
            "script_sha256": f"hash-{vid}",
            "video_sha256": f"vhash-{vid}",
            "status": "rendered",
            "approved": False,
            "seo_title": "The D.B. Cooper Hijacking (1971) #Shorts",
            "seo_description": "History short",
            "hashtags": "#Shorts #USHistory",
            "tags": ["US history"],
            "script_payload": {"scenes": []},
            "output_dir": str(tmp_path),
            "video_path": str(mp4),
            "duration_seconds": 41.0,
        }
    )


def test_auto_publish_disabled_until_first_video_approved(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "false")
    monkeypatch.setenv("REQUIRE_FIRST_VIDEO_APPROVAL", "true")
    monkeypatch.setenv("FIRST_VIDEO_APPROVED", "false")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "gate.db"))

    settings = load_settings(root=tmp_path)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)
    _seed_video(db, tmp_path)

    ok, reason = db.can_auto_publish(settings)
    assert ok is False
    assert "first test video" in reason.lower()

    # Scheduled and public uploads MUST fail before first test video approval
    with pytest.raises(SafetyGateError):
        uploader.upload_video("vid-1", mode="scheduled", dry_run=True)

    with pytest.raises(SafetyGateError):
        uploader.upload_video("vid-1", mode="public", dry_run=True)

    # Private test upload IS allowed and forces private without publishAt
    priv = uploader.upload_video("vid-1", mode="private_test", dry_run=True)
    assert priv["metadata"]["status"]["privacyStatus"] == "private"
    assert "publishAt" not in priv["metadata"]["status"]

    # Approving first video unlocks first_video_approved, still requires auto_publish enabled
    db.approve_video("vid-1", unlock_first_video=True)
    assert db.is_first_video_approved() is True
    ok2, _ = db.can_auto_publish(settings)
    assert ok2 is False

    # Enabling auto-publish now unlocks scheduled 9 PM ET upload!
    db.set_auto_publish_override(True)
    ok3, _ = db.can_auto_publish(settings)
    assert ok3 is True

    sched = uploader.upload_video("vid-1", mode="scheduled", dry_run=True)
    assert sched["metadata"]["status"]["privacyStatus"] == "private"
    assert sched["metadata"]["status"]["publishAt"].endswith("Z")


def test_duplicate_video_upload_blocked(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("REQUIRE_FIRST_VIDEO_APPROVAL", "false")
    settings = load_settings(root=tmp_path)
    db = AutomationDB(tmp_path / "dup.db")
    uploader = YouTubeUploader(settings, db)
    _seed_video(db, tmp_path, vid="vid-a")
    db.approve_video("vid-a")
    db.mark_uploaded("vid-a", "yt_abc", "https://www.youtube.com/shorts/yt_abc", "private")

    with pytest.raises(DuplicateUploadError):
        uploader.upload_video("vid-a", mode="private_test", dry_run=True)


def test_android_manual_oauth_extraction_and_refresh_token_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "cid")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "csecret")
    token_file = tmp_path / "secrets" / "token.json"
    monkeypatch.setenv("YOUTUBE_TOKEN_FILE", str(token_file))

    settings = load_settings(root=tmp_path)
    db = AutomationDB(tmp_path / "oauth.db")
    uploader = YouTubeUploader(settings, db)

    assert (
        uploader._extract_oauth_code("http://127.0.0.1:8765/callback?code=abc123&state=xyz", "xyz")
        == "abc123"
    )
    assert uploader._extract_oauth_code("raw_code_456", "xyz") == "raw_code_456"
    with pytest.raises(OAuthConfigError, match="state missing or mismatched"):
        uploader._extract_oauth_code("http://127.0.0.1:8765/callback?code=abc&state=bad", "xyz")

    # Missing refresh_token in OAuth token exchange response MUST fail
    fake_resp = MagicMock()
    fake_resp.json.return_value = {"access_token": "ya29.only-access"}
    fake_resp.raise_for_status.return_value = None
    with (
        patch("builtins.input", return_value="raw_code_456"),
        patch("shorts_automation.youtube_uploader.requests.post", return_value=fake_resp),
        pytest.raises(OAuthConfigError, match="refresh_token"),
    ):
        uploader.run_interactive_oauth(manual=True)

    # Stored token.json without refresh_token MUST fail instead of returning stale access token
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(json.dumps({"token": "stale", "client_id": "cid", "client_secret": "csecret"}))
    with pytest.raises(OAuthConfigError, match="refresh_token"):
        uploader.get_access_token()


def test_verify_video_status_and_private_test_clears_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ver.db"))
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "cid")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "rtok")

    settings = load_settings(root=tmp_path)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)
    _seed_video(db, tmp_path, vid="vid-v")
    # Simulate pre-populated scheduled_local_date from produce_short()
    with db._connect() as conn:
        conn.execute("UPDATE videos SET scheduled_local_date = '2026-12-05' WHERE id = 'vid-v'")

    # Mock upload_video network calls for private_test
    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "fresh_tok"}
    search_resp = MagicMock(status_code=200)
    search_resp.json.return_value = {"items": []}
    init_resp = MagicMock(status_code=200, headers={"Location": "https://upload.example/123"})
    put_resp = MagicMock(status_code=200)
    put_resp.json.return_value = {"id": "yt_test_99"}

    with (
        patch("shorts_automation.youtube_uploader.requests.post", side_effect=[token_resp, init_resp]),
        patch("shorts_automation.youtube_uploader.requests.get", return_value=search_resp),
        patch("shorts_automation.youtube_uploader.requests.put", return_value=put_resp),
    ):
        res = uploader.upload_video("vid-v", mode="private_test", dry_run=False)

    assert res["privacy_status"] == "private"
    assert res["publish_at_utc"] is None
    assert db.get_taken_schedule_dates() == set()

    # Now verify_video_status
    token_resp2 = MagicMock(status_code=200)
    token_resp2.json.return_value = {"access_token": "fresh_tok"}
    vid_resp = MagicMock(status_code=200)
    vid_resp.json.return_value = {
        "items": [
            {
                "id": "yt_test_99",
                "snippet": {"title": "The D.B. Cooper Hijacking (1971) #Shorts"},
                "status": {
                    "privacyStatus": "private",
                    "uploadStatus": "processed",
                    "selfDeclaredMadeForKids": False,
                },
                "processingDetails": {"processingStatus": "succeeded"},
            }
        ]
    }
    with (
        patch("shorts_automation.youtube_uploader.requests.post", return_value=token_resp2),
        patch("shorts_automation.youtube_uploader.requests.get", return_value=vid_resp),
    ):
        rc = cli_main(["verify", "vid-v"])

    assert rc == 0
    logs = db.list_logs()
    assert any(l["action"] == "youtube_verify" and l["status"] == "ok" for l in logs)


def test_workflow_safety_defaults_and_dispatch_options():
    wf = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "daily_shorts.yml").read_text(
        encoding="utf-8"
    )
    assert 'cron: "20 23 * * *"' in wf
    assert "- review_only" in wf
    assert "- private_test" in wf
    assert "auto_daily" not in wf
    assert "vars.AUTO_PUBLISH_ENABLED || 'false'" in wf
    assert "vars.REQUIRE_FIRST_VIDEO_APPROVAL || 'true'" in wf
    assert "vars.FIRST_VIDEO_APPROVED || 'false'" in wf


def test_review_only_never_uploads_and_private_test_forces_private_even_if_auto_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "cli.db"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("REQUIRE_FIRST_VIDEO_APPROVAL", "false")
    monkeypatch.setenv("FIRST_VIDEO_APPROVED", "true")
    monkeypatch.setenv("TARGET_PRIVACY_STATUS", "public")

    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"fake-mp4")

    def _fake_produce(self, topic_query=None):
        vid = "vid-cli-1"
        if not self.db.get_video(vid):
            self.db.save_video(
                {
                    "id": vid,
                    "topic_slug": "slug-cli-1",
                    "topic_title": "Test Topic",
                    "script_sha256": "sc-1",
                    "video_sha256": "vh-1",
                    "status": "rendered",
                    "approved": True,
                    "seo_title": "Test Topic (1921) #Shorts",
                    "seo_description": "Desc",
                    "hashtags": "#Shorts",
                    "tags": ["US history"],
                    "script_payload": {"scenes": []},
                    "output_dir": str(tmp_path),
                    "video_path": str(mp4),
                    "duration_seconds": 40.0,
                }
            )
        return {"video_id": vid}

    with (
        patch("shorts_automation.pipeline.ShortsPipeline.produce_short", _fake_produce),
        patch("shorts_automation.youtube_uploader.YouTubeUploader.upload_video") as mock_upload,
    ):
        rc_review = cli_main(["run"])
        assert rc_review == 0
        mock_upload.assert_not_called()

    # Now verify --upload-mode private_test forces privacyStatus='private' and NO publishAt
    with patch("shorts_automation.pipeline.ShortsPipeline.produce_short", _fake_produce):
        rc_priv = cli_main(["run", "--upload-mode", "private_test", "--dry-run-upload"])
        assert rc_priv == 0

    settings = load_settings(root=tmp_path)
    db = AutomationDB(settings.database_path)
    logs = db.list_logs()
    assert any(
        l["action"] == "youtube_upload_dry_run"
        and "mode=private_test privacy=private publishAt=none" in l["details"]
        for l in logs
    )


def test_auto_publish_false_blocks_scheduled_regardless_of_target_privacy(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "false")
    monkeypatch.setenv("REQUIRE_FIRST_VIDEO_APPROVAL", "false")
    monkeypatch.setenv("TARGET_PRIVACY_STATUS", "unlisted")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "unlisted.db"))

    settings = load_settings(root=tmp_path)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)
    _seed_video(db, tmp_path, vid="vid-u")
    db.approve_video("vid-u", unlock_first_video=True)

    with pytest.raises(SafetyGateError):
        uploader.upload_video("vid-u", mode="scheduled", dry_run=True)


def test_oauth_strict_state_validation_and_favicon_resilient_callback(tmp_path, monkeypatch):
    token_file = tmp_path / "secrets" / "token.json"
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(json.dumps({"token": "stale_only", "client_id": "cid", "client_secret": "sec"}))
    monkeypatch.setenv("YOUTUBE_TOKEN_FILE", str(token_file))

    settings = load_settings(root=tmp_path)
    db = AutomationDB(tmp_path / "oauth_strict.db")
    uploader = YouTubeUploader(settings, db)

    # 1. has_refresh_token() must align with get_access_token() (False when refresh_token missing)
    assert uploader.has_refresh_token() is False

    # 2. Stripped/missing state parameter in pasted callback URL MUST raise OAuthConfigError
    with pytest.raises(OAuthConfigError, match="state missing or mismatched"):
        uploader._extract_oauth_code("http://127.0.0.1:8765/callback?code=abc123", "xyz")

    # 3. Browser callback listener must ignore /favicon.ico and still accept valid /callback
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]

    result_box: dict[str, str] = {}

    def _run_listener() -> None:
        result_box["code"] = YouTubeUploader._listen_for_oauth_callback(
            port=free_port, expected_state="teststate", timeout_seconds=10
        )

    t = threading.Thread(target=_run_listener, daemon=True)
    t.start()

    for _ in range(25):
        try:
            r_fav = requests.get(f"http://127.0.0.1:{free_port}/favicon.ico", timeout=2)
            assert r_fav.status_code == 204
            break
        except requests.ConnectionError:
            time.sleep(0.05)

    r_cb = requests.get(
        f"http://127.0.0.1:{free_port}/callback?code=good_code&state=teststate", timeout=2
    )
    assert r_cb.status_code == 200
    t.join(timeout=5)
    assert result_box.get("code") == "good_code"


def test_verify_video_status_handles_missing_and_processing_failures(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "ver_fail.db"))
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "cid")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "rtok")

    settings = load_settings(root=tmp_path)
    db = AutomationDB(settings.database_path)
    uploader = YouTubeUploader(settings, db)
    _seed_video(db, tmp_path, vid="vid-f")
    db.mark_uploaded(
        "vid-f",
        "yt_fail_1",
        "https://www.youtube.com/shorts/yt_fail_1",
        "private",
        clear_schedule=True,
    )

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "fresh_tok"}

    # Case 1: Missing video on YouTube
    missing_resp = MagicMock(status_code=200)
    missing_resp.json.return_value = {"items": []}
    with (
        patch("shorts_automation.youtube_uploader.requests.post", return_value=token_resp),
        patch("shorts_automation.youtube_uploader.requests.get", return_value=missing_resp),
    ):
        assert cli_main(["verify", "yt_missing"]) == 2
    assert any(l["action"] == "youtube_verify" and l["status"] == "error" for l in db.list_logs())

    # Case 2: Failed processing / uploadStatus=failed
    failed_resp = MagicMock(status_code=200)
    failed_resp.json.return_value = {
        "items": [
            {
                "id": "yt_fail_1",
                "snippet": {"title": "Broken Video"},
                "status": {
                    "privacyStatus": "private",
                    "uploadStatus": "failed",
                    "failureReason": "codec",
                },
                "processingDetails": {
                    "processingStatus": "failed",
                    "processingFailureReason": "invalidFormat",
                },
            }
        ]
    }
    with (
        patch("shorts_automation.youtube_uploader.requests.post", return_value=token_resp),
        patch("shorts_automation.youtube_uploader.requests.get", return_value=failed_resp),
    ):
        report = uploader.verify_video_status("yt_fail_1", local_video_id="vid-f")
        assert report["healthy"] is False
        assert report["processing_failure_reason"] == "invalidFormat"
        rc_fail = cli_main(["verify", "vid-f"])
        assert rc_fail == 2

    # Case 3: Rejected video
    rejected_resp = MagicMock(status_code=200)
    rejected_resp.json.return_value = {
        "items": [
            {
                "id": "yt_fail_1",
                "snippet": {"title": "Rejected Video"},
                "status": {
                    "privacyStatus": "private",
                    "uploadStatus": "rejected",
                    "rejectionReason": "duplicate",
                },
                "processingDetails": {"processingStatus": "terminated"},
            }
        ]
    }
    with (
        patch("shorts_automation.youtube_uploader.requests.post", return_value=token_resp),
        patch("shorts_automation.youtube_uploader.requests.get", return_value=rejected_resp),
    ):
        assert cli_main(["verify", "vid-f"]) == 2
