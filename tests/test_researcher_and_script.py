from unittest.mock import patch

from config.settings import load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.researcher import TopicResearcher, US_HISTORY_SEED_TOPICS
from shorts_automation.scriptwriter import ScriptWriter, score_hook


def test_researcher_skips_used_topics_and_handles_offline(tmp_path):
    settings = load_settings(root=tmp_path)
    db = AutomationDB(tmp_path / "res.db")
    researcher = TopicResearcher(settings, db)

    first_slug = US_HISTORY_SEED_TOPICS[0].slug
    db.record_topic(first_slug, "Used", "1587", "NC", "https://example.com", {})

    with (
        patch.object(researcher, "_fetch_wikipedia_summary", return_value={}),
        patch.object(researcher, "_fetch_wikipedia_media", return_value=[]),
        patch.object(researcher, "_fetch_loc_images", return_value=[]),
    ):
        dossier = researcher.research_next_topic()

    assert dossier["slug"] == US_HISTORY_SEED_TOPICS[1].slug
    assert dossier["slug"] != first_slug
    assert len(dossier["verified_facts"]) >= 4


def test_scriptwriter_generates_six_scenes_in_30_to_60s_range(tmp_path):
    settings = load_settings(root=tmp_path)
    db = AutomationDB(tmp_path / "scr.db")
    researcher = TopicResearcher(settings, db)
    writer = ScriptWriter(settings)

    with (
        patch.object(researcher, "_fetch_wikipedia_summary", return_value={}),
        patch.object(researcher, "_fetch_wikipedia_media", return_value=[]),
        patch.object(researcher, "_fetch_loc_images", return_value=[]),
    ):
        dossier = researcher.research_next_topic()

    payload = writer.generate_script(dossier)
    assert len(payload["scenes"]) == 6
    assert 30.0 <= payload["estimated_duration_seconds"] <= 60.0
    assert len(payload["script_sha256"]) == 64
    for scene in payload["scenes"]:
        assert scene["narration"]
        assert scene["image_prompt"]
        assert scene["era_tag"]

    assert score_hook(payload["scenes"][0]["narration"])["score"] >= 55
