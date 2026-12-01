"""Analysis periods, quarter-hours and reference periods.

Timestamps are labelled at the END of the interval they cover: a 15-minute record stamped 01:15 covers
01:00-01:15, and a 5-minute record stamped 01:05 covers 01:00-01:05. A 30-minute analysis period ending
at T is therefore made of the two quarter-hour records stamped T-15 and T, and the Q2 detector window is
the twelve 5-minute records stamped T-55 ... T.

Melbourne's UTC offset is a whole number of hours (+10 or +11), so flooring to 30 minutes in UTC gives
the same boundaries as flooring in local time.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .vic_calendar import exclusion_reason, school_day_class

UTC = timezone.utc


def tz_name(rules: dict) -> str:
    """The region's local time zone. Data are stored in UTC; inputs, slots, weekdays, holidays and display
    use local time, and queries convert to UTC (as the chatbot does from its Region tag)."""
    zones = rules.get("region_timezones", {})
    if rules["region"] in zones:
        return zones[rules["region"]]
    if rules.get("timezone"):
        return rules["timezone"]
    raise ValueError(f"No time zone configured for region {rules['region']} (rules region_timezones).")


def zone(rules: dict) -> ZoneInfo:
    return ZoneInfo(tz_name(rules))


def to_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Timestamps must carry a timezone.")
    return value.astimezone(UTC)


def floor_to(value: datetime, minutes: int) -> datetime:
    value = to_utc(value)
    step = minutes * 60
    seconds = int(value.timestamp())
    return datetime.fromtimestamp(seconds - seconds % step, UTC)


@dataclass(frozen=True)
class Period:
    """One analysis period, (start, end] in UTC, with its local slot."""
    start: datetime
    end: datetime
    tz: str = "Australia/Melbourne"

    @property
    def local_start(self) -> datetime:
        return self.start.astimezone(ZoneInfo(self.tz))

    @property
    def local_end(self) -> datetime:
        return self.end.astimezone(ZoneInfo(self.tz))

    @property
    def day(self) -> date:
        """Local date of the period (its start), e.g. 23:30-24:00 belongs to the earlier day."""
        return self.local_start.date()

    @property
    def weekday(self) -> int:
        return self.day.weekday()

    @property
    def slot(self) -> str:
        """Local clock time of the period start, e.g. '17:30'; the same slot on another day is comparable."""
        return self.local_start.strftime("%H:%M")

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    @property
    def key(self) -> str:
        return self.end.strftime("%Y-%m-%dT%H:%M:%SZ")

    def label(self) -> str:
        a, b = self.local_start, self.local_end
        return f"{a.strftime('%a %d %b %Y')} {a.strftime('%H:%M')}-{b.strftime('%H:%M')} ({self.tz})"

    def interval_ends(self, step_minutes: int, window_minutes: int | None = None) -> list[datetime]:
        """Record stamps (interval ends) covering the window that ends with this period."""
        window = window_minutes or self.minutes
        count = window // step_minutes
        return [self.end - timedelta(minutes=step_minutes * i) for i in reversed(range(count))]

    def to_dict(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "local": self.label(),
                "end_local": self.local_end.strftime("%Y-%m-%dT%H:%M"),
                "slot": self.slot, "weekday": self.local_start.strftime("%A"), "key": self.key}


def latest_period(rules: dict, now: datetime | None = None) -> Period:
    """The latest completed period, allowing for the configured data latency."""
    now = to_utc(now or datetime.now(UTC)) - timedelta(minutes=rules.get("data_latency_minutes", 0))
    minutes = rules["period_minutes"]
    end = floor_to(now, minutes)
    return Period(end - timedelta(minutes=minutes), end, tz_name(rules))


def period_ending(end: datetime | str, rules: dict) -> Period:
    """The period that ends at a given time; the time must fall on a period boundary."""
    tz = zone(rules)
    if isinstance(end, str):
        end = datetime.fromisoformat(end.replace("Z", "+00:00"))
    if end.tzinfo is None:
        end = end.replace(tzinfo=tz)
    end = to_utc(end)
    minutes = rules["period_minutes"]
    if floor_to(end, minutes) != end:
        raise ValueError(f"A period must end on a {minutes}-minute boundary (got {end.astimezone(tz):%H:%M}).")
    return Period(end - timedelta(minutes=minutes), end, tz_name(rules))


def period_at(day: date, slot: str, rules: dict) -> Period:
    """The period that starts at local clock time `slot` (HH:MM) on `day`."""
    tz = zone(rules)
    start = datetime.combine(day, time.fromisoformat(slot)).replace(tzinfo=tz)
    start = to_utc(start)
    return Period(start, start + timedelta(minutes=rules["period_minutes"]), tz_name(rules))


def reference_periods(period: Period, rules: dict, candidates: bool = False) -> tuple[list[Period], dict[str, str]]:
    """Same weekday and slot in each of the previous N weeks, without the excluded days.

    Returns (periods, {date: reason} skipped), most recent first. Two switches in rules.history, both off by default
    (the methodology as written, decision of 3 Nov 2026):
    - school_holidays "match": a school-term weekday is compared only with term days and a school-holiday weekday only
      with school-holiday days; the other days are skipped ("include", the default, keeps every day).
    - extend_beyond_weeks: a skipped week is replaced by an earlier one, up to max_lookback_weeks back. With
      candidates=True every usable week up to that limit is returned, so that the baseline can also replace a week
      whose data are missing (baseline.build keeps the N most recent weeks with a value, per series).
    """
    history = rules["history"]
    weeks, extend = history["weeks"], history.get("extend_beyond_weeks", False)
    limit = max(weeks, history.get("max_lookback_weeks", weeks)) if extend else weeks
    own = school_day_class(period.day) if history.get("school_holidays", "include") == "match" else None
    used, skipped = [], {}
    for k in range(1, limit + 1):
        if len(used) >= weeks and not candidates:
            break
        day = period.day - timedelta(days=7 * k)
        reason = exclusion_reason(day, history.get("exclude", {}))
        if not reason and own:
            other = school_day_class(day)
            if other and other != own:
                reason = f"{other} (the analysis day is a {'school-holiday' if own == 'school holidays' else 'term'} day)"
        if reason:
            skipped[day.isoformat()] = reason
        else:
            used.append(period_at(day, period.slot, rules))
    return used, skipped


def reference_span(period: Period, rules: dict) -> str:
    """"Tuesdays 10:00-10:30, 8 weeks 2026-09-15 to 2026-11-03 (7 used; left out: 2026-11-03 Melbourne Cup)": the
    reference weeks with their dates and the days left out, grouped by reason (shortened 1 Dec 2026)."""
    history = rules["history"]
    weeks = history["weeks"]
    used, skipped = reference_periods(period, rules)
    a, b = period.local_start, period.local_end
    head = f"{a.strftime('%A')}s {a.strftime('%H:%M')}-{b.strftime('%H:%M')}"
    notes = []
    if history.get("extend_beyond_weeks", False):
        first = used[-1].day if used else period.day - timedelta(days=7 * weeks)
        text = f"{head}, {weeks} most recent usable weeks {first.isoformat()} to {(period.day - timedelta(days=7)).isoformat()}"
        notes.append(f"{len(used)} found; a left-out or missing week is replaced by an earlier one, up to "
                     f"{history.get('max_lookback_weeks', weeks)} weeks back")
    else:
        first = period.day - timedelta(days=7 * weeks)
        text = f"{head}, {weeks} weeks {first.isoformat()} to {(period.day - timedelta(days=7)).isoformat()}"
        notes.append(f"{len(used)} used")
    if history.get("school_holidays", "include") == "match" and school_day_class(period.day):
        notes.append(f"{school_day_class(period.day)} days only")
    if skipped:
        by_reason: dict[str, list[str]] = {}
        for d, why in skipped.items():
            short = why.replace("public holiday: ", "").split(" (")[0]
            by_reason.setdefault(short, []).append(d)
        notes.append("left out: " + "; ".join(f"{', '.join(sorted(ds))} {why}" for why, ds in by_reason.items()))
    return text + " (" + "; ".join(notes) + ")"


def reference_text(period: Period, rules: dict) -> str:
    """The reference period in words, with the usual value, normal range and minimum from the rules."""
    history, pct = rules["history"], rules["percentiles"]
    word = "median" if rules.get("reference_value", "median") == "median" else "mean"
    return (f"Reference: {reference_span(period, rules)}. Usual = {word}; normal range = "
            f"{pct['low'] * 100:.0f}th-{pct['high'] * 100:.0f}th percentile; {history['min_observations']} weeks needed.")
