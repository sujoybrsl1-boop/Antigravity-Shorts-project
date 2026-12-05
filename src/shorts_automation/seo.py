"""SEO title, description, hashtags, and YouTube tag generator + linter."""

from __future__ import annotations

import re
from typing import Any


VAGUE_CLICKBAIT = {
    "amazing", "incredible", "insane", "crazy", "secret", "unbelievable", "shocking",
}


def lint_title(title: str) -> dict[str, Any]:
    clean = title.strip()
    issues: list[str] = []
    if len(clean) > 100:
        issues.append("Exceeds YouTube 100-char limit")
    elif len(clean) > 60:
        issues.append("Exceeds 60-char desktop search truncation threshold")
    words = re.findall(r"[a-z0-9']+", clean.lower())
    vague_hits = [w for w in words if w in VAGUE_CLICKBAIT]
    if vague_hits:
        issues.append(f"Vague filler word(s): {', '.join(sorted(set(vague_hits)))}")
    if not re.search(r"\d", clean):
        issues.append("Missing concrete year/number")
    score = max(0, min(100, 100 - 16 * len(issues)))
    return {"title": clean, "chars": len(clean), "score": score, "issues": issues}


def _fmt_chapter_ts(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60}:{s % 60:02d}"


class SEOGenerator:
    """Generates search-focused YouTube Shorts titles, descriptions, hashtags, and tags."""

    def generate(
        self,
        dossier: dict[str, Any],
        script_payload: dict[str, Any],
        vo_metadata: dict[str, Any] | None = None,
        vo_delay: float = 0.45,
    ) -> dict[str, Any]:
        topic_title = dossier["title"].strip()
        era = dossier["era"].strip()
        location = dossier["location"].strip()
        year_match = re.search(r"\b(1[4-9]\d{2}|20[0-2]\d)\b", era)
        year_str = year_match.group(1) if year_match else ""

        # Candidate titles tested against length/specificity rules
        candidates = []
        if year_str and year_str not in topic_title:
            candidates.append(f"{topic_title} ({year_str}) #Shorts")
            candidates.append(f"The {year_str} Mystery of {topic_title} #Shorts")
        candidates.append(f"{topic_title}: US History Mystery #Shorts")
        candidates.append(f"{topic_title} #Shorts")

        scored = [lint_title(c) for c in candidates if len(c) <= 98]
        scored.sort(key=lambda item: (-item["score"], item["chars"]))
        best_title = scored[0]["title"] if scored else f"{topic_title[:80]} #Shorts"

        slug_tag = "#" + re.sub(r"[^A-Za-z0-9]", "", topic_title.title())[:28]
        hashtags_list = [
            "#Shorts",
            "#USHistory",
            "#AmericanHistory",
            "#HistoryMystery",
            "#UnsolvedMysteries",
            slug_tag,
        ]
        # Deduplicate preserving order
        hashtags_list = list(dict.fromkeys(h for h in hashtags_list if len(h) > 1))
        hashtags_str = " ".join(hashtags_list)

        chapters_lines = []
        if vo_metadata and vo_metadata.get("scenes"):
            for idx, sc in enumerate(vo_metadata["scenes"]):
                ts = "0:00" if idx == 0 else _fmt_chapter_ts(float(sc["global_start"]) + vo_delay)
                raw_label = str(sc.get("era_tag") or f"Part {idx + 1}")
                label = re.sub(r"\bUs\b", "US", raw_label.title())
                chapters_lines.append(f"{ts} {label}")

        facts_bullets = "\n".join(f"• {f}" for f in dossier.get("verified_facts", [])[:4])
        sources = "\n".join(dossier.get("source_urls", [])[:2])

        desc_parts = [
            f"{dossier.get('hook_angle', topic_title)} Explore the true US history behind {topic_title} ({era}, {location}).",
            "",
            dossier.get("mystery_question", ""),
            "",
            "Key Historical Facts:",
            facts_bullets,
        ]
        if chapters_lines:
            desc_parts.extend(["", "Chapters:", "\n".join(chapters_lines)])
        if sources:
            desc_parts.extend(["", "Historical Reference:", sources])
        desc_parts.extend(["", hashtags_str])
        description = "\n".join(p for p in desc_parts if p is not None).strip()

        raw_tags = [
            topic_title,
            f"{topic_title} history",
            "US history",
            "American history",
            "US history mysteries",
            "unsolved American mysteries",
            "history shorts",
            "YouTube Shorts",
            location,
            era,
        ]
        tags: list[str] = []
        char_budget = 0
        for t in raw_tags:
            t_clean = re.sub(r"\s+", " ", t).strip()
            if not t_clean or t_clean.lower() in {x.lower() for x in tags}:
                continue
            if char_budget + len(t_clean) + 1 > 460:
                break
            tags.append(t_clean)
            char_budget += len(t_clean) + 1

        return {
            "title": best_title,
            "title_lint": scored[0] if scored else lint_title(best_title),
            "description": description,
            "hashtags": hashtags_str,
            "tags": tags,
        }
