"""SQLite state store for deduplication, approval safety locks, schedules, and audit logs."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from config.settings import Settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AutomationDB:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    era TEXT NOT NULL,
                    location TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    dossier_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    topic_slug TEXT NOT NULL UNIQUE,
                    topic_title TEXT NOT NULL,
                    script_sha256 TEXT NOT NULL UNIQUE,
                    video_sha256 TEXT,
                    status TEXT NOT NULL,
                    approved INTEGER NOT NULL DEFAULT 0,
                    approved_at TEXT,
                    scheduled_for_utc TEXT,
                    scheduled_for_ny TEXT,
                    scheduled_local_date TEXT,
                    youtube_video_id TEXT,
                    youtube_url TEXT,
                    privacy_status TEXT,
                    seo_title TEXT NOT NULL,
                    seo_description TEXT NOT NULL,
                    hashtags TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    script_json TEXT NOT NULL,
                    output_dir TEXT NOT NULL,
                    video_path TEXT NOT NULL,
                    thumbnail_path TEXT,
                    duration_seconds REAL DEFAULT 0.0,
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS upload_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id TEXT,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (video_id) REFERENCES videos(id) ON DELETE SET NULL
                );
                """
            )
            now = _utc_now()
            defaults = {
                "first_video_approved": "false",
                "first_approved_video_id": "",
                "dashboard_auto_publish": "inherit",
            }
            for k, v in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO app_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (k, v, now),
                )

    def get_state(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, _utc_now()),
            )

    def is_first_video_approved(self) -> bool:
        return self.get_state("first_video_approved", "false").lower() == "true"

    def can_auto_publish(self, settings: Settings) -> tuple[bool, str]:
        """Enforce Requirement #12: automatic public publishing remains disabled until first test video is approved."""
        override = self.get_state("dashboard_auto_publish", "inherit").lower()
        effective_auto = (
            settings.auto_publish_enabled if override == "inherit" else (override == "true")
        )
        first_approved = self.is_first_video_approved() or settings.first_video_approved_env
        if settings.require_first_video_approval and not first_approved:
            return (
                False,
                "Blocked by safety gate: first test video has not been approved yet.",
            )
        if not effective_auto:
            return (
                False,
                "Automatic public publishing is disabled (AUTO_PUBLISH_ENABLED=false).",
            )
        return True, "Automatic publishing is unlocked and enabled."

    def set_auto_publish_override(self, enabled: bool | None) -> None:
        val = "inherit" if enabled is None else ("true" if enabled else "false")
        self.set_state("dashboard_auto_publish", val)
        self.log_event(None, "auto_publish_setting", "ok", f"dashboard_auto_publish={val}")

    def is_topic_used(self, slug: str) -> bool:
        with self._connect() as conn:
            t = conn.execute("SELECT 1 FROM topics WHERE slug = ?", (slug,)).fetchone()
            v = conn.execute("SELECT 1 FROM videos WHERE topic_slug = ?", (slug,)).fetchone()
            return bool(t or v)

    def is_script_duplicate(self, script_sha256: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM videos WHERE script_sha256 = ?", (script_sha256,)
            ).fetchone()
            return row is not None

    def is_video_duplicate(self, video_sha256: str, exclude_video_id: str | None = None) -> bool:
        if not video_sha256:
            return False
        with self._connect() as conn:
            if exclude_video_id:
                row = conn.execute(
                    """
                    SELECT id FROM videos
                    WHERE video_sha256 = ? AND id != ? AND youtube_video_id IS NOT NULL
                    """,
                    (video_sha256, exclude_video_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM videos WHERE video_sha256 = ?",
                    (video_sha256,),
                ).fetchone()
            return row is not None

    def get_used_topic_slugs(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT slug FROM topics UNION SELECT topic_slug AS slug FROM videos"
            ).fetchall()
            return {str(r["slug"]) for r in rows}

    def get_taken_schedule_dates(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT scheduled_local_date FROM videos
                WHERE scheduled_local_date IS NOT NULL
                  AND scheduled_local_date != ''
                  AND scheduled_for_utc IS NOT NULL
                  AND scheduled_for_utc != ''
                  AND status IN ('scheduled', 'uploaded')
                """
            ).fetchall()
            return {str(r["scheduled_local_date"]) for r in rows}

    def record_topic(
        self,
        slug: str,
        title: str,
        era: str,
        location: str,
        source_url: str,
        dossier: dict[str, Any],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO topics (slug, title, era, location, source_url, dossier_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (slug, title, era, location, source_url, json.dumps(dossier), _utc_now()),
            )

    def save_video(self, record: dict[str, Any]) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO videos (
                    id, topic_slug, topic_title, script_sha256, video_sha256, status,
                    approved, approved_at, scheduled_for_utc, scheduled_for_ny, scheduled_local_date,
                    youtube_video_id, youtube_url, privacy_status,
                    seo_title, seo_description, hashtags, tags_json, script_json,
                    output_dir, video_path, thumbnail_path, duration_seconds, error_message,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["id"],
                    record["topic_slug"],
                    record["topic_title"],
                    record["script_sha256"],
                    record.get("video_sha256", ""),
                    record.get("status", "rendered"),
                    int(bool(record.get("approved", False))),
                    record.get("approved_at"),
                    record.get("scheduled_for_utc"),
                    record.get("scheduled_for_ny"),
                    record.get("scheduled_local_date"),
                    record.get("youtube_video_id"),
                    record.get("youtube_url"),
                    record.get("privacy_status"),
                    record["seo_title"],
                    record["seo_description"],
                    record["hashtags"],
                    json.dumps(record.get("tags", [])),
                    json.dumps(record.get("script_payload", {})),
                    record["output_dir"],
                    record["video_path"],
                    record.get("thumbnail_path"),
                    float(record.get("duration_seconds", 0.0)),
                    record.get("error_message", ""),
                    now,
                    now,
                ),
            )
        self.log_event(record["id"], "render_complete", "ok", f"Saved {record['topic_slug']}")

    def approve_video(self, video_id: str, unlock_first_video: bool = True) -> dict[str, Any]:
        video = self.get_video(video_id)
        if not video:
            raise KeyError(f"Video not found: {video_id}")
        now = _utc_now()
        with self._connect() as conn:
            new_status = video["status"] if video["status"] in {"scheduled", "uploaded"} else "approved"
            conn.execute(
                """
                UPDATE videos
                SET approved = 1, approved_at = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, new_status, now, video_id),
            )
        if unlock_first_video and not self.is_first_video_approved():
            self.set_state("first_video_approved", "true")
            self.set_state("first_approved_video_id", video_id)
        self.log_event(video_id, "approve_video", "ok", "Approved for publishing")
        return self.get_video(video_id)  # type: ignore[return-value]

    def reject_video(self, video_id: str, reason: str = "") -> dict[str, Any]:
        video = self.get_video(video_id)
        if not video:
            raise KeyError(f"Video not found: {video_id}")
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE videos
                SET approved = 0, status = 'rejected', error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (reason, now, video_id),
            )
        self.log_event(video_id, "reject_video", "ok", reason or "Marked rejected in review")
        return self.get_video(video_id)  # type: ignore[return-value]

    def mark_uploaded(
        self,
        video_id: str,
        youtube_video_id: str,
        youtube_url: str,
        privacy_status: str,
        scheduled_for_utc: str | None = None,
        scheduled_for_ny: str | None = None,
        scheduled_local_date: str | None = None,
        clear_schedule: bool = False,
    ) -> None:
        now = _utc_now()
        status = "scheduled" if (scheduled_for_utc and privacy_status == "private") else "uploaded"
        with self._connect() as conn:
            if clear_schedule:
                conn.execute(
                    """
                    UPDATE videos
                    SET status = ?,
                        youtube_video_id = ?,
                        youtube_url = ?,
                        privacy_status = ?,
                        scheduled_for_utc = NULL,
                        scheduled_for_ny = NULL,
                        scheduled_local_date = NULL,
                        error_message = '',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        youtube_video_id,
                        youtube_url,
                        privacy_status,
                        now,
                        video_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE videos
                    SET status = ?,
                        youtube_video_id = ?,
                        youtube_url = ?,
                        privacy_status = ?,
                        scheduled_for_utc = COALESCE(?, scheduled_for_utc),
                        scheduled_for_ny = COALESCE(?, scheduled_for_ny),
                        scheduled_local_date = COALESCE(?, scheduled_local_date),
                        error_message = '',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        youtube_video_id,
                        youtube_url,
                        privacy_status,
                        scheduled_for_utc,
                        scheduled_for_ny,
                        scheduled_local_date,
                        now,
                        video_id,
                    ),
                )
        self.log_event(
            video_id,
            "youtube_upload",
            "ok",
            f"id={youtube_video_id} privacy={privacy_status} publishAt={scheduled_for_utc or 'immediate'}",
        )

    def mark_failed(self, video_id: str, error_message: str) -> None:
        now = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE videos
                SET status = 'failed', error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (error_message[:1000], now, video_id),
            )
        self.log_event(video_id, "youtube_upload", "error", error_message[:1000])

    def log_event(self, video_id: str | None, action: str, status: str, details: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO upload_logs (video_id, action, status, details, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (video_id, action, status, details, _utc_now()),
            )

    def get_video(self, video_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_videos(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM videos ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def list_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM upload_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_next_approved_pending_upload(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM videos
                WHERE approved = 1
                  AND youtube_video_id IS NULL
                  AND status IN ('approved', 'rendered')
                ORDER BY created_at ASC
                LIMIT 1
                """
            ).fetchone()
            return self._row_to_dict(row) if row else None

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["approved"] = bool(d.get("approved", 0))
        try:
            d["tags"] = json.loads(d.pop("tags_json", "[]"))
        except Exception:
            d["tags"] = []
        try:
            d["script_payload"] = json.loads(d.pop("script_json", "{}"))
        except Exception:
            d["script_payload"] = {}
        return d
