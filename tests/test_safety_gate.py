import pytest

from config.settings import load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.youtube_uploader import DuplicateUploadError, SafetyGateError, YouTubeUploader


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
