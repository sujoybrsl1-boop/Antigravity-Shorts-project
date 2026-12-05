from datetime import date, datetime, timezone

from shorts_automation.scheduler import (
    EASTERN_FALLBACK_TZ,
    build_local_slot,
    is_publish_window_now,
    next_publish_slot,
)


def test_dst_spring_forward_transitions_cleanly():
    # 2026-03-07 is EST (-05:00 -> 02:00 UTC next day); 2026-03-08 is EDT (-04:00 -> 01:00 UTC next day)
    est_slot = build_local_slot(date(2026, 3, 7), hour=21, minute=0)
    edt_slot = build_local_slot(date(2026, 3, 8), hour=21, minute=0)

    assert est_slot.is_dst is False
    assert est_slot.tz_abbr == "EST"
    assert est_slot.publish_at_iso == "2026-03-08T02:00:00Z"

    assert edt_slot.is_dst is True
    assert edt_slot.tz_abbr == "EDT"
    assert edt_slot.publish_at_iso == "2026-03-09T01:00:00Z"


def test_dst_fall_back_transitions_cleanly():
    # 2026-10-31 is EDT (-04:00 -> 01:00 UTC next day); 2026-11-01 is EST (-05:00 -> 02:00 UTC next day)
    edt_slot = build_local_slot(date(2026, 10, 31), hour=21, minute=0)
    est_slot = build_local_slot(date(2026, 11, 1), hour=21, minute=0)

    assert edt_slot.is_dst is True
    assert edt_slot.publish_at_iso == "2026-11-01T01:00:00Z"

    assert est_slot.is_dst is False
    assert est_slot.publish_at_iso == "2026-11-02T02:00:00Z"


def test_fallback_tz_matches_iana_dst_rules():
    dt_summer = datetime(2026, 7, 4, 21, 0, tzinfo=EASTERN_FALLBACK_TZ).astimezone(timezone.utc)
    dt_winter = datetime(2026, 1, 15, 21, 0, tzinfo=EASTERN_FALLBACK_TZ).astimezone(timezone.utc)
    assert dt_summer.strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-07-05T01:00:00Z"
    assert dt_winter.strftime("%Y-%m-%dT%H:%M:%SZ") == "2026-01-16T02:00:00Z"


def test_next_publish_slot_skips_taken_dates_and_past_window():
    # 2026-07-10 20:55 EDT = 2026-07-11 00:55 UTC (< 15 min before 21:00 EDT -> skips July 10)
    ref_utc = datetime(2026, 7, 11, 0, 55, tzinfo=timezone.utc)
    slot = next_publish_slot(
        reference_utc=ref_utc,
        taken_local_dates={"2026-07-11"},
    )
    assert slot.local_date_str == "2026-07-12"
    assert slot.publish_at_iso == "2026-07-13T01:00:00Z"


def test_is_publish_window_now_distinguishes_est_vs_edt():
    # 01:00 UTC in July is 21:00 EDT (in window); 02:00 UTC in July is 22:00 EDT (out of 40m window)
    assert is_publish_window_now(datetime(2026, 7, 15, 1, 5, tzinfo=timezone.utc)) is True
    assert is_publish_window_now(datetime(2026, 7, 15, 2, 5, tzinfo=timezone.utc)) is False
    # 02:00 UTC in December is 21:00 EST (in window); 01:00 UTC in December is 20:00 EST (out of window)
    assert is_publish_window_now(datetime(2026, 12, 15, 2, 5, tzinfo=timezone.utc)) is True
    assert is_publish_window_now(datetime(2026, 12, 15, 1, 5, tzinfo=timezone.utc)) is False


def test_2320_utc_cron_schedules_9pm_et_for_edt_and_est():
    # Summer EDT (UTC-4): 23:24 UTC = 19:24 EDT -> 21:00 EDT same day (01:00Z next UTC day)
    edt_run = next_publish_slot(reference_utc=datetime(2026, 7, 15, 23, 24, tzinfo=timezone.utc))
    assert edt_run.local_date_str == "2026-07-15"
    assert edt_run.is_dst is True
    assert edt_run.tz_abbr == "EDT"
    assert edt_run.publish_at_iso == "2026-07-16T01:00:00Z"

    # Winter EST (UTC-5): 23:24 UTC = 18:24 EST -> 21:00 EST same day (02:00Z next UTC day)
    est_run = next_publish_slot(reference_utc=datetime(2026, 12, 15, 23, 24, tzinfo=timezone.utc))
    assert est_run.local_date_str == "2026-12-15"
    assert est_run.is_dst is False
    assert est_run.tz_abbr == "EST"
    assert est_run.publish_at_iso == "2026-12-16T02:00:00Z"

    # DST transition days at 23:24 UTC
    spring_day = next_publish_slot(reference_utc=datetime(2026, 3, 8, 23, 24, tzinfo=timezone.utc))
    assert spring_day.publish_at_iso == "2026-03-09T01:00:00Z"
    fall_day = next_publish_slot(reference_utc=datetime(2026, 11, 1, 23, 24, tzinfo=timezone.utc))
    assert fall_day.publish_at_iso == "2026-11-02T02:00:00Z"
