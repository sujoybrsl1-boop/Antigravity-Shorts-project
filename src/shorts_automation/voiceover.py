"""Male American AI voice narration synthesis with word-level boundary timestamps."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

import edge_tts
import requests

from config.settings import Settings

logger = logging.getLogger("shorts_automation.voiceover")


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


class VoiceoverGenerator:
    """Generates male American English narration (edge-tts or OpenAI TTS) with word timestamps."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def synthesize(self, scenes: list[dict[str, Any]], audio_dir: Path) -> dict[str, Any]:
        audio_dir.mkdir(parents=True, exist_ok=True)
        if self.settings.voice_provider == "openai" and self.settings.openai_api_key:
            try:
                return self._synthesize_openai(scenes, audio_dir)
            except Exception as exc:
                logger.warning("OpenAI TTS failed, falling back to Edge-TTS: %s", exc)

        return asyncio.run(self._synthesize_edge_async(scenes, audio_dir))

    async def _synthesize_edge_async(self, scenes: list[dict[str, Any]], audio_dir: Path) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        global_offset = 0.0
        concat_file = audio_dir / "vo_concat.txt"

        concat_lines: list[str] = []
        for idx, scene in enumerate(scenes, start=1):
            text = scene["narration"]
            raw_mp3 = audio_dir / f"vo_raw_{idx:02d}.mp3"
            trim_wav = audio_dir / f"vo_scene_{idx:02d}.wav"

            comm = edge_tts.Communicate(
                text,
                voice=self.settings.edge_tts_voice,
                rate=self.settings.edge_tts_rate,
                pitch=self.settings.edge_tts_pitch,
                boundary="WordBoundary",
            )
            words: list[dict[str, Any]] = []
            with open(raw_mp3, "wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        words.append(
                            {
                                "text": chunk["text"],
                                "start": chunk["offset"] / 1e7,
                                "end": (chunk["offset"] + chunk["duration"]) / 1e7,
                            }
                        )

            raw_dur = probe_duration(raw_mp3)
            if words:
                lead_trim = max(0.0, words[0]["start"] - 0.06)
                tail_pad = 0.42 if idx == len(scenes) else 0.22
                end_cut = min(raw_dur, words[-1]["end"] + tail_pad)
            else:
                lead_trim = 0.0
                end_cut = raw_dur
                words = self._estimate_word_timings(text, raw_dur)

            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_mp3),
                    "-ss",
                    f"{lead_trim:.4f}",
                    "-to",
                    f"{end_cut:.4f}",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(trim_wav),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            trim_dur = probe_duration(trim_wav)
            shifted_words = []
            for w in words:
                ws = max(0.0, w["start"] - lead_trim)
                we = max(ws + 0.05, w["end"] - lead_trim)
                shifted_words.append(
                    {
                        "text": w["text"],
                        "start": round(ws, 4),
                        "end": round(we, 4),
                        "global_start": round(global_offset + ws, 4),
                        "global_end": round(global_offset + we, 4),
                    }
                )

            results.append(
                {
                    "scene": idx,
                    "era_tag": scene.get("era_tag", ""),
                    "text": text,
                    "wav": str(trim_wav),
                    "duration": round(trim_dur, 4),
                    "global_start": round(global_offset, 4),
                    "global_end": round(global_offset + trim_dur, 4),
                    "words": shifted_words,
                }
            )
            global_offset += trim_dur
            safe_path = str(trim_wav).replace("'", "'\\''")
            concat_lines.append(f"file '{safe_path}'\n")

        concat_file.write_text("".join(concat_lines), encoding="utf-8")
        master_wav = audio_dir / "voiceover_master.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(master_wav),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        total_dur = probe_duration(master_wav)
        metadata = {
            "provider": "edge-tts",
            "voice": self.settings.edge_tts_voice,
            "total_duration": round(total_dur, 4),
            "scenes": results,
        }
        meta_path = audio_dir / "vo_metadata.json"
        meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        logger.info("Voiceover synthesized: %s (%.2fs)", self.settings.edge_tts_voice, total_dur)
        return metadata

    def _synthesize_openai(self, scenes: list[dict[str, Any]], audio_dir: Path) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        global_offset = 0.0
        concat_file = audio_dir / "vo_concat.txt"
        concat_lines: list[str] = []

        for idx, scene in enumerate(scenes, start=1):
            text = scene["narration"]
            raw_mp3 = audio_dir / f"vo_raw_{idx:02d}.mp3"
            trim_wav = audio_dir / f"vo_scene_{idx:02d}.wav"

            resp = requests.post(
                "https://api.openai.com/v1/audio/speech",
                headers={
                    "Authorization": f"Bearer {self.settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "gpt-4o-mini-tts",
                    "voice": self.settings.openai_tts_voice,
                    "input": text,
                    "response_format": "mp3",
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            raw_mp3.write_bytes(resp.content)

            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_mp3),
                    "-af",
                    "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(trim_wav),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            trim_dur = probe_duration(trim_wav)
            words = self._estimate_word_timings(text, trim_dur)
            for w in words:
                w["global_start"] = round(global_offset + w["start"], 4)
                w["global_end"] = round(global_offset + w["end"], 4)

            results.append(
                {
                    "scene": idx,
                    "era_tag": scene.get("era_tag", ""),
                    "text": text,
                    "wav": str(trim_wav),
                    "duration": round(trim_dur, 4),
                    "global_start": round(global_offset, 4),
                    "global_end": round(global_offset + trim_dur, 4),
                    "words": words,
                }
            )
            global_offset += trim_dur
            safe_path = str(trim_wav).replace("'", "'\\''")
            concat_lines.append(f"file '{safe_path}'\n")

        concat_file.write_text("".join(concat_lines), encoding="utf-8")
        master_wav = audio_dir / "voiceover_master.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(master_wav),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        total_dur = probe_duration(master_wav)
        metadata = {
            "provider": "openai-tts",
            "voice": self.settings.openai_tts_voice,
            "total_duration": round(total_dur, 4),
            "scenes": results,
        }
        (audio_dir / "vo_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        return metadata

    @staticmethod
    def _estimate_word_timings(text: str, duration: float) -> list[dict[str, Any]]:
        tokens = re.findall(r"\S+", text)
        if not tokens:
            return []
        weights = [max(2, len(re.sub(r"[^A-Za-z0-9]", "", t))) for t in tokens]
        total_w = float(sum(weights))
        usable = max(0.3, duration - 0.12)
        t = 0.04
        out = []
        for tok, w in zip(tokens, weights):
            span = usable * (w / total_w)
            out.append(
                {
                    "text": re.sub(r"^[^\w]+|[^\w]+$", "", tok) or tok,
                    "start": round(t, 4),
                    "end": round(t + span, 4),
                }
            )
            t += span
        return out
