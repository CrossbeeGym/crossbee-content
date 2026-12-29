"""The alarm for curated.json: posts newer than its factsCheckedOn date that talk about opening hours or prices.

The app shows the hours and prices of curated.json, never those of a post, and the club often writes the new numbers only
in the picture. So a person has to compare; this module finds the posts and writes the issue. The content workflow opens,
updates and closes it (job facts-alarm).
"""
from __future__ import annotations

import datetime
import re
from typing import NamedTuple

from pipeline import transform

# Wider than the announcement patterns: there a wrong hit mislabels a post, here it costs one look, and a missed post
# leaves old prices in the app.
HOURS_TALK = re.compile(
    r"\b(?:графік|режим)\w*\s+робот|\bзачинен|\bне\s+працю(?:ємо|ватим)|\bвихідн(?:ий|і)\s+д(?:ень|ні)\b|\bгодини\s+роботи\b",
    re.IGNORECASE,
)
PRICES_TALK = re.compile(
    r"\bцін(?:а|и|у|ою|ам|ами|ах)?\s+(?:на|за)\b|\b(?:абонемент|сертифікат|тренуван|відвідуван)\w*[^.!?]{0,60}\d\s*(?:грн|гривень|₴)",
    re.IGNORECASE,
)


class Pending(NamedTuple):
    published: datetime.date
    topics: str
    link: str

    def line(self) -> str:
        """One line of the issue. The link stays last: the workflow reads it from there."""
        return f"- {self.published.isoformat()}, {self.topics}: {self.link}"


def topics(caption: str | None) -> str:
    """"hours", "prices", "hours and prices" or "" for a caption about neither."""
    caption = caption or ""
    found = []
    if transform.HOURS.search(caption) or HOURS_TALK.search(caption):
        found.append("hours")
    if transform.PRICES.search(caption) or PRICES_TALK.search(caption):
        found.append("prices")
    return " and ".join(found)


def pending(items: list[dict], checked_on: datetime.date) -> list[Pending]:
    """Newest first. A post of the day itself counts as compared, and hiding a post does not make its facts wrong, so
    hidden posts are listed too."""
    found = []
    for item in items:
        published = transform.kyiv_date(transform.parse_instagram_time(item["timestamp"]))
        about = topics(item.get("caption"))
        if about and published > checked_on:
            found.append(Pending(published, about, item["permalink"]))
    return sorted(found, reverse=True)


def issue_body(posts: list[Pending], checked_on: datetime.date) -> str:
    """Links and dates only, no captions: they name people, and an @handle in an issue would notify a stranger."""
    return "\n".join([
        f"These Instagram posts are newer than `factsCheckedOn` in `curated.json` ({checked_on.isoformat()}) and talk about "
        "opening hours or prices. The app shows what `curated.json` says, so it may now show old facts.",
        "",
        *(post.line() for post in posts),
        "",
        "**What to compare** (the numbers are often only in the picture):",
        "",
        "- hours: `hours.weekly`, and `hours.exceptions` for holidays and single days",
        "- prices: `prices`, and `pricesValidFrom` for the first day of a new price list",
        "",
        "**How to silence this:** correct `curated.json` if something differs, and set `factsCheckedOn` to the date of the "
        f"newest post above (`{posts[0].published.isoformat()}`) or later. The next run of the content workflow closes this "
        "issue. Closing it by hand is not enough: the next run opens a new one.",
    ])
