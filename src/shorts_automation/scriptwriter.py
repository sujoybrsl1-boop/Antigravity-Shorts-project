"""Original American English script generator (30-60s) with 6 cinematic scene prompts."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import requests

from config.settings import Settings

logger = logging.getLogger("shorts_automation.scriptwriter")

VAGUE_WORDS = {
    "amazing", "incredible", "insane", "crazy", "huge", "massive", "secret",
    "unbelievable", "mindblowing", "revolutionary",
}
FILLER_WORDS = {
    "basically", "literally", "guys", "hey", "welcome", "today", "subscribe", "channel",
}


@dataclass(frozen=True)
class SceneBeat:
    scene_number: int
    narration: str
    era_tag: str
    image_prompt: str
    camera_motion: str


def score_hook(hook_text: str) -> dict[str, Any]:
    """Score a YouTube Short opening line across specificity, stakes, curiosity, and brevity."""
    tokens = re.findall(r"[a-z0-9'%$.]+", hook_text.lower())
    if not tokens:
        return {"score": 0, "band": "WEAK"}

    nums = len(re.findall(r"\b\d[\d,.]*%?\b", hook_text))
    vague = sum(1 for t in tokens if t in VAGUE_WORDS)
    filler = sum(1 for t in tokens if t in FILLER_WORDS)
    proper = sum(1 for w in hook_text.split()[1:] if w[:1].isupper())
    specificity = max(0, min(100, 38 + nums * 22 + min(18, proper * 6) - vague * 16 - filler * 8))

    stakes_hits = len(
        re.findall(
            r"\b(vanish|vanished|missing|gone|lost|died|dead|never|hijacked|stole|seized|burst|trapped|unsolved)\b",
            hook_text,
            re.I,
        )
    )
    stakes = max(0, min(100, 28 + stakes_hits * 24 + (14 if nums else 0)))

    curiosity_hits = len(
        re.findall(r"\b(why|how|what|who|until|before|yet|without|nobody|still|secret)\b", hook_text, re.I)
    )
    curiosity = max(0, min(100, 30 + curiosity_hits * 18 + (16 if hook_text.strip().endswith("?") else 0)))

    wc = len(tokens)
    if 10 <= wc <= 25:
        brevity = 100
    elif wc < 10:
        brevity = max(35, 100 - (10 - wc) * 10)
    else:
        brevity = max(20, 100 - (wc - 25) * 6)

    parts = {
        "specificity": specificity,
        "stakes": stakes,
        "curiosity": curiosity,
        "brevity": brevity,
    }
    vals = list(parts.values())
    verdict = round(0.6 * (sum(vals) / len(vals)) + 0.4 * min(vals))
    band = "STRONG" if verdict >= 72 else ("WORKABLE" if verdict >= 55 else "WEAK")
    return {"score": verdict, "band": band, "parts": parts}


class ScriptWriter:
    """Generates fact-grounded 6-scene US History & Mysteries Shorts scripts (30-60s)."""

    CAMERA_MOTIONS = (
        "push_in",
        "pan_right_left",
        "tilt_up",
        "pull_back",
        "pan_left_right",
        "calm_pull_back",
    )

    def __init__(self, settings: Settings, timeout: float = 30.0) -> None:
        self.settings = settings
        self.timeout = timeout

    def generate_script(self, dossier: dict[str, Any]) -> dict[str, Any]:
        provider = self.settings.script_provider
        payload: dict[str, Any] | None = None

        if provider in {"auto", "openai"} and self.settings.openai_api_key:
            payload = self._generate_with_openai(dossier)
        if payload is None and provider in {"auto", "gemini"} and self.settings.gemini_api_key:
            payload = self._generate_with_gemini(dossier)
        if payload is None:
            payload = self._generate_deterministic(dossier)

        return self._validate_and_finalize(payload, dossier)

    def _build_llm_prompt(self, dossier: dict[str, Any]) -> str:
        facts = "\n".join(f"- {f}" for f in dossier.get("verified_facts", []))
        return (
            "Write a gripping, fact-checked 40 to 50 second YouTube Short script in natural American English "
            "about this United States history mystery.\n"
            f"Topic: {dossier['title']} ({dossier['era']}, {dossier['location']})\n"
            f"Hook angle: {dossier.get('hook_angle', '')}\n"
            f"Core mystery: {dossier.get('mystery_question', '')}\n"
            f"Verified facts:\n{facts}\n\n"
            "Requirements:\n"
            "1. Exactly 6 scenes totaling 95 to 125 spoken words (~40-50 seconds at 150 wpm).\n"
            "2. Scene 1 must be a concrete, high-retention hook with specific year/place/stakes (no 'Hey guys' or 'Subscribe').\n"
            "3. Scene 6 delivers the verified takeaway and leaves the lingering historical mystery.\n"
            "4. For each scene provide: scene_number (1..6), narration (15-24 words), era_tag (short uppercase 2-5 word documentary label), "
            "and image_prompt (vertical 9:16 photorealistic historical documentary frame, dramatic chiaroscuro lighting, no text or watermarks).\n"
            "Return ONLY valid JSON with key 'scenes' (array of 6 objects) and 'provider'."
        )

    def _generate_with_openai(self, dossier: dict[str, Any]) -> dict[str, Any] | None:
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.settings.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.settings.openai_model,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.65,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are an American historical documentary writer for vertical YouTube Shorts.",
                        },
                        {"role": "user", "content": self._build_llm_prompt(dossier)},
                    ],
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            data["provider"] = f"openai:{self.settings.openai_model}"
            return data
        except Exception as exc:
            logger.warning("OpenAI script generation failed, falling back: %s", exc)
            return None

    def _generate_with_gemini(self, dossier: dict[str, Any]) -> dict[str, Any] | None:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent?key={self.settings.gemini_api_key}"
        )
        try:
            resp = requests.post(
                url,
                json={
                    "contents": [{"parts": [{"text": self._build_llm_prompt(dossier)}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.65,
                    },
                },
                timeout=self.timeout,
            )
            resp.raise_for_status()
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text)
            data["provider"] = f"gemini:{self.settings.gemini_model}"
            return data
        except Exception as exc:
            logger.warning("Gemini script generation failed, falling back: %s", exc)
            return None

    def _generate_deterministic(self, dossier: dict[str, Any]) -> dict[str, Any]:
        facts = list(dossier.get("verified_facts") or [])
        while len(facts) < 4:
            facts.append(dossier.get("summary") or f"Historians still examine records from {dossier['era']}.")

        title = dossier["title"]
        era = dossier["era"]
        loc = dossier["location"]
        hook = dossier.get("hook_angle") or f"In {era}, a baffling mystery unfolded in {loc}."
        mystery = dossier.get("mystery_question") or f"What really happened during {title}?"

        beat_texts = [
            hook,
            facts[0],
            facts[1],
            facts[2],
            facts[3],
            f"{facts[4] if len(facts) > 4 else ''} {mystery}".strip(),
        ]
        # Trim overlong beats cleanly to stay inside 30-60s (~95-130 words)
        trimmed_beats = [self._trim_sentence_words(b, max_words=23) for b in beat_texts]

        visual_angles = [
            f"Dramatic opening establishing shot of {loc} during {era}, moody twilight fog, volumetric light beams",
            f"Historical documentary close-up depicting {facts[0]}, period-authentic American textures and dramatic shadows",
            f"Atmospheric mid-shot illustrating {facts[1]}, chiaroscuro lantern and moonlight contrast",
            f"Tense investigative archival scene showing clues behind {facts[2]}, 35mm documentary cinema feel",
            f"Sweeping historical perspective of {loc} as investigators search for answers, {facts[3]}",
            f"Haunting closing documentary frame of {title}, warm amber highlights against deep midnight blue shadows",
        ]
        era_tags = [
            f"US MYSTERY · {era.upper()}",
            loc.upper(),
            "ARCHIVAL RECORD",
            "THE CLUE",
            "HISTORICAL INQUIRY",
            "UNSOLVED HISTORY",
        ]

        scenes = []
        for idx in range(6):
            scenes.append(
                {
                    "scene_number": idx + 1,
                    "narration": trimmed_beats[idx],
                    "era_tag": era_tags[idx][:38],
                    "image_prompt": (
                        f"Vertical 9:16 photorealistic American historical documentary frame. "
                        f"{visual_angles[idx]}. Centered focal subject in middle third, dark open foreground "
                        f"at bottom for subtitles, 35mm film grain, no text, no watermarks."
                    ),
                }
            )
        return {"provider": "deterministic_fact_grounded", "scenes": scenes}

    @staticmethod
    def _trim_sentence_words(text: str, max_words: int = 23) -> str:
        clean = " ".join(text.split())
        words = clean.split()
        if len(words) <= max_words:
            return clean
        # Keep whole clauses where possible
        candidate = " ".join(words[:max_words]).rstrip(",;:")
        if not candidate.endswith((".", "?", "!")):
            candidate += "."
        return candidate

    def _validate_and_finalize(self, payload: dict[str, Any], dossier: dict[str, Any]) -> dict[str, Any]:
        raw_scenes = payload.get("scenes") or []
        if len(raw_scenes) != 6:
            logger.warning("Expected 6 scenes, got %d; regenerating deterministic fallback.", len(raw_scenes))
            payload = self._generate_deterministic(dossier)
            raw_scenes = payload["scenes"]

        scenes: list[dict[str, Any]] = []
        for idx, raw in enumerate(raw_scenes):
            narration = " ".join(str(raw.get("narration", "")).split())
            if not narration:
                narration = f"Records from {dossier['era']} leave this chapter of {dossier['title']} unresolved."
            scenes.append(
                {
                    "scene_number": idx + 1,
                    "narration": narration,
                    "era_tag": str(raw.get("era_tag") or dossier["era"]).upper()[:42],
                    "image_prompt": str(
                        raw.get("image_prompt")
                        or f"Vertical 9:16 photorealistic American historical documentary scene for {dossier['title']}, no text."
                    ),
                    "camera_motion": self.CAMERA_MOTIONS[idx % len(self.CAMERA_MOTIONS)],
                }
            )

        full_script = " ".join(s["narration"] for s in scenes)
        word_count = len(re.findall(r"\b[\w']+\b", full_script))
        estimated_seconds = round((word_count / 150.0) * 60.0, 2)

        # Ensure spoken word count sits comfortably in 30-60s range (~78-145 words)
        if word_count > 142:
            for s in scenes:
                s["narration"] = self._trim_sentence_words(s["narration"], max_words=21)
            full_script = " ".join(s["narration"] for s in scenes)
            word_count = len(re.findall(r"\b[\w']+\b", full_script))
            estimated_seconds = round((word_count / 150.0) * 60.0, 2)

        normalized = re.sub(r"\s+", " ", full_script.strip().lower())
        script_sha256 = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        hook_eval = score_hook(scenes[0]["narration"])

        return {
            "provider": payload.get("provider", "deterministic_fact_grounded"),
            "topic_slug": dossier["slug"],
            "topic_title": dossier["title"],
            "era": dossier["era"],
            "location": dossier["location"],
            "full_script": full_script,
            "word_count": word_count,
            "estimated_duration_seconds": estimated_seconds,
            "hook_score": hook_eval,
            "script_sha256": script_sha256,
            "scenes": scenes,
        }
