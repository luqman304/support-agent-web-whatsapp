"""Opening hours and free slot arithmetic, the same file as in the voice receptionist project. No input or output here, so it is easy to test."""

from datetime import date, datetime, time, timedelta

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
PARTS = {"morning": (0, 12), "afternoon": (12, 17), "evening": (17, 24), "any": (0, 24)}


def opening(profile: dict, day: date, tz) -> list[tuple[datetime, datetime]]:
    if day.isoformat() in profile.get("closed_dates", []):
        return []
    return [
        tuple(datetime.combine(day, time.fromisoformat(t), tz) for t in span)
        for span in profile["hours"][DAYS[day.weekday()]]
    ]


def is_open(profile: dict, moment: datetime, tz) -> bool:
    local = moment.astimezone(tz)
    return any(a <= local < b for a, b in opening(profile, local.date(), tz))


def overlaps(a_start, a_end, b_start, b_end) -> bool:
    return a_start < b_end and b_start < a_end


def candidates(profile: dict, tz, now: datetime, minutes: int, first_day: date, last_day: date):
    """Every start time the business could offer, before looking at the calendars."""
    rules = profile["booking"]
    earliest = now + timedelta(minutes=rules["minimum_notice_minutes"])
    horizon = now.astimezone(tz).date() + timedelta(days=rules["days_ahead"])
    day = max(first_day, now.astimezone(tz).date())
    while day <= min(last_day, horizon):
        for begin, end in opening(profile, day, tz):
            start = begin
            while start + timedelta(minutes=minutes) <= end:
                if start >= earliest:
                    yield start
                start += timedelta(minutes=rules["slot_step_minutes"])
        day += timedelta(days=1)


def choose(free: list[datetime], wanted: datetime | None, count: int) -> list[datetime]:
    """At most `count` slots: the closest to the wanted time if there is one, otherwise the earliest, spread out."""
    if wanted:
        return sorted(sorted(free, key=lambda s: abs((s - wanted).total_seconds()))[:count])
    spread = []
    for s in free:
        if not spread or s - spread[-1] >= timedelta(minutes=90):
            spread.append(s)
        if len(spread) == count:
            return spread
    return sorted(spread + [s for s in free if s not in spread][: count - len(spread)])


MONTHS = {
    "en": "January February March April May June July August September October November December".split(),
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split(),
}
WEEKDAYS = {
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    "fr": "lundi mardi mercredi jeudi vendredi samedi dimanche".split(),
}


def spoken(moment: datetime, language: str) -> str:
    day, month, hour, minute = moment.day, MONTHS[language][moment.month - 1], moment.hour, moment.minute
    weekday = WEEKDAYS[language][moment.weekday()]
    if language == "fr":
        return (
            f"{weekday} {'1er' if day == 1 else day} {month} à {hour}h{minute:02d}"
            if minute
            else f"{weekday} {'1er' if day == 1 else day} {month} à {hour}h"
        )
    return f"{weekday} {day} {month} at {hour % 12 or 12}{f':{minute:02d}' if minute else ''} {'am' if hour < 12 else 'pm'}"
