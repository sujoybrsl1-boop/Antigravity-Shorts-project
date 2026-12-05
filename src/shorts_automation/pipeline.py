"""End-to-end pipeline orchestrator and CLI for US History & Mysteries YouTube Shorts."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config.settings import Settings, load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.logging_config import setup_logging
from shorts_automation.music import MusicGenerator
from shorts_automation.renderer import VO_DELAY, VideoRenderer
from shorts_automation.researcher import TopicResearcher
from shorts_automation.scenes import SceneGenerator
from shorts_automation.scheduler import is_publish_window_now, next_publish_slot
from shorts_automation.scriptwriter import ScriptWriter
from shorts_automation.seo import SEOGenerator
from shorts_automation.subtitles import SubtitleGenerator
from shorts_automation.voiceover import VoiceoverGenerator
from shorts_automation.youtube_uploader import SafetyGateError, YouTubeUploader

logger = logging.getLogger("shorts_automation.pipeline")


class ShortsPipeline:
    """Coordinates research -> script -> TTS -> 6 scenes -> subtitles/music -> FFmpeg -> SEO -> gated upload."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()
        setup_logging(self.settings.log_dir)
        self.db = AutomationDB(self.settings.database_path)
        self.researcher = TopicResearcher(self.settings, self.db)
        self.scriptwriter = ScriptWriter(self.settings)
        self.voiceover = VoiceoverGenerator(self.settings)
        self.scenes = SceneGenerator(self.settings)
        self.music = MusicGenerator(self.settings)
        self.subtitles = SubtitleGenerator()
        self.renderer = VideoRenderer(self.settings)
        self.seo = SEOGenerator()
        self.uploader = YouTubeUploader(self.settings, self.db)

    def produce_short(self, topic_query: str | None = None) -> dict[str, Any]:
        """Generate one complete 9:16 Short and persist metadata to SQLite (does NOT auto-publish)."""
        dossier = self.researcher.research_next_topic(forced_topic=topic_query)
        script_payload = self.scriptwriter.generate_script(dossier)

        if self.db.is_script_duplicate(script_payload["script_sha256"]):
            raise RuntimeError(
                f"Duplicate script detected for '{dossier['title']}' ({script_payload['script_sha256'][:12]})."
            )

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        video_id = f"{stamp}-{dossier['slug']}"
        work_dir = self.settings.output_dir / video_id
        work_dir.mkdir(parents=True, exist_ok=True)

        (work_dir / "01-research.json").write_text(json.dumps(dossier, indent=2), encoding="utf-8")
        (work_dir / "02-script.json").write_text(json.dumps(script_payload, indent=2), encoding="utf-8")

        vo_meta = self.voiceover.synthesize(script_payload["scenes"], work_dir / "audio")
        scene_imgs = self.scenes.generate_all(script_payload["scenes"], dossier, work_dir / "images")

        target_dur = round(max(30.5, min(59.0, float(vo_meta["total_duration"]) + VO_DELAY + 1.0)), 2)
        music_wav = self.music.generate(target_dur, work_dir / "audio", seed_key=dossier["slug"])
        subs_meta = self.subtitles.generate(
            vo_meta,
            work_dir,
            vo_delay=VO_DELAY,
            width=self.settings.video_width,
            height=self.settings.video_height,
        )

        final_mp4 = work_dir / f"{dossier['slug']}-1080x1920.mp4"
        render_meta = self.renderer.render(
            script_payload=script_payload,
            vo_metadata=vo_meta,
            scene_images=scene_imgs,
            music_wav=music_wav,
            ass_path=Path(subs_meta["ass_path"]),
            work_dir=work_dir,
            output_mp4=final_mp4,
        )

        if self.db.is_video_duplicate(render_meta["video_sha256"]):
            raise RuntimeError("Rendered video matches an existing SHA-256 hash in the database.")

        seo_meta = self.seo.generate(dossier, script_payload, vo_metadata=vo_meta, vo_delay=VO_DELAY)
        (work_dir / "07-seo.json").write_text(json.dumps(seo_meta, indent=2), encoding="utf-8")

        slot = next_publish_slot(
            hour=self.settings.schedule_hour,
            minute=self.settings.schedule_minute,
            tz_name=self.settings.schedule_timezone,
            taken_local_dates=self.db.get_taken_schedule_dates(),
        )

        self.db.record_topic(
            slug=dossier["slug"],
            title=dossier["title"],
            era=dossier["era"],
            location=dossier["location"],
            source_url=(dossier.get("source_urls") or [""])[0],
            dossier=dossier,
        )
        self.db.save_video(
            {
                "id": video_id,
                "topic_slug": dossier["slug"],
                "topic_title": dossier["title"],
                "script_sha256": script_payload["script_sha256"],
                "video_sha256": render_meta["video_sha256"],
                "status": "rendered",
                "approved": False,
                "scheduled_for_utc": slot.publish_at_iso,
                "scheduled_for_ny": slot.local_dt.isoformat(),
                "scheduled_local_date": slot.local_date_str,
                "seo_title": seo_meta["title"],
                "seo_description": seo_meta["description"],
                "hashtags": seo_meta["hashtags"],
                "tags": seo_meta["tags"],
                "script_payload": script_payload,
                "output_dir": str(work_dir),
                "video_path": render_meta["video_path"],
                "thumbnail_path": render_meta["thumbnail_path"],
                "duration_seconds": render_meta["duration_seconds"],
            }
        )

        logger.info("Short ready for review: %s (%.2fs)", final_mp4, render_meta["duration_seconds"])
        return {
            "video_id": video_id,
            "dossier": dossier,
            "script": script_payload,
            "voiceover": vo_meta,
            "scenes": scene_imgs,
            "subtitles": subs_meta,
            "render": render_meta,
            "seo": seo_meta,
            "next_slot": {
                "ny_local": slot.local_dt.isoformat(),
                "utc": slot.publish_at_iso,
                "tz_abbr": slot.tz_abbr,
                "is_dst": slot.is_dst,
            },
        }

    def run_daily_cycle(
        self,
        topic_query: str | None = None,
        enforce_ny_window: bool = False,
        dry_run_upload: bool = False,
    ) -> dict[str, Any]:
        """Run daily scheduled automation: generate Short and only publish if safety gates allow."""
        if enforce_ny_window and not is_publish_window_now(
            hour=self.settings.schedule_hour,
            minute=self.settings.schedule_minute,
            tz_name=self.settings.schedule_timezone,
        ):
            msg = "Skipped run: outside target America/New_York 9:00 PM DST window."
            logger.info(msg)
            self.db.log_event(None, "daily_window_skip", "ok", msg)
            return {"skipped": True, "reason": msg}

        produced = self.produce_short(topic_query=topic_query)
        video_id = produced["video_id"]

        auto_ok, gate_reason = self.db.can_auto_publish(self.settings)
        if not auto_ok:
            logger.info("Safety gate active (%s). Video '%s' saved for review.", gate_reason, video_id)
            self.db.log_event(video_id, "auto_publish_blocked", "ok", gate_reason)
            return {
                "skipped": False,
                "video_id": video_id,
                "published": False,
                "gate_reason": gate_reason,
                "produced": produced,
            }

        # When auto-publish is unlocked and enabled, automatically approve newly rendered daily video
        self.db.approve_video(video_id, unlock_first_video=False)
        upload_res = self.uploader.upload_video(video_id, mode="scheduled", dry_run=dry_run_upload)
        return {
            "skipped": False,
            "video_id": video_id,
            "published": not dry_run_upload,
            "upload": upload_res,
            "produced": produced,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="shorts-automation",
        description="US History & Mysteries YouTube Shorts Automation CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Research, script, voice, render, and prepare a Short")
    p_run.add_argument("--topic", default=None, help="Optional specific US history topic")
    p_run.add_argument("--daily", action="store_true", help="Run daily cycle (attempts upload only if unlocked)")
    p_run.add_argument(
        "--upload-mode",
        choices=["none", "daily", "private_test"],
        default=None,
        help="Optional post-render upload mode (none | daily | private_test)",
    )
    p_run.add_argument("--enforce-window", action="store_true", help="Skip if outside 9 PM America/New_York window")
    p_run.add_argument("--dry-run-upload", action="store_true", help="Simulate upload payload without calling YouTube")

    p_app = sub.add_parser("approve", help="Approve a rendered video and unlock first-video safety gate")
    p_app.add_argument("video_id", help="Video ID to approve")

    p_auto = sub.add_parser("autopublish", help="Enable or disable dashboard auto-publish override")
    p_auto.add_argument("state", choices=["on", "off", "inherit"])

    p_up = sub.add_parser("upload", help="Upload a specific video to YouTube")
    p_up.add_argument("video_id", help="Video ID to upload")
    p_up.add_argument("--mode", choices=["private_test", "scheduled", "public"], default="scheduled")
    p_up.add_argument("--dry-run", action="store_true")

    sub.add_parser("status", help="Show safety gate, DST schedule slot, and recent videos")
    p_ver = sub.add_parser("verify", help="Verify uploaded YouTube video privacy, processing, and schedule")
    p_ver.add_argument("identifier", help="Local video_id or YouTube video ID")

    p_auth = sub.add_parser("auth", help="Run YouTube OAuth 2.0 consent setup")
    p_auth.add_argument("--browser", action="store_true", help="Open browser automatically")
    p_auth.add_argument("--manual", action="store_true", help="Paste redirected callback URL/code (Android friendly)")

    p_dash = sub.add_parser("dashboard", help="Start local web review dashboard")
    p_dash.add_argument("--host", default=None)
    p_dash.add_argument("--port", type=int, default=None)

    args = parser.parse_args(argv)
    settings = load_settings()
    pipeline = ShortsPipeline(settings)

    if args.command == "run":
        mode = args.upload_mode or ("daily" if args.daily else "none")
        if mode == "daily":
            res = pipeline.run_daily_cycle(
                topic_query=args.topic,
                enforce_ny_window=args.enforce_window,
                dry_run_upload=args.dry_run_upload,
            )
        elif mode == "private_test":
            produced = pipeline.produce_short(topic_query=args.topic)
            upload_res = pipeline.uploader.upload_video(
                produced["video_id"], mode="private_test", dry_run=args.dry_run_upload
            )
            res = {
                "skipped": False,
                "video_id": produced["video_id"],
                "upload": upload_res,
                "produced": produced,
            }
        else:
            res = pipeline.produce_short(topic_query=args.topic)
        print(json.dumps(res, indent=2, default=str))
        return 0

    if args.command == "approve":
        updated = pipeline.db.approve_video(args.video_id, unlock_first_video=True)
        print(json.dumps({"approved": updated["id"], "first_video_approved": True}, indent=2))
        return 0

    if args.command == "autopublish":
        val = None if args.state == "inherit" else (args.state == "on")
        pipeline.db.set_auto_publish_override(val)
        ok, reason = pipeline.db.can_auto_publish(settings)
        print(json.dumps({"auto_publish_allowed": ok, "reason": reason}, indent=2))
        return 0

    if args.command == "upload":
        try:
            res = pipeline.uploader.upload_video(args.video_id, mode=args.mode, dry_run=args.dry_run)
            print(json.dumps(res, indent=2))
            return 0
        except SafetyGateError as exc:
            print(f"SAFETY GATE BLOCKED: {exc}", file=sys.stderr)
            return 2

    if args.command == "status":
        slot = next_publish_slot(
            hour=settings.schedule_hour,
            minute=settings.schedule_minute,
            tz_name=settings.schedule_timezone,
            taken_local_dates=pipeline.db.get_taken_schedule_dates(),
        )
        ok, reason = pipeline.db.can_auto_publish(settings)
        payload = {
            "first_video_approved": pipeline.db.is_first_video_approved(),
            "auto_publish_allowed": ok,
            "gate_reason": reason,
            "oauth_client_configured": pipeline.uploader.has_oauth_client_config(),
            "oauth_token_ready": pipeline.uploader.has_refresh_token(),
            "next_9pm_ny_slot": {
                "local": slot.local_dt.isoformat(),
                "utc": slot.publish_at_iso,
                "tz_abbr": slot.tz_abbr,
                "is_dst": slot.is_dst,
            },
            "videos": [
                {
                    "id": v["id"],
                    "title": v["seo_title"],
                    "status": v["status"],
                    "approved": v["approved"],
                    "youtube_url": v.get("youtube_url"),
                    "scheduled_for_ny": v.get("scheduled_for_ny"),
                }
                for v in pipeline.db.list_videos(limit=15)
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0

    if args.command == "verify":
        video = pipeline.db.get_video(args.identifier)
        try:
            if video:
                yt_id = video.get("youtube_video_id")
                if not yt_id:
                    print(f"Video '{args.identifier}' has not been uploaded to YouTube yet.", file=sys.stderr)
                    return 2
                report = pipeline.uploader.verify_video_status(yt_id, local_video_id=video["id"])
            else:
                report = pipeline.uploader.verify_video_status(args.identifier)
        except Exception as exc:
            print(f"VERIFY FAILED: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, indent=2))
        return 0 if report.get("healthy", True) else 2

    if args.command == "auth":
        token_path = pipeline.uploader.run_interactive_oauth(
            open_browser=args.browser, manual=args.manual
        )
        print(f"Saved OAuth credentials to {token_path}")
        return 0

    if args.command == "dashboard":
        from shorts_automation.dashboard import run_dashboard

        run_dashboard(
            settings,
            host=args.host or settings.dashboard_host,
            port=args.port or settings.dashboard_port,
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
