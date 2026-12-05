"""FFmpeg 9:16 (1080x1920) Short video renderer with Ken Burns, crossfades, ASS subtitles, and loudnorm."""

from __future__ import annotations

import hashlib
import logging
import subprocess
from pathlib import Path
from typing import Any

from config.settings import Settings
from shorts_automation.voiceover import probe_duration

logger = logging.getLogger("shorts_automation.renderer")

VO_DELAY = 0.45
XFADE = 0.45

MOTIONS = {
    "push_in": ("1.00+0.12*(on/N)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
    "pan_right_left": ("1.06+0.07*(on/N)", "(iw-iw/zoom)*(0.65-0.30*(on/N))", "(ih-ih/zoom)*0.48"),
    "tilt_up": ("1.02+0.10*(on/N)", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*(0.40+0.16*(on/N))"),
    "pull_back": ("1.14-0.12*(on/N)", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*0.42"),
    "pan_left_right": ("1.04+0.09*(on/N)", "(iw-iw/zoom)*(0.35+0.30*(on/N))", "(ih-ih/zoom)*0.50"),
    "calm_pull_back": ("1.11-0.11*(on/N)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
}


def _find_fonts_dir() -> str | None:
    candidates = [
        Path("/data/user/0/ai.antigem/files/usr/share/fonts/TTF"),
        Path("/system/fonts"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class VideoRenderer:
    """Renders final 1080x1920 MP4 YouTube Short using FFmpeg."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def render(
        self,
        script_payload: dict[str, Any],
        vo_metadata: dict[str, Any],
        scene_images: list[dict[str, Any]],
        music_wav: Path,
        ass_path: Path,
        work_dir: Path,
        output_mp4: Path,
    ) -> dict[str, Any]:
        fps = self.settings.video_fps
        w = self.settings.video_width
        h = self.settings.video_height

        vo_total = float(vo_metadata["total_duration"])
        total_duration = round(max(30.5, min(59.0, vo_total + VO_DELAY + 1.0)), 2)

        boundaries = [0.0]
        for sc in vo_metadata["scenes"][:-1]:
            boundaries.append(round(float(sc["global_end"]) + VO_DELAY, 4))
        boundaries.append(total_duration)

        clip_dir = work_dir / "clips"
        clip_dir.mkdir(parents=True, exist_ok=True)
        clip_paths: list[Path] = []
        clip_durations: list[float] = []

        script_scenes = script_payload["scenes"]
        for idx in range(6):
            b_start = boundaries[idx]
            b_end = boundaries[idx + 1]
            base_dur = max(1.5, b_end - b_start)
            dur = base_dur + (XFADE / 2.0 if idx in (0, 5) else XFADE)
            frames = max(1, int(round(dur * fps)))
            exact_dur = frames / fps
            clip_durations.append(exact_dur)

            img_path = Path(scene_images[idx]["path"])
            clip_path = clip_dir / f"clip_{idx + 1:02d}.mp4"
            clip_paths.append(clip_path)

            motion_key = script_scenes[idx].get("camera_motion", "push_in")
            z_raw, x_raw, y_raw = MOTIONS.get(motion_key, MOTIONS["push_in"])
            n_denom = str(max(1, frames - 1))
            z_expr = z_raw.replace("N", n_denom)
            x_expr = x_raw.replace("N", n_denom)
            y_expr = y_raw.replace("N", n_denom)

            vf = (
                f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={w * 2}:{h * 2},setsar=1,"
                f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={w}x{h}:fps={fps},"
                f"format=yuv420p"
            )
            logger.info("Rendering scene clip %d/6 (%.2fs, %d frames)...", idx + 1, exact_dur, frames)
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(img_path),
                    "-vf",
                    vf,
                    "-t",
                    f"{exact_dur:.4f}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    self.settings.ffmpeg_preset,
                    "-crf",
                    "16",
                    "-pix_fmt",
                    "yuv420p",
                    str(clip_path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        vo_wav = Path(work_dir) / "audio" / "voiceover_master.wav"
        output_mp4.parent.mkdir(parents=True, exist_ok=True)

        cmd = ["ffmpeg", "-y"]
        for cp in clip_paths:
            cmd.extend(["-i", str(cp)])
        cmd.extend(["-i", str(vo_wav), "-i", str(music_wav)])

        filter_parts: list[str] = []
        cur_label = "[0:v]"
        cur_len = clip_durations[0]
        for idx in range(1, 6):
            offset = max(0.2, cur_len - XFADE)
            out_label = f"[vx{idx}]"
            filter_parts.append(
                f"{cur_label}[{idx}:v]xfade=transition=fade:duration={XFADE:.4f}:offset={offset:.4f}{out_label}"
            )
            cur_len = offset + clip_durations[idx]
            cur_label = out_label

        ass_escaped = str(ass_path).replace("\\", "\\\\").replace(":", "\\:")
        fonts_dir = _find_fonts_dir()
        ass_filter = (
            f"ass=filename='{ass_escaped}':fontsdir='{fonts_dir}'"
            if fonts_dir
            else f"ass=filename='{ass_escaped}'"
        )
        fade_out_st = max(1.0, total_duration - 0.70)
        filter_parts.append(
            f"{cur_label}vignette=PI/5.5,"
            f"fade=t=in:st=0:d=0.35,"
            f"fade=t=out:st={fade_out_st:.2f}:d=0.70,"
            f"{ass_filter},"
            f"format=yuv420p[vout]"
        )

        delay_ms = int(VO_DELAY * 1000)
        filter_parts.append(
            f"[6:a]highpass=f=75,"
            f"equalizer=f=135:t=q:w=1.2:g=2.5,"
            f"equalizer=f=3200:t=q:w=1.4:g=1.5,"
            f"acompressor=threshold=-18dB:ratio=2.8:attack=8:release=120:makeup=2dB,"
            f"adelay={delay_ms}|{delay_ms},"
            f"apad=whole_dur={total_duration:.3f},"
            f"atrim=0:{total_duration:.3f},"
            f"asplit=2[vo_mix][vo_sc]"
        )
        filter_parts.append(
            f"[7:a]apad=whole_dur={total_duration:.3f},atrim=0:{total_duration:.3f},volume=0.34[mus_trim];"
            f"[mus_trim][vo_sc]sidechaincompress=threshold=0.02:ratio=4.5:attack=15:release=340[mus_duck];"
            f"[vo_mix][mus_duck]amix=inputs=2:duration=first:normalize=0,"
            f"loudnorm=I={self.settings.target_lufs:.1f}:TP=-1.0:LRA=7[aout]"
        )

        cmd.extend(
            [
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-t",
                f"{total_duration:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                self.settings.ffmpeg_preset,
                "-crf",
                str(self.settings.ffmpeg_crf),
                "-profile:v",
                "high",
                "-level:v",
                "4.2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]
        )

        logger.info("Assembling final %dx%d Short -> %s", w, h, output_mp4.name)
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        thumb_path = output_mp4.with_name("thumbnail.jpg")
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                "2.5",
                "-i",
                str(output_mp4),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(thumb_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        final_dur = probe_duration(output_mp4)
        video_hash = _sha256_file(output_mp4)
        return {
            "video_path": str(output_mp4),
            "thumbnail_path": str(thumb_path),
            "duration_seconds": round(final_dur, 3),
            "video_sha256": video_hash,
            "size_bytes": output_mp4.stat().st_size,
        }
