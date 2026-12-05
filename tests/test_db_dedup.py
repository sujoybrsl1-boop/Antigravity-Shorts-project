import sqlite3
import pytest

from shorts_automation.db import AutomationDB


def _sample_video(vid="20261205-roanoke", slug="roanoke-1587", s_hash="s1", v_hash="v1"):
    return {
        "id": vid,
        "topic_slug": slug,
        "topic_title": "Lost Colony of Roanoke",
        "script_sha256": s_hash,
        "video_sha256": v_hash,
        "status": "rendered",
        "approved": False,
        "scheduled_for_utc": "2026-12-06T02:00:00Z",
        "scheduled_for_ny": "2026-12-05T21:00:00-05:00",
        "scheduled_local_date": "2026-12-05",
        "seo_title": "Lost Colony of Roanoke (1587) #Shorts",
        "seo_description": "Test description",
        "hashtags": "#Shorts #USHistory",
        "tags": ["US history"],
        "script_payload": {"scenes": []},
        "output_dir": "/tmp/out",
        "video_path": "/tmp/out/video.mp4",
        "thumbnail_path": "/tmp/out/thumb.jpg",
        "duration_seconds": 42.5,
    }


def test_deduplication_across_topic_script_and_video_hash(tmp_path):
    db = AutomationDB(tmp_path / "test.db")
    db.record_topic("roanoke-1587", "Roanoke", "1587", "NC", "https://example.com", {})
    assert db.is_topic_used("roanoke-1587") is True
    assert db.is_topic_used("db-cooper-1971") is False

    db.save_video(_sample_video())
    assert db.is_script_duplicate("s1") is True
    assert db.is_video_duplicate("v1") is True

    # Attempting to insert duplicate topic_slug or script_sha256 raises IntegrityError
    with pytest.raises(sqlite3.IntegrityError):
        db.save_video(_sample_video(vid="vid-2", slug="roanoke-1587", s_hash="s2", v_hash="v2"))

    with pytest.raises(sqlite3.IntegrityError):
        db.save_video(_sample_video(vid="vid-3", slug="other-slug", s_hash="s1", v_hash="v3"))


def test_taken_schedule_dates_and_audit_logs(tmp_path):
    db = AutomationDB(tmp_path / "test.db")
    db.save_video(_sample_video())
    assert db.get_taken_schedule_dates() == set()

    db.mark_uploaded(
        video_id="20261205-roanoke",
        youtube_video_id="yt123",
        youtube_url="https://www.youtube.com/shorts/yt123",
        privacy_status="private",
        scheduled_for_utc="2026-12-06T02:00:00Z",
        scheduled_for_ny="2026-12-05T21:00:00-05:00",
        scheduled_local_date="2026-12-05",
    )
    assert db.get_taken_schedule_dates() == {"2026-12-05"}
    logs = db.list_logs()
    assert any(entry["action"] == "youtube_upload" and entry["status"] == "ok" for entry in logs)


def test_private_test_clears_schedule_and_does_not_block_slot(tmp_path):
    db = AutomationDB(tmp_path / "priv.db")
    db.save_video(_sample_video(vid="priv-1", slug="priv-slug", s_hash="ps1", v_hash="pv1"))
    db.mark_uploaded(
        video_id="priv-1",
        youtube_video_id="yt_priv",
        youtube_url="https://www.youtube.com/shorts/yt_priv",
        privacy_status="private",
        scheduled_for_utc=None,
        scheduled_for_ny=None,
        scheduled_local_date=None,
        clear_schedule=True,
    )
    row = db.get_video("priv-1")
    assert row is not None
    assert row["status"] == "uploaded"
    assert row["scheduled_for_utc"] is None
    assert row["scheduled_local_date"] is None
    assert db.get_taken_schedule_dates() == set()
