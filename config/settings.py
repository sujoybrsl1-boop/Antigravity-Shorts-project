"""Central configuration loader using environment variables (.env) with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int) -> int:
    if value is None or value.strip() == "":
        return default
    return int(value.strip())


def _as_float(value: str | None, default: float) -> float:
    if value is None or value.strip() == "":
        return default
    return float(value.strip())


def _resolve_path(raw: str, root: Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (root / p).resolve()


@dataclass(frozen=True)
class Settings:
    project_root: Path
    # Safety & publishing locks (Requirement #12)
    auto_publish_enabled: bool
    require_first_video_approval: bool
    first_video_approved_env: bool
    target_privacy_status: str
    test_upload_privacy_status: str

    # Schedule (Requirement #9)
    schedule_timezone: str
    schedule_hour: int
    schedule_minute: int

    # Providers
    script_provider: str
    scene_provider: str
    voice_provider: str
    edge_tts_voice: str
    edge_tts_rate: str
    edge_tts_pitch: str

    # Optional API keys (never hardcoded)
    openai_api_key: str
    openai_model: str
    openai_image_model: str
    openai_tts_voice: str
    gemini_api_key: str
    gemini_model: str
    gemini_imagen_model: str

    # YouTube OAuth 2.0 (Requirement #8)
    youtube_client_secrets_file: Path
    youtube_token_file: Path
    youtube_channel_id: str
    youtube_client_id: str
    youtube_client_secret: str
    youtube_refresh_token: str

    # Video / audio mastering
    video_width: int
    video_height: int
    video_fps: int
    target_duration_min: int
    target_duration_max: int
    target_lufs: float
    ffmpeg_preset: str
    ffmpeg_crf: int
    custom_music_dir: Path

    # Storage & dashboard
    database_path: Path
    output_dir: Path
    log_dir: Path
    dashboard_host: str
    dashboard_port: int


def load_settings(env_file: Path | str | None = None, root: Path | None = None) -> Settings:
    base_root = Path(root).resolve() if root else PROJECT_ROOT
    dotenv_path = Path(env_file) if env_file else (base_root / ".env")
    if dotenv_path.exists():
        load_dotenv(dotenv_path=dotenv_path, override=False)

    return Settings(
        project_root=base_root,
        auto_publish_enabled=_as_bool(os.getenv("AUTO_PUBLISH_ENABLED"), False),
        require_first_video_approval=_as_bool(os.getenv("REQUIRE_FIRST_VIDEO_APPROVAL"), True),
        first_video_approved_env=_as_bool(os.getenv("FIRST_VIDEO_APPROVED"), False),
        target_privacy_status=(os.getenv("TARGET_PRIVACY_STATUS") or "public").strip().lower(),
        test_upload_privacy_status=(os.getenv("TEST_UPLOAD_PRIVACY_STATUS") or "private").strip().lower(),
        schedule_timezone=(os.getenv("SCHEDULE_TIMEZONE") or "America/New_York").strip(),
        schedule_hour=_as_int(os.getenv("SCHEDULE_HOUR"), 21),
        schedule_minute=_as_int(os.getenv("SCHEDULE_MINUTE"), 0),
        script_provider=(os.getenv("SCRIPT_PROVIDER") or "auto").strip().lower(),
        scene_provider=(os.getenv("SCENE_PROVIDER") or "auto").strip().lower(),
        voice_provider=(os.getenv("VOICE_PROVIDER") or "edge").strip().lower(),
        edge_tts_voice=(os.getenv("EDGE_TTS_VOICE") or "en-US-ChristopherNeural").strip(),
        edge_tts_rate=(os.getenv("EDGE_TTS_RATE") or "+2%").strip(),
        edge_tts_pitch=(os.getenv("EDGE_TTS_PITCH") or "-3Hz").strip(),
        openai_api_key=(os.getenv("OPENAI_API_KEY") or "").strip(),
        openai_model=(os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip(),
        openai_image_model=(os.getenv("OPENAI_IMAGE_MODEL") or "gpt-image-1").strip(),
        openai_tts_voice=(os.getenv("OPENAI_TTS_VOICE") or "onyx").strip(),
        gemini_api_key=(os.getenv("GEMINI_API_KEY") or "").strip(),
        gemini_model=(os.getenv("GEMINI_MODEL") or "gemini-2.5-flash").strip(),
        gemini_imagen_model=(os.getenv("GEMINI_IMAGEN_MODEL") or "imagen-3.0-generate-002").strip(),
        youtube_client_secrets_file=_resolve_path(
            os.getenv("YOUTUBE_CLIENT_SECRETS_FILE") or "secrets/client_secrets.json", base_root
        ),
        youtube_token_file=_resolve_path(
            os.getenv("YOUTUBE_TOKEN_FILE") or "secrets/token.json", base_root
        ),
        youtube_channel_id=(os.getenv("YOUTUBE_CHANNEL_ID") or "").strip(),
        youtube_client_id=(os.getenv("YOUTUBE_CLIENT_ID") or "").strip(),
        youtube_client_secret=(os.getenv("YOUTUBE_CLIENT_SECRET") or "").strip(),
        youtube_refresh_token=(os.getenv("YOUTUBE_REFRESH_TOKEN") or "").strip(),
        video_width=_as_int(os.getenv("VIDEO_WIDTH"), 1080),
        video_height=_as_int(os.getenv("VIDEO_HEIGHT"), 1920),
        video_fps=_as_int(os.getenv("VIDEO_FPS"), 30),
        target_duration_min=_as_int(os.getenv("TARGET_DURATION_MIN"), 35),
        target_duration_max=_as_int(os.getenv("TARGET_DURATION_MAX"), 58),
        target_lufs=_as_float(os.getenv("TARGET_LUFS"), -14.0),
        ffmpeg_preset=(os.getenv("FFMPEG_PRESET") or "medium").strip(),
        ffmpeg_crf=_as_int(os.getenv("FFMPEG_CRF"), 18),
        custom_music_dir=_resolve_path(os.getenv("CUSTOM_MUSIC_DIR") or "assets/music", base_root),
        database_path=_resolve_path(os.getenv("DATABASE_PATH") or "data/shorts_automation.db", base_root),
        output_dir=_resolve_path(os.getenv("OUTPUT_DIR") or "output", base_root),
        log_dir=_resolve_path(os.getenv("LOG_DIR") or "logs", base_root),
        dashboard_host=(os.getenv("DASHBOARD_HOST") or "127.0.0.1").strip(),
        dashboard_port=_as_int(os.getenv("DASHBOARD_PORT"), 8787),
    )
