from shorts_automation.seo import SEOGenerator, lint_title
from shorts_automation.subtitles import SubtitleGenerator, fmt_ass, fmt_srt


def test_subtitle_timestamps_and_ass_srt_generation(tmp_path):
    assert fmt_srt(65.432) == "00:01:05,432"
    assert fmt_ass(65.432) == "0:01:05.43"

    vo_meta = {
        "total_duration": 10.0,
        "scenes": [
            {
                "scene": 1,
                "era_tag": "ROANOKE · 1587",
                "text": "In 1590, an English captain returned to Roanoke.",
                "global_start": 0.0,
                "global_end": 4.2,
                "words": [
                    {"text": "In", "global_start": 0.0, "global_end": 0.25},
                    {"text": "1590", "global_start": 0.25, "global_end": 0.85},
                    {"text": "an", "global_start": 0.85, "global_end": 1.05},
                    {"text": "English", "global_start": 1.05, "global_end": 1.55},
                    {"text": "captain", "global_start": 1.55, "global_end": 2.1},
                    {"text": "returned", "global_start": 2.1, "global_end": 2.7},
                    {"text": "to", "global_start": 2.7, "global_end": 2.9},
                    {"text": "Roanoke", "global_start": 2.9, "global_end": 3.8},
                ],
            }
        ],
    }

    gen = SubtitleGenerator()
    res = gen.generate(vo_meta, tmp_path)
    srt_text = (tmp_path / "subtitles.srt").read_text(encoding="utf-8")
    ass_text = (tmp_path / "subtitles.ass").read_text(encoding="utf-8")

    assert res["chunk_count"] >= 2
    assert "1590," in srt_text
    assert "Roanoke." in srt_text
    assert "ROANOKE · 1587" in ass_text
    assert "&H005AD2FF&" in ass_text


def test_seo_metadata_respects_youtube_limits():
    dossier = {
        "slug": "db-cooper-skyjacking-1971",
        "title": "The D.B. Cooper Hijacking",
        "era": "November 24, 1971",
        "location": "Pacific Northwest",
        "hook_angle": "In 1971, a hijacker took $200,000 and jumped into the night.",
        "mystery_question": "Did D.B. Cooper survive the jump?",
        "verified_facts": ["Fact 1", "Fact 2", "Fact 3"],
        "source_urls": ["https://en.wikipedia.org/wiki/D._B._Cooper"],
    }
    vo_meta = {
        "scenes": [
            {"scene": 1, "era_tag": "1971 HIJACKING", "global_start": 0.0},
            {"scene": 2, "era_tag": "RANSOM DROP", "global_start": 6.5},
        ]
    }
    seo = SEOGenerator().generate(dossier, {"scenes": []}, vo_metadata=vo_meta)
    assert len(seo["title"]) <= 100
    assert "#Shorts" in seo["title"]
    assert "#USHistory" in seo["hashtags"]
    assert sum(len(t) + 1 for t in seo["tags"]) <= 470
    assert "0:00" in seo["description"]
    assert lint_title(seo["title"])["score"] >= 80
