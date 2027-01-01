"""The alarm for curated.json: posts newer than its factsCheckedOn that talk about opening hours or prices, and a monthly
reminder to look at the profile's highlights.

The app shows the hours and prices of curated.json, never those of a post, and the club often writes the new numbers only
in the picture. So a person has to compare; this module finds the posts and writes the issue. The content workflow opens,
updates and closes it (job facts-alarm).

Instagram's API does not give highlights at all, and the club changed its prices only there on 2026-09-15: the app showed the
old ones for three months. Nothing can notice that, so the reminder comes by date.
"""
from __future__ import annotations

import datetime
import re
from typing import NamedTuple

from pipeline import transform

# Wider than the announcement patterns: there a wrong hit mislabels a post, here it costs one look, and a missed post
# leaves old prices in the app.
HOURS_TALK = re.compile(
    r"\b(?:графік|режим)\w*\s+робот|\bгодини\s+роботи\b|\bзачинен|\bне\s+працю(?:ємо|ватим)|\bвихідн(?:ий|і)\b"
    r"|\bпрацю(?:ємо|ватимемо)\s+(?:з|від|до)\s+\d|\bскорочен\w*\s+д(?:ень|ні)\b",
    re.IGNORECASE,
)
PRICES_TALK = re.compile(
    r"\bцін(?:а|и|у|ою|ам|ами|ах)?\b|\b(?:абонемент|сертифікат|тренуван|відвідуван)\w*[^.!?]{0,60}\d\s*(?:грн|гривень|₴)",
    re.IGNORECASE,
)


HIGHLIGHTS_EVERY = datetime.timedelta(days=30)


class Pending(NamedTuple):
    published: datetime.datetime
    topics: str
    link: str

    def line(self) -> str:
        """One line of the issue. The link stays last: the workflow reads it from there."""
        return f"- {transform.kyiv_date(self.published).isoformat()}, {self.topics}: {self.link}"


def topics(caption: str | None) -> str:
    """"hours", "prices", "hours and prices" or "" for a caption about neither."""
    caption = caption or ""
    found = []
    if transform.HOURS.search(caption) or HOURS_TALK.search(caption):
        found.append("hours")
    if transform.PRICES.search(caption) or PRICES_TALK.search(caption):
        found.append("prices")
    return " and ".join(found)


def checked_until(value) -> datetime.datetime | None:
    """factsCheckedOn as a moment, None when it is neither of its two forms. A day means its first minute in Kyiv, so posts
    of that day are still listed: one of them may be later than the check. The time from the issue (2026-12-30T08:15:00Z)
    is the time of the newest listed post: it silences the listed posts at once and never one that came after them."""
    from zoneinfo import ZoneInfo

    day = transform.iso_date(value)
    if day:
        return datetime.datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(transform.KYIV))
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


def pending(items: list[dict], checked: datetime.datetime) -> list[Pending]:
    """Newest first. Hiding a post does not make its facts wrong, so hidden posts are listed too."""
    found = []
    for item in items:
        published = transform.parse_instagram_time(item["timestamp"])
        about = topics(item.get("caption"))
        if about and published > checked:
            found.append(Pending(published, about, item["permalink"]))
    return sorted(found, reverse=True)


def highlights_due(highlights: dict | None, now: datetime.datetime) -> list[str]:
    """One line per highlight once their last comparison is HIGHLIGHTS_EVERY old, in the form of Pending.line: the day is the
    day they became due, so the line stays the same and the issue does not change with every run. None (not set) is no reminder;
    anything else that cannot be read is a ValueError, because a typing mistake would turn the reminder off unnoticed."""
    if highlights is None:
        return []
    checked = checked_until(highlights.get("checkedOn")) if isinstance(highlights, dict) else None
    links = highlights.get("links") if checked else None
    if checked is None or checked > now or not isinstance(links, list) or not all(isinstance(link, str) for link in links):
        raise ValueError('highlights needs "checkedOn", a past day like 2026-12-30, and "links", a list of addresses')
    if now < checked + HIGHLIGHTS_EVERY:
        return []
    due = transform.kyiv_date(checked + HIGHLIGHTS_EVERY).isoformat()
    return [f"- {due}, highlight not compared for a month: {link}" for link in links]


def highlights_body(lines: list[str]) -> str:
    return "\n".join([
        "The club also publishes prices and hours in the highlights of its profile. Instagram does not give them to this "
        "workflow, so a person has to look once a month. They open in a browser, the first picture without signing in.",
        "",
        *lines,
        "",
        "**How to silence this:** correct `curated.json` if something differs, and set `highlights.checkedOn` to the day of the "
        "comparison.",
    ])


def issue_body(posts: list[Pending], checked_on: str) -> str:
    """Links and dates only, no captions: they name people, and an @handle in an issue would notify a stranger."""
    return "\n".join([
        f"These Instagram posts are newer than `factsCheckedOn` in `curated.json` (`{checked_on}`) and talk about "
        "opening hours or prices. The app shows what `curated.json` says, so it may now show old facts.",
        "",
        *(post.line() for post in posts),
        "",
        "**What to compare** (the numbers are often only in the picture):",
        "",
        "- hours: `hours.weekly`, and `hours.exceptions` for holidays and single days",
        "- prices: `prices`, and `pricesValidFrom` for the first day of a new price list",
        "",
        "**How to silence this:** correct `curated.json` if something differs, and set `factsCheckedOn` to "
        f"`{transform.iso_utc(posts[0].published)}`, the time of the newest post above, so that any later post is still "
        "noticed. When nothing else is listed here, the next run of the content workflow closes this issue. Closing it by hand is not enough: the next run "
        "opens a new one.",
    ])
