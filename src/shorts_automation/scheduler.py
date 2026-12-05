"""DST-aware America/New_York 9:00 PM scheduling utilities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class _EasternFallbackTz(tzinfo):
    """Pure-Python US Eastern timezone implementing 2007+ federal DST rules."""

    EST = timedelta(hours=-5)
    EDT = timedelta(hours=-4)
    ONE_HOUR = timedelta(hours=1)

    @staticmethod
    def _nth_sunday(year: int, month: int, n: int) -> date:
        first_day = date(year, month, 1)
        # weekday(): Monday=0 .. Sunday=6
        days_until_sunday = (6 - first_day.weekday()) % 7
        first_sunday = first_day + timedelta(days=days_until_sunday)
        return first_sunday + timedelta(weeks=n - 1)

    @classmethod
    def _dst_bounds(cls, year: int) -> tuple[datetime, datetime]:
        start_date = cls._nth_sunday(year, 3, 2)  # 2nd Sunday of March
        end_date = cls._nth_sunday(year, 11, 1)   # 1st Sunday of November
        return (
            datetime(start_date.year, start_date.month, start_date.day, 2, 0, 0),
            datetime(end_date.year, end_date.month, end_date.day, 2, 0, 0),
        )

    def utcoffset(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return self.EST
        return self.EST + self.dst(dt)

    def dst(self, dt: datetime | None) -> timedelta:
        if dt is None:
            return timedelta(0)
        naive = dt.replace(tzinfo=None)
        dst_start, dst_end = self._dst_bounds(naive.year)
        # During the spring-forward gap [02:00, 03:00), treat >= 02:00 as EDT.
        # During the fall-back fold [01:00, 02:00), dt.fold==0 is EDT and fold==1 is EST.
        if naive < dst_start:
            return timedelta(0)
        if naive >= dst_end:
            return timedelta(0)
        if naive >= dst_end - self.ONE_HOUR and dt.fold == 1:
            return timedelta(0)
        return self.ONE_HOUR

    def tzname(self, dt: datetime | None) -> str:
        return "EDT" if self.dst(dt) != timedelta(0) else "EST"

    def fromutc(self, dt: datetime) -> datetime:
        if dt.tzinfo is not self:
            raise ValueError("dt.tzinfo is not self")
        naive_utc = dt.replace(tzinfo=None)
        # Check standard-time year first
        est_local = naive_utc + self.EST
        dst_start, dst_end = self._dst_bounds(est_local.year)
        # Transition instants in UTC:
        # Spring forward happens at 02:00 EST -> 07:00 UTC
        # Fall back happens at 02:00 EDT -> 06:00 UTC
        spring_utc = dst_start - self.EST
        fall_utc = dst_end - self.EDT
        if spring_utc <= naive_utc < fall_utc:
            edt_local = naive_utc + self.EDT
            is_fold = 1 if (dst_end - self.ONE_HOUR) <= edt_local < dst_end else 0
            return edt_local.replace(tzinfo=self, fold=is_fold)
        # Outside EDT; if within [01:00, 02:00) right after fall_utc, mark fold=1
        is_fold = 1 if (dst_end - self.ONE_HOUR) <= est_local < dst_end else 0
        return est_local.replace(tzinfo=self, fold=is_fold)


EASTERN_FALLBACK_TZ = _EasternFallbackTz()


def get_timezone(tz_name: str = "America/New_York") -> tzinfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name == "America/New_York":
            return EASTERN_FALLBACK_TZ
        raise


@dataclass(frozen=True)
class ScheduleSlot:
    local_dt: datetime
    utc_dt: datetime
    timezone_name: str
    tz_abbr: str
    is_dst: bool
    publish_at_iso: str
    local_date_str: str


def build_local_slot(
    target_date: date,
    hour: int = 21,
    minute: int = 0,
    tz_name: str = "America/New_York",
) -> ScheduleSlot:
    tz = get_timezone(tz_name)
    local_dt = datetime(target_date.year, target_date.month, target_date.day, hour, minute, 0, tzinfo=tz, fold=0)
    utc_dt = local_dt.astimezone(timezone.utc)
    dst_delta = local_dt.dst() or timedelta(0)
    abbr = local_dt.tzname() or ("EDT" if dst_delta != timedelta(0) else "EST")
    return ScheduleSlot(
        local_dt=local_dt,
        utc_dt=utc_dt,
        timezone_name=tz_name,
        tz_abbr=abbr,
        is_dst=dst_delta != timedelta(0),
        publish_at_iso=utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        local_date_str=target_date.isoformat(),
    )


def next_publish_slot(
    reference_utc: datetime | None = None,
    hour: int = 21,
    minute: int = 0,
    tz_name: str = "America/New_York",
    taken_local_dates: set[str] | None = None,
    min_lead_minutes: int = 15,
) -> ScheduleSlot:
    """Return the next open 9:00 PM America/New_York slot accounting for DST."""
    ref_utc = reference_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)

    tz = get_timezone(tz_name)
    local_now = ref_utc.astimezone(tz)
    taken = taken_local_dates or set()

    for day_offset in range(0, 365):
        candidate_date = local_now.date() + timedelta(days=day_offset)
        if candidate_date.isoformat() in taken:
            continue
        slot = build_local_slot(candidate_date, hour=hour, minute=minute, tz_name=tz_name)
        if slot.utc_dt >= ref_utc + timedelta(minutes=min_lead_minutes):
            return slot

    raise RuntimeError("Could not find an available publish slot within 365 days.")


def is_publish_window_now(
    reference_utc: datetime | None = None,
    hour: int = 21,
    minute: int = 0,
    tz_name: str = "America/New_York",
    tolerance_minutes: int = 40,
) -> bool:
    """Check whether current wall-clock time in America/New_York matches target publish window."""
    ref_utc = reference_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    tz = get_timezone(tz_name)
    local_now = ref_utc.astimezone(tz)
    target_today = datetime(
        local_now.year, local_now.month, local_now.day, hour, minute, 0, tzinfo=tz, fold=0
    )
    diff_seconds = abs((local_now - target_today).total_seconds())
    return diff_seconds <= tolerance_minutes * 60
