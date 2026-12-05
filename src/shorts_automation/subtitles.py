"""Synchronized SRT and styled ASS subtitle generator with active-word highlighting."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("shorts_automation.subtitles")


def fmt_srt(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h = ms // 3_600_000
    ms %= 3_600_000
    m = ms // 60_000
    ms %= 60_000
    s = ms // 1_000
    ms %= 1_000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def fmt_ass(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h = cs // 360_000
    cs %= 360_000
    m = cs // 6_000
    cs %= 6_000
    s = cs // 100
    cs %= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _attach_punctuation(words: list[dict[str, Any]], sentence: str, vo_delay: float) -> list[dict[str, Any]]:
    raw_parts = sentence.split()
    out: list[dict[str, Any]] = []
    p_idx = 0
    for w in words:
        tok_words = str(w["text"]).split()
        rendered_pieces: list[str] = []
        for tw in tok_words:
            clean_tw = re.sub(r"[^a-z0-9]", "", tw.lower())
            matched = tw
            scan_idx = p_idx
            while scan_idx < len(raw_parts):
                cand = raw_parts[scan_idx]
                clean_cand = re.sub(r"[^a-z0-9]", "", cand.lower())
                scan_idx += 1
                if clean_cand == clean_tw or (clean_tw and (clean_tw in clean_cand or clean_cand in clean_tw)):
                    matched = cand
                    p_idx = scan_idx
                    break
            rendered_pieces.append(matched)
        out.append(
            {
                "text": " ".join(rendered_pieces),
                "start": float(w["global_start"]) + vo_delay,
                "end": float(w["global_end"]) + vo_delay,
            }
        )
    return out


def _chunk_words(word_list: list[dict[str, Any]], max_words: int = 3, max_chars: int = 22) -> list[list[dict[str, Any]]]:
    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in word_list:
        cur_txt = " ".join(x["text"] for x in cur)
        cand_txt = (cur_txt + " " + w["text"]).strip()
        if cur and (len(cur) >= max_words or len(cand_txt) > max_chars):
            chunks.append(cur)
            cur = [w]
        else:
            cur.append(w)
            if re.search(r"[,.?!—]$", w["text"]):
                chunks.append(cur)
                cur = []
    if cur:
        chunks.append(cur)

    merged: list[list[dict[str, Any]]] = []
    for ch in chunks:
        if (
            merged
            and len(ch) == 1
            and not re.search(r"[.?!]$", merged[-1][-1]["text"])
            and len(" ".join(x["text"] for x in merged[-1] + ch)) <= 26
        ):
            merged[-1].extend(ch)
        else:
            merged.append(ch)
    return merged


def _detect_font_name() -> str:
    candidates = [
        ("DejaVu Sans", Path("/data/user/0/ai.antigem/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf")),
        ("Droid Sans", Path("/system/fonts/DroidSans-Bold.ttf")),
        ("DejaVu Sans", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        ("Liberation Sans", Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")),
    ]
    for name, p in candidates:
        if p.exists():
            return name
    return "Sans"


class SubtitleGenerator:
    """Produces synchronized SRT + styled 1080x1920 ASS subtitles from VO metadata."""

    def generate(
        self,
        vo_metadata: dict[str, Any],
        out_dir: Path,
        vo_delay: float = 0.45,
        width: int = 1080,
        height: int = 1920,
    ) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        all_chunks: list[list[dict[str, Any]]] = []
        scene_ranges: list[tuple[int, float, float, str]] = []

        for scene in vo_metadata["scenes"]:
            st = float(scene["global_start"]) + vo_delay
            en = float(scene["global_end"]) + vo_delay
            scene_ranges.append((int(scene["scene"]), st, en, str(scene.get("era_tag", ""))))
            enriched = _attach_punctuation(scene["words"], scene["text"], vo_delay)
            all_chunks.extend(_chunk_words(enriched, max_words=3, max_chars=22))

        for i in range(len(all_chunks) - 1):
            cur_end = all_chunks[i][-1]["end"]
            nxt_start = all_chunks[i + 1][0]["start"]
            if 0 < nxt_start - cur_end < 0.16:
                all_chunks[i][-1]["end"] = nxt_start

        srt_path = out_dir / "subtitles.srt"
        srt_lines: list[str] = []
        for idx, ch in enumerate(all_chunks, start=1):
            t0 = ch[0]["start"]
            t1 = ch[-1]["end"]
            txt = " ".join(w["text"] for w in ch)
            srt_lines.append(f"{idx}\n{fmt_srt(t0)} --> {fmt_srt(t1)}\n{txt}\n\n")
        srt_path.write_text("".join(srt_lines), encoding="utf-8")

        font_name = _detect_font_name()
        ass_path = out_dir / "subtitles.ass"
        header = (
            "[Script Info]\n"
            "ScriptType: v4.00+\n"
            f"PlayResX: {width}\n"
            f"PlayResY: {height}\n"
            "WrapStyle: 2\n"
            "ScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: MainCaption,{font_name},68,&H00FFFFFF,&H005AD2FF,&H00080D14,&H88000000,-1,0,0,0,100,100,0.4,0,1,5.0,2.5,2,95,95,350,1\n"
            f"Style: TopTag,{font_name},34,&H006AD4FF,&H00FFFFFF,&H00000000,&H90081018,-1,0,0,0,100,100,2.0,0,3,14,0,8,90,90,210,1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        )
        events: list[str] = [header]

        for _, st, en, label in scene_ranges:
            if label:
                t_in = max(0.20, st + 0.15)
                t_out = max(t_in + 1.2, en - 0.15)
                safe_label = label.replace("{", "(").replace("}", ")")
                events.append(
                    f"Dialogue: 1,{fmt_ass(t_in)},{fmt_ass(t_out)},TopTag,,0,0,0,,{{\\fad(200,200)}}{safe_label}\n"
                )

        for ch in all_chunks:
            chunk_start = ch[0]["start"]
            chunk_end = ch[-1]["end"]
            for active_idx in range(len(ch)):
                w_start = chunk_start if active_idx == 0 else ch[active_idx]["start"]
                w_end = chunk_end if active_idx == len(ch) - 1 else ch[active_idx + 1]["start"]
                if w_end <= w_start:
                    w_end = ch[active_idx]["end"]
                parts = []
                for j, w in enumerate(ch):
                    clean_word = w["text"].replace("{", "(").replace("}", ")")
                    if j == active_idx:
                        parts.append(f"{{\\c&H005AD2FF&}}{clean_word}{{\\c&H00FFFFFF&}}")
                    else:
                        parts.append(clean_word)
                events.append(
                    f"Dialogue: 0,{fmt_ass(w_start)},{fmt_ass(w_end)},MainCaption,,0,0,0,,{' '.join(parts)}\n"
                )

        ass_path.write_text("".join(events), encoding="utf-8")
        logger.info("Generated %d subtitle chunks -> %s & %s", len(all_chunks), srt_path.name, ass_path.name)
        return {
            "srt_path": str(srt_path),
            "ass_path": str(ass_path),
            "chunk_count": len(all_chunks),
            "font_name": font_name,
        }
