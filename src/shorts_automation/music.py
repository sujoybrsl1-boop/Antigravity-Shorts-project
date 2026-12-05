"""Original copyright-free cinematic background score generator (or custom track loader)."""

from __future__ import annotations

import hashlib
import logging
import math
import random
import struct
import subprocess
import wave
from pathlib import Path

from config.settings import Settings

logger = logging.getLogger("shorts_automation.music")

SAMPLE_RATE = 48000


def _midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


class MusicGenerator:
    """Generates an original dark-Americana / mystery underscore or mixes a custom track."""

    # 80 BPM -> 3.0s per 4/4 bar
    BAR_SEC = 3.0
    BAR_CHORDS = [
        ([38, 45], [50, 53, 57, 62]),  # Dm
        ([34, 41], [46, 53, 57, 62]),  # Bbmaj7
        ([43, 50], [50, 55, 58, 62]),  # Gm9
        ([45, 52], [52, 57, 62, 64]),  # Asus4
        ([38, 45], [50, 53, 57, 62]),  # Dm
        ([34, 41], [46, 53, 58, 62]),  # Bb
        ([36, 43], [48, 55, 60, 64]),  # C
        ([45, 52], [52, 57, 61, 64]),  # A
    ]

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def generate(self, duration: float, audio_dir: Path, seed_key: str = "us-history") -> Path:
        audio_dir.mkdir(parents=True, exist_ok=True)
        out_wav = audio_dir / "music_master.wav"

        custom_track = self._find_custom_track(seed_key)
        if custom_track is not None:
            self._prepare_custom_track(custom_track, out_wav, duration)
            logger.info("Prepared custom music track %s -> %s", custom_track.name, out_wav.name)
            return out_wav

        self._synthesize_cinematic_score(out_wav, duration, seed_key)
        logger.info("Synthesized original %.2fs cinematic score -> %s", duration, out_wav.name)
        return out_wav

    def _find_custom_track(self, seed_key: str) -> Path | None:
        music_dir = self.settings.custom_music_dir
        if not music_dir.exists():
            return None
        tracks = sorted(
            [p for p in music_dir.iterdir() if p.suffix.lower() in {".wav", ".mp3", ".m4a", ".flac"}]
        )
        if not tracks:
            return None
        idx = int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest(), 16) % len(tracks)
        return tracks[idx]

    @staticmethod
    def _prepare_custom_track(src: Path, dst: Path, duration: float) -> None:
        fade_start = max(0.5, duration - 2.0)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-stream_loop",
                "-1",
                "-i",
                str(src),
                "-t",
                f"{duration:.3f}",
                "-af",
                f"afade=t=in:st=0:d=0.6,afade=t=out:st={fade_start:.3f}:d=2.0",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(dst),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _synthesize_cinematic_score(self, out_wav: Path, duration: float, seed_key: str) -> None:
        num_samples = max(SAMPLE_RATE, int(round(duration * SAMPLE_RATE)))
        left = [0.0] * num_samples
        right = [0.0] * num_samples

        seed_int = int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:8], 16)
        rng = random.Random(seed_int)
        num_bars = max(1, int(math.ceil(duration / self.BAR_SEC)))

        # 1. Warm layered stereo minor strings/pad + sub-bass
        for bar_idx in range(num_bars):
            bass_notes, pad_notes = self.BAR_CHORDS[bar_idx % len(self.BAR_CHORDS)]
            t0 = bar_idx * self.BAR_SEC
            t1 = min(duration, (bar_idx + 1) * self.BAR_SEC)
            pad_tail = 0.55 if bar_idx < num_bars - 1 else 0.0
            start_s = max(0, int((t0 - 0.25) * SAMPLE_RATE))
            end_s = min(num_samples, int((t1 + pad_tail) * SAMPLE_RATE))

            pad_voices = []
            for n_idx, midi in enumerate(pad_notes):
                freq = _midi_to_hz(midi)
                pan = -0.35 if n_idx % 2 == 0 else 0.35
                pad_voices.append((2.0 * math.pi * freq * 0.9985, pan - 0.12))
                pad_voices.append((2.0 * math.pi * freq * 1.0015, pan + 0.12))
            bass_omegas = [2.0 * math.pi * _midi_to_hz(m) for m in bass_notes]
            phase = rng.uniform(0.0, 6.28)

            for i in range(start_s, end_s):
                t = i / SAMPLE_RATE
                if t < t0 + 0.35:
                    env = max(0.0, (t - (t0 - 0.25)) / 0.60)
                elif t > t1 - 0.15:
                    if bar_idx == num_bars - 1:
                        env = max(0.0, (duration - t) / 2.0) if t > duration - 2.0 else 1.0
                    else:
                        env = max(0.0, (t1 + pad_tail - t) / (pad_tail + 0.15))
                else:
                    env = 1.0
                env = env * env * (3.0 - 2.0 * env)
                lfo = 0.84 + 0.16 * math.sin(1.0 * t + phase)

                pad_l = 0.0
                pad_r = 0.0
                for omega, pan in pad_voices:
                    sig = math.sin(omega * t) + 0.24 * math.sin(2.0 * omega * t)
                    gl = 0.5 * (1.0 - pan)
                    gr = 0.5 * (1.0 + pan)
                    pad_l += sig * gl
                    pad_r += sig * gr
                pad_l *= 0.042 * env * lfo
                pad_r *= 0.042 * env * lfo

                bass = (0.14 * math.sin(bass_omegas[0] * t) + 0.06 * math.sin(bass_omegas[1] * t)) * env
                left[i] += pad_l + bass
                right[i] += pad_r + bass

        # 2. Sparse haunting celesta / muted-piano motif every 1.5s
        motif_midis = [69, 65, 64, 62, 69, 65, 60, 67, 65, 62, 74, 70, 69, 67]
        beat_t = 0.75
        m_idx = 0
        while beat_t < duration - 1.5:
            midi = motif_midis[m_idx % len(motif_midis)]
            freq = _midi_to_hz(midi)
            omega = 2.0 * math.pi * freq
            pan = -0.22 if m_idx % 2 == 0 else 0.22
            gl = 0.5 * (1.0 - pan)
            gr = 0.5 * (1.0 + pan)
            start_s = int(beat_t * SAMPLE_RATE)
            dur_s = min(num_samples - start_s, int(1.9 * SAMPLE_RATE))
            for k in range(dur_s):
                dt = k / SAMPLE_RATE
                env = math.exp(-dt * 2.5) * min(1.0, dt / 0.012)
                tone = (math.sin(omega * dt) + 0.22 * math.sin(2.0 * omega * dt)) * 0.095 * env
                idx_s = start_s + k
                left[idx_s] += tone * gl
                right[idx_s] += tone * gr
            beat_t += 1.5
            m_idx += 1

        # 3. Subtle cinematic documentary pulse hits every 6 seconds
        hit_t = 0.05
        while hit_t < duration - 2.5:
            start_s = int(hit_t * SAMPLE_RATE)
            dur_s = min(num_samples - start_s, int(1.6 * SAMPLE_RATE))
            for k in range(dur_s):
                dt = k / SAMPLE_RATE
                f = 78.0 * math.exp(-dt * 5.0) + 36.0
                env = math.exp(-dt * 3.2) * min(1.0, dt / 0.008)
                boom = math.sin(2.0 * math.pi * f * dt) * 0.20 * env
                left[start_s + k] += boom
                right[start_s + k] += boom
            hit_t += 6.0

        # Normalize softly and write raw PCM WAV
        peak = max(max(abs(x) for x in left), max(abs(x) for x in right), 1e-6)
        scale = 0.78 / peak
        raw_wav = out_wav.with_name("music_raw.wav")
        with wave.open(str(raw_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            buf = bytearray(num_samples * 4)
            for i in range(num_samples):
                li = max(-32767, min(32767, int(left[i] * scale * 32767)))
                ri = max(-32767, min(32767, int(right[i] * scale * 32767)))
                struct.pack_into("<hh", buf, i * 4, li, ri)
            wf.writeframes(buf)

        fade_start = max(0.5, duration - 2.0)
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(raw_wav),
                "-af",
                f"lowpass=f=4800,afade=t=in:st=0:d=0.45,afade=t=out:st={fade_start:.3f}:d=2.0",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(out_wav),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        raw_wav.unlink(missing_ok=True)
