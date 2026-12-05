import threading
import requests

from config.settings import load_settings
from shorts_automation.dashboard import create_server


def test_dashboard_http_endpoints_range_streaming_and_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_PUBLISH_ENABLED", "false")
    monkeypatch.setenv("REQUIRE_FIRST_VIDEO_APPROVAL", "true")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "dash.db"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))

    settings = load_settings(root=tmp_path)
    server, service = create_server(settings=settings, host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        vid_dir = tmp_path / "output" / "vid-test-1"
        (vid_dir / "images").mkdir(parents=True)
        mp4 = vid_dir / "test.mp4"
        mp4.write_bytes(b"0123456789ABCDEF" * 10)
        service.db.save_video(
            {
                "id": "vid-test-1",
                "topic_slug": "test-roanoke",
                "topic_title": "Lost Colony of Roanoke",
                "script_sha256": "abc123",
                "video_sha256": "def456",
                "status": "rendered",
                "approved": False,
                "seo_title": "Lost Colony of Roanoke (1587) #Shorts",
                "seo_description": "Desc",
                "hashtags": "#Shorts #USHistory",
                "tags": ["US history"],
                "script_payload": {"scenes": [{"scene_number": 1, "era_tag": "1587", "narration": "Test"}]},
                "output_dir": str(vid_dir),
                "video_path": str(mp4),
                "duration_seconds": 40.0,
            }
        )

        base = f"http://127.0.0.1:{port}"
        assert requests.get(f"{base}/", timeout=5).status_code == 200

        state = requests.get(f"{base}/api/state", timeout=5).json()
        assert state["gate"]["first_video_approved"] is False
        assert state["gate"]["auto_publish_allowed"] is False
        assert len(state["videos"]) == 1

        # Enabling auto-publish before first-video approval MUST return 403 Forbidden
        r_forbid = requests.post(f"{base}/api/autopublish", json={"state": "on"}, timeout=5)
        assert r_forbid.status_code == 403

        # HTTP Range 206 streaming check
        r_media = requests.get(
            f"{base}/media/vid-test-1/video.mp4",
            headers={"Range": "bytes=0-15"},
            timeout=5,
        )
        assert r_media.status_code == 206
        assert r_media.content == b"0123456789ABCDEF"

        # Approve first video -> unlocks gate
        r_app = requests.post(f"{base}/api/videos/vid-test-1/approve", json={}, timeout=5)
        assert r_app.status_code == 200
        state2 = requests.get(f"{base}/api/state", timeout=5).json()
        assert state2["gate"]["first_video_approved"] is True
    finally:
        server.shutdown()
        server.server_close()
