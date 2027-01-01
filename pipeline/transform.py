"""curated.json + Instagram Graph API responses → snapshot v1 (crossbee-pass docs/content/snapshot-v1.schema.json)."""
from __future__ import annotations

import datetime
import re
from typing import Callable, Optional, Tuple

from pipeline.images import Hosted
from pipeline.report import warn

KYIV = "Europe/Kyiv"
MAX_POSTS = 30
# On top of MAX_POSTS, so that busy coaches never push the club's own posts out of the snapshot.
MAX_JOINT_POSTS = 20
NOTICE_MAX_CHARS = 200
NOTICE_SEVERITY_FROM_INSTAGRAM = "warning"
KIND_PRIORITY = ("wod", "schedule", "event", "achievement", "announcement")

TAG = re.compile(r"#crossbee_(notice|wod|schedule|event|achievement|announcement)(?![\w])", re.IGNORECASE)
# The club congratulates its athletes in almost every second post and never tags them, so an untagged caption is an
# achievement when it both praises and names a competition or a result. One alone is not enough: "вітаємо" also greets,
# "місце" is also "a place" (only "2 місце" or "перше місце" counts). Birthdays and invitations are out whatever they name.
PRAISE = re.compile(r"\b(?:вітаємо|вітання|пишаємо(?:ся|сь))\b", re.IGNORECASE)
RESULT = re.compile(
    r"[🥇🥈🥉🏆🏅]"
    r"|\b(?:\d+(?:\s*[-–—]\s*(?:е|ше|ге|тє|те))?|[IІ]{1,3}|перше|друге|третє|першим|другим|третім)\s*[-–—]?\s*місце(?:м)?\b"
    r"|\b(?:чемпіонат|змаган|турнір|марафон|забіг|трейл|рекорд|норматив|перегон)\w*"
    r"|\b(?:кубок|кубк[уаио]\w*|гонок|гон(?:к[аиуо]|ц[іи])\w*)\b|\b\d{2,}\s*(?:км|кілометр\w*)\b",
    re.IGNORECASE,
)
NOT_A_RESULT = re.compile(r"\bзапрош\w*|\bреєстрац\w*|\bдн(?:ем|я)\s+народження\b", re.IGNORECASE)
# Announcements are never tagged either: changed hours, prices, offers, events and fundraisers. Every pattern asks for a
# whole phrase, because the single words are everyday ones ("щільний графік роботи", "не працює", "цінності", "запрошуємо
# до перегляду"). A missed announcement is ordinary news; a wrong one hides among the important ones, so when in doubt: news.
TIME_OF_DAY = r"\d{1,2}[:.]\d{2}(?!\d)"
HOURS = re.compile(
    r"\b(?:графік|режим)\w*\s+робот\w+\s+(?:залу|спортзалу|клубу|рецепції)\b"
    r"|\bзмін[аиуі]\w*\s+(?:[ву]\s+)?графік[ауиі]\w*"
    r"|\b(?:святков|скорочен)\w*\s+(?:дні\s*)?(?:[-–—:]\s*)?(?:особливий\s+)?графік"
    rf"|\bпрацю(?:ємо|є|ватиме|ватимемо)\s+(?:(?:з|від|до)\s+)?{TIME_OF_DAY}"
    r"|\b(?:зал|спортзал|клуб)\b[^.!?,\n]{0,30}\b(?:не\s+працю(?:є|ватиме)|зачинен\w*|закрито|буде\s+закрит\w+)\b",
    re.IGNORECASE,
)
PRICES = re.compile(
    r"\b(?:нов|оновлен)\w*\s+цін(?:а|и|у|ою|ами|ам|ах)?\b|\bзмін[аиуі]\w*\s+цін\b"
    r"|\b(?:ціни|вартість)\s+(?:(?:на|за)\s+)?(?:\w+\s+)?(?:абонемент|тренуван|відвідуван)\w*",
    re.IGNORECASE,
)
OFFER = re.compile(
    r"\b(?:особлив|спеціальн|акційн|святков|чудов|вигідн)\w*\s+пропозиці[яюїй]\w*|\bпропозиція\s+(?:діє|дійсна|діятиме)\b"
    r"|\bзнижк\w+\s+(?:на|для)\s+(?:\w+\s+){0,2}(?:абонемент|сертифікат|тренуван|відвідува|клієнт|студент|військов)\w*"
    r"|\bзнижк\w+\s+(?:до\s+)?[-–—]?\s*\d|\d\s*%\s+знижк|\bакція\s+(?:діє|триває)\b",
    re.IGNORECASE,
)
# Only what a donor needs: the jar's link or a 16-digit card number. The thanks afterwards ("дякуємо, збір закрито") have none.
FUNDRAISER = re.compile(
    r"\bsend\.monobank\.ua/jar/|\bпосиланн\w+\s+на\s+банку\b|(?<!\d)[45]\d{3}(?:[ \u00a0]?\d{4}){3}(?!\d)", re.IGNORECASE)
REGISTRATION = re.compile(
    r"\bреєстрація\s+(?:за\s+посиланням|на\s+рецепції|[ву]\s+(?:дірект|директ|direct)|відкрита|триває|до\s+\d)"
    r"|\b(?:відкрито|відкриваємо|триває|розпочато)\s+реєстраці[яю]\b",
    re.IGNORECASE,
)
# An event needs a day still to come: "2 травня відбувся чемпіонат" is a report.
EVENT = re.compile(r"\b(?:запрошуємо|відбудеться|відбудуться|проведемо)\b", re.IGNORECASE)
EVENT_HORIZON = datetime.timedelta(days=92)
MONTHS = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада",
          "грудня")
CALENDAR_DAY = re.compile(
    rf"(?<![\d.:])(\d{{1,2}})(?:\s+({'|'.join(MONTHS)})\b|\.(0[1-9]|1[0-2])(?!\d))(?:[\s.](20\d{{2}})\b)?", re.IGNORECASE)
# The one fixed form: [31.12–02.01] or [31.12] (en dash; a hyphen or em dash is accepted too).
MARKER = re.compile(r"\[\s*(\d{1,2})\.(\d{1,2})\s*(?:[-–—]\s*(\d{1,2})\.(\d{1,2})\s*)?\]")
# Instagram handles: ASCII letters, digits, "_" and "."; up to 30, never ending with "." (so a sentence dot or "…" after
# a 30-character handle stays outside it). Not after a letter or digit of any script (str \w is Unicode: e-mail
# addresses, "дякуємо@…"), and not cut out of a longer run (that would name a different account). Mirrors the app's
# Captions.mentionPattern (crossbee-pass toolkit/content model/Captions.kt): change both together.
MENTION = re.compile(r"(?<![\w.@])@([A-Za-z0-9._]{0,29}[A-Za-z0-9_])(?!\.*[A-Za-z0-9_])")
STORY_LIFETIME = datetime.timedelta(hours=24)
# Bio cross-check only (never the source): "Пн–Пт 08:00–22:00", "Сб 11:00-18:00", "Нд вихідний", "Sat 10.00–16.00".
DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
DAY_WORDS = {w: i for i, words in enumerate((("пн", "mon"), ("вт", "tue"), ("ср", "wed"), ("чт", "thu"), ("пт", "fri"),
                                             ("сб", "sat"), ("нд", "sun"))) for w in words}
_DAY = r"(пн|вт|ср|чт|пт|сб|нд|mon|tue|wed|thu|fri|sat|sun)"
BIO_HOURS = re.compile(
    r"(?<!\w)" + _DAY + r"\.?(?:\s*[-–—]\s*" + _DAY + r"\.?)?\s*:?\s*"
    r"(?:(\d{1,2})[:.](\d{2})\s*[-–—]\s*(\d{1,2})[:.](\d{2})|(вихідн\w*|closed))",
    re.IGNORECASE,
)
BIO_PHONE = re.compile(r"\+?\d[\d\s()-]{7,}\d")

Host = Callable[[str, str], Optional[Hosted]]
Marker = Tuple[datetime.date, datetime.date, Tuple[int, int]]
PLACEHOLDER_PHONE = "+380000000000"
PLACEHOLDER_WORDS = ("заглушка", "placeholder")


class CuratedError(ValueError):
    """curated.json breaks a rule the schema cannot express; the message names the entry."""


def kyiv_date(moment: datetime.datetime) -> datetime.date:
    from zoneinfo import ZoneInfo

    return moment.astimezone(ZoneInfo(KYIV)).date()


def parse_instagram_time(value: str) -> datetime.datetime:
    # Graph API timestamps look like 2026-12-21T05:30:00+0000 (no colon in the offset).
    return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")


def iso_utc(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_date(value) -> datetime.date | None:
    """YYYY-MM-DD as a date, None for anything else (date.fromisoformat takes more forms from Python 3.11 on)."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def _nearest(day: int, month: int, anchor: datetime.date) -> datetime.date | None:
    candidates = []
    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            candidates.append(datetime.date(year, month, day))
        except ValueError:
            pass
    return min(candidates, key=lambda d: abs((d - anchor).days)) if candidates else None


def _marker_dates(match: re.Match, published: datetime.date) -> tuple[datetime.date, datetime.date] | None:
    start = _nearest(int(match.group(1)), int(match.group(2)), published)
    if start is None:
        return None
    if match.group(3) is None:
        return start, start
    end_day, end_month = int(match.group(3)), int(match.group(4))
    for year in (start.year, start.year + 1):
        try:
            end = datetime.date(year, end_month, end_day)
        except ValueError:
            continue  # 29.02 only exists in leap years: try the next year
        if end >= start:
            return start, end
    return None


def notice_marker(caption: str, published: datetime.date) -> Marker | None:
    """The first bracket that holds valid dates (a time range like [10.00–15.00] before it is skipped).
    Captions carry no year: the start is the matching date nearest to the publish date, the end the first
    matching date on or after the start (so [31.12–02.01] crosses the new year)."""
    for match in MARKER.finditer(caption):
        dates = _marker_dates(match, published)
        if dates:
            return dates[0], dates[1], match.span()
    return None


def parse_notice_dates(caption: str, published: datetime.date) -> tuple[datetime.date, datetime.date] | None:
    marker = notice_marker(caption, published)
    return (marker[0], marker[1]) if marker else None


def clean_caption(caption: str | None, marker_span: tuple[int, int] | None = None) -> str | None:
    if not caption:
        return None
    text = caption[: marker_span[0]] + caption[marker_span[1]:] if marker_span else caption
    # U+FFFD stands where Instagram itself lost a character: it draws as a black "?" and says nothing.
    text = TAG.sub("", text).replace("\ufffd", " ")
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text or None


def notice_text(cleaned: str | None) -> str | None:
    """The banner shows the first paragraph only."""
    if not cleaned:
        return None
    first = re.split(r"\n\s*\n", cleaned, maxsplit=1)[0].replace("\n", " ").strip()
    if len(first) > NOTICE_MAX_CHARS:
        first = first[: NOTICE_MAX_CHARS - 1].rstrip() + "…"
    return first or None


def _is_achievement(caption: str) -> bool:
    return bool(PRAISE.search(caption) and RESULT.search(caption) and not NOT_A_RESULT.search(caption))


def _names_a_coming_day(caption: str, published: datetime.date) -> bool:
    """A day after the post, "20 червня" or "20.06" (with or without the year), at most EVENT_HORIZON away."""
    for match in CALENDAR_DAY.finditer(caption):
        month = MONTHS.index(match.group(2).lower()) + 1 if match.group(2) else int(match.group(3))
        day = _nearest(int(match.group(1)), month, published)
        if match.group(4) and day and day.year != int(match.group(4)):
            continue
        if day and published < day <= published + EVENT_HORIZON:
            return True
    return False


def _is_announcement(caption: str, published: datetime.date) -> bool:
    if any(pattern.search(caption) for pattern in (HOURS, PRICES, OFFER, FUNDRAISER, REGISTRATION)):
        return True
    return bool(EVENT.search(caption)) and _names_a_coming_day(caption, published)


def classify(caption: str | None, published: datetime.date):
    """Returns (kind, marker or None). A #crossbee_notice post without a valid date marker is not a notice."""
    tags = {m.group(1).lower() for m in TAG.finditer(caption or "")}
    if "notice" in tags:
        marker = notice_marker(caption or "", published)
        if marker and notice_text(clean_caption(caption, marker[2])):
            return "notice", marker
    for kind in KIND_PRIORITY:
        if kind in tags:
            return kind, None
    if caption and not tags:
        if _is_achievement(caption):
            return "achievement", None
        if _is_announcement(caption, published):
            return "announcement", None
    return "news", None


def _sources(item: dict) -> list[tuple[str, str | None]]:
    """(type, url of the file to copy): images copy media_url, videos only their thumbnail."""
    if item.get("media_type") == "CAROUSEL_ALBUM":
        children = item.get("children", {}).get("data", [])
        # Of a joint post Instagram gives only the cover.
        return [source for child in children for source in _sources(child)] or [("image", item.get("media_url"))]
    if item.get("media_type") == "VIDEO":
        return [("video", item.get("thumbnail_url"))]
    return [("image", item.get("media_url"))]


def _media(item: dict, host: Host) -> list[dict]:
    media = []
    for index, (kind, source) in enumerate(_sources(item)):
        hosted = host(source, f"{item['id']}-{index}") if source else None
        if hosted is None:
            continue
        url, width, height = hosted
        media.append({
            "type": kind,
            "url": url if kind == "image" else None,
            "thumbnailUrl": url if kind == "video" else None,
            "width": width,
            "height": height,
        })
    return media


def _selected(classified: list[tuple[dict, str, Marker | None]], today: datetime.date):
    """The MAX_POSTS newest, plus the newest post of each kind (today's WOD, the current schedule) and every notice
    that still applies, however old: a schedule or summer-hours notice must not fall out behind daily WODs."""
    keep = {id(entry[0]) for entry in classified[:MAX_POSTS]}
    newest_kinds = set()
    for entry in classified:
        item, kind, marker = entry
        if kind not in newest_kinds:
            newest_kinds.add(kind)
            keep.add(id(item))
        if kind == "notice" and marker[1] >= today:
            keep.add(id(item))
    return [entry for entry in classified if id(entry[0]) in keep]


def mentions(caption: str | None) -> list[str]:
    """Lower-cased @handles in caption order, without duplicates."""
    found = []
    for match in MENTION.finditer(caption or ""):
        handle = match.group(1).lower()
        if handle not in found:
            found.append(handle)
    return found


def build_posts(items: list[dict], host: Host, today: datetime.date, coaches: dict[str, str] | None = None):
    """Returns (posts, notices from Instagram), newest first. Notices that already ended are dropped; their posts
    stay. A notice whose media could not be copied is still published, with postId null.
    coaches maps a lower-cased Instagram handle to a published team id: a caption @mention links the post to them."""
    coaches = coaches or {}
    posts, notices = [], []
    newest_first = sorted(items, key=lambda i: parse_instagram_time(i["timestamp"]), reverse=True)
    classified = [
        (item, *classify(item.get("caption"), kyiv_date(parse_instagram_time(item["timestamp"]))))
        for item in newest_first
    ]
    for item, kind, marker in _selected(classified, today):
        media = _media(item, host)
        if media:
            posts.append({
                "id": item["id"],
                "kind": kind,
                "caption": clean_caption(item.get("caption"), marker[2] if marker else None),
                "permalink": item["permalink"],
                "publishedAt": iso_utc(parse_instagram_time(item["timestamp"])),
                "media": media,
                "teamIds": [coaches[h] for h in mentions(item.get("caption")) if h in coaches],
            })
        elif kind == "notice":
            warn(f"notice post {item['permalink']} has no media that could be copied: banner published without the post")
        else:
            warn(f"post {item['permalink']} has no media that could be copied (a video without a thumbnail?): skipped")
        if kind == "notice" and marker[1] >= today:
            notices.append({
                "id": f"ig-{item['id']}",
                "text": {"uk": notice_text(clean_caption(item.get("caption"), marker[2]))},
                "startsOn": marker[0].isoformat(),
                "endsOn": marker[1].isoformat(),
                "severity": NOTICE_SEVERITY_FROM_INSTAGRAM,
                "postId": item["id"] if media else None,
            })
    return posts, notices


def usable_joint(pages: list[dict], own: list[dict]) -> list[dict]:
    """The joint posts that can be published, each once. They are an extra, so whatever Instagram answers, a post that is not as
    expected is left out and never stops the hours and prices. The club's own copy of a post wins."""
    seen = {item.get("id") for item in own} | {shortcode(item.get("permalink")) for item in own}
    found, odd = [], 0
    for item in [item for page in pages if isinstance(page, dict) for item in page.get("data") or []]:
        try:
            code = shortcode(item["permalink"])
            complete = (item["permalink"].startswith("https://www.instagram.com/") and code and re.fullmatch(r"[A-Za-z0-9_-]+", item["id"])
                        and re.fullmatch(r"[A-Za-z0-9._]+", item["username"]) and item["media_type"] in ("IMAGE", "VIDEO", "CAROUSEL_ALBUM"))
            parse_instagram_time(item["timestamp"])
        except (KeyError, TypeError, ValueError, AttributeError):
            complete = False
        if not complete:
            odd += 1
        elif not {item["id"], code} & seen:
            seen |= {item["id"], code}
            found.append({**item, "children": item.get("children") or {}})
    if odd:
        warn(f"{odd} joint posts left out: not as Instagram usually describes a post")
    return found


def build_joint_posts(items: list[dict], host: Host, today: datetime.date, coaches: dict[str, str]) -> list[dict]:
    """Posts of other accounts on the club's page, newest first. Only news or a result: what somebody else writes must never
    become a banner, the schedule or the WOD of the club, whatever hashtags it has."""
    posts = []
    for item in sorted(items, key=lambda i: parse_instagram_time(i["timestamp"]), reverse=True)[:MAX_JOINT_POSTS]:
        media = _media(item, host)
        if not media:
            warn(f"joint post {item['permalink']} has no media that could be copied: skipped")
            continue
        published = parse_instagram_time(item["timestamp"])
        people = [item["username"].lower(), *mentions(item.get("caption"))]
        posts.append({
            "id": item["id"],
            "kind": "achievement" if classify(item.get("caption"), kyiv_date(published))[0] == "achievement" else "news",
            "author": item["username"],
            "caption": clean_caption(item.get("caption"), None),
            "permalink": item["permalink"],
            "publishedAt": iso_utc(published),
            "media": media,
            "teamIds": list(dict.fromkeys(coaches[h] for h in people if h in coaches)),
        })
    return posts


def build_stories(items: list[dict], now: datetime.datetime, host: Host) -> list[dict]:
    """Live stories, newest first; past 24 hours they are dropped even if a stale response still lists them, and their
    pictures leave the site with that run. A story without a picture stays: the app then only rings the club avatar."""
    # A story is an extra: one that Instagram describes in another way must not stop the hours and prices.
    complete = [i for i in items if i.get("id") and i.get("permalink") and i.get("timestamp") and i.get("media_type") in ("IMAGE", "VIDEO")]
    if len(complete) < len(items):
        warn(f"{len(items) - len(complete)} stories left out: an unknown type or no address")
    stories = []
    for item in sorted(complete, key=lambda i: parse_instagram_time(i["timestamp"]), reverse=True):
        published = parse_instagram_time(item["timestamp"])
        if published + STORY_LIFETIME <= now:
            continue
        kind, source = _sources(item)[0]
        url, width, height = (host(source, f"story-{item['id']}") if source else None) or (None, None, None)
        stories.append({
            "id": item["id"],
            "type": kind,
            "thumbnailUrl": url,
            "width": width,
            "height": height,
            "permalink": item["permalink"],
            "publishedAt": iso_utc(published),
            "expiresAt": iso_utc(published + STORY_LIFETIME),
        })
    return stories


def _phone_digits(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    if len(digits) == 10 and digits.startswith("0"):
        digits = "38" + digits  # a local Ukrainian number: 0XX XXX XX XX
    return "+" + digits


def _bio_hours(bio: str) -> dict[int, tuple[str, str] | None]:
    """Day index → (open, close), or None for a day off, as far as the bio spells it out."""
    days = {}
    for match in BIO_HOURS.finditer(bio):
        first = DAY_WORDS[match.group(1).lower()]
        last = DAY_WORDS[match.group(2).lower()] if match.group(2) else first
        span = range(first, last + 1) if last >= first else list(range(first, 7)) + list(range(0, last + 1))
        hours = None if match.group(7) else (f"{int(match.group(3)):02d}:{match.group(4)}", f"{int(match.group(5)):02d}:{match.group(6)}")
        for day in span:
            days[day] = hours
    return days


def bio_mismatches(bio: str | None, curated: dict) -> list[str]:
    """Where the Instagram bio disagrees with curated.json. A cross-check for the owner only: curated.json stays the
    source (bios are free text and change without notice)."""
    if not bio:
        return []
    found = []
    phones = {_phone_digits(m.group(0)) for m in BIO_PHONE.finditer(bio)}
    phones = {p for p in phones if 11 <= len(p) - 1 <= 15}
    if phones and curated["contacts"]["receptionPhone"] not in phones:
        found.append("the phone in the Instagram bio differs from contacts.receptionPhone")
    weekly = {}
    for entry in curated["hours"]["weekly"]:
        weekly.setdefault(DAYS.index(entry["day"]), []).append((entry["open"], entry["close"]))
    for day, hours in sorted(_bio_hours(bio).items()):
        ranges = weekly.get(day)
        curated_hours = (min(r[0] for r in ranges), max(r[1] for r in ranges)) if ranges else None
        if hours != curated_hours:
            said = "closed" if hours is None else "–".join(hours)
            kept = "closed" if curated_hours is None else "–".join(curated_hours)
            found.append(f"the Instagram bio says {DAYS[day]} {said}, curated.json hours.weekly says {kept}")
    return found


def _localized(value):
    return dict(value) if value else None


def shortcode(permalink: str | None) -> str | None:
    """https://www.instagram.com/p/ABC/?igsh=…, …/reel/ABC/ and …/reels/ABC/ → ABC (the app's "Copy link" adds a query).
    None for a link that does not name a post: /share/p/… carries another code, /reels/audio/… is a sound."""
    match = re.search(r"instagram\.com/(?:(?!share/)[^/?#]+/)?(?:p|reels?|tv)/(?!audio/)([^/?#]+)", permalink or "")
    return match.group(1) if match else None


def hidden_post(entry) -> tuple[str, datetime.date | None]:
    """One hiddenPosts entry as (shortcode, last day the post is still shown or None). Raises ValueError with the reason:
    an entry that is skipped would leave a post online that somebody wanted gone."""
    if not isinstance(entry, dict) or not isinstance(entry.get("post"), str):
        raise ValueError('needs "post": the link of the post or its short code')
    unknown = sorted(set(entry) - {"post", "after"})
    if unknown:
        raise ValueError(f'only "post" and "after" are allowed, not {", ".join(unknown)}')
    post = entry["post"].strip()
    if "instagram.com/share/" in post:
        raise ValueError(f"{post!r} is a share link and does not name the post: open it in a browser and copy the address from there")
    code = shortcode(post) or post
    if not re.fullmatch(r"[A-Za-z0-9_-]+", code):
        raise ValueError(f"{post!r} is not the link of an Instagram post (…/p/… or …/reel/…) or its short code")
    if entry.get("after") is None:
        return code, None
    after = iso_date(entry["after"])
    if after is None:
        raise ValueError(f"after must be a date like 2027-01-31, not {entry['after']!r}")
    return code, after


def visible_items(curated: dict, items: list[dict], today: datetime.date) -> list[dict]:
    """The fetched posts without the hidden ones. Everything a post can become (news, today's WOD, the schedule, a notice)
    and every picture of it is made from this list, so a hidden post cannot come back another way."""
    hidden = [hidden_post(entry) for entry in curated.get("hiddenPosts") or []]
    fetched = {shortcode(item.get("permalink")) for item in items}
    for code in sorted({code for code, _ in hidden} - fetched) if items else []:
        warn(f"hiddenPosts {code}: not among the fetched posts (deleted, a typing mistake, or a joint post that is old or was not read this time)")
    gone = {code for code, after in hidden if after is None or today > after}
    return [item for item in items if shortcode(item.get("permalink")) not in gone]


def build_team(curated_team: list[dict], items: list[dict], host: Host) -> list[dict]:
    by_shortcode = {shortcode(item.get("permalink")): item for item in items}
    team = []
    for person in curated_team:
        if person.get("consent") is not True:
            continue
        photo = None
        post = by_shortcode.get(shortcode(person.get("photoPost")) or "")
        if person.get("photoPost") and post is None and items:
            # The Instagram API cannot look a post up by its link, so only fetched posts work.
            warn(f"team {person['id']}: photoPost is not among the fetched posts (too old or not the club's); no photo")
        sources = _sources(post) if post else []
        if sources and sources[0][1]:
            hosted = host(sources[0][1], f"team-{person['id']}")
            photo = hosted[0] if hosted else None
        team.append({
            "id": person["id"],
            "name": person["name"],
            "role": dict(person["role"]),
            "photoUrl": photo,
            "instagram": person.get("instagram"),
            "about": _localized(person.get("about")),
            "nameLatin": person.get("nameLatin"),
        })
    return team


def build_gym(curated_gym: list[dict], items: list[dict], host: Host) -> list[dict]:
    """The first picture of each listed post, in the order of curated.json. One that cannot be copied is left out."""
    by_shortcode = {shortcode(item.get("permalink")): item for item in items}
    gym = []
    for entry in curated_gym:
        sources = _sources(by_shortcode.get(entry["post"]) or {"media_type": "VIDEO"})
        hosted = host(sources[0][1], f"gym-{entry['id']}") if sources and sources[0][1] else None
        if hosted is None:
            if items:
                warn(f"gym {entry['id']}: no picture from post {entry['post']} (hidden, not among the fetched posts, or not copied); left out")
            continue
        url, width, height = hosted
        gym.append({"id": entry["id"], "title": dict(entry["title"]), "imageUrl": url, "width": width, "height": height})
    return gym


def _website(me: dict | None, curated_value: str | None) -> str | None:
    """curated.json wins: an Instagram "website" is often a maps or link-in-bio share link (2026-12-21 probe)."""
    if curated_value:
        return curated_value
    value = (me or {}).get("website")
    if value and not re.match(r"^https?://", value):
        warn(f"Instagram profile website {value!r} has no http(s):// scheme: leaving club.website empty")
        value = None
    return value or None


def check_curated(curated: dict) -> None:
    """Rules the snapshot schema cannot check: Instagram notices legitimately carry uk only, hiddenPosts is not published."""
    for notice in curated.get("notices", []):
        missing = [lang for lang in ("uk", "en") if not notice.get("text", {}).get(lang)]
        if missing:
            raise CuratedError(f"curated.json notices[{notice.get('id')}]: text needs {' and '.join(missing)}")
    for index, entry in enumerate(curated.get("hiddenPosts") or []):
        try:
            hidden_post(entry)
        except ValueError as error:
            raise CuratedError(f"curated.json hiddenPosts[{index}]: {error}") from None
    for index, entry in enumerate(curated.get("gym") or []):
        complete = isinstance(entry, dict) and set(entry) == {"id", "post", "title"} and isinstance(entry["title"], dict)
        if not complete or not re.fullmatch(r"[\w-]+", str(entry["post"]), re.ASCII):
            raise CuratedError(f'curated.json gym[{index}]: needs "id", "title" and "post", the short code of the post (the part after /p/ or /reel/)')


def placeholder_markers(curated: dict) -> list[str]:
    """Where curated.json still holds fake values; a published (non-fixture) snapshot must have none."""
    found = []
    if curated.get("contacts", {}).get("receptionPhone") == PLACEHOLDER_PHONE:
        found.append(f"contacts.receptionPhone is {PLACEHOLDER_PHONE}")
    location = curated.get("contacts", {}).get("location", {})
    if location.get("lat") == 0 and location.get("lng") == 0:
        found.append("contacts.location is 0,0")

    def walk(value, path):
        if isinstance(value, dict):
            for key, child in value.items():
                if not key.startswith("$"):
                    walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")
        elif isinstance(value, str) and any(word in value.lower() for word in PLACEHOLDER_WORDS):
            found.append(f"{path[1:]} says placeholder")

    walk(curated, "")
    return found


def build_snapshot(
    curated: dict,
    me: dict | None,
    media_pages: list[dict],
    host: Host,
    now: datetime.datetime,
    source: str | None = None,
    stories_page: dict | None = None,
    joint_pages: list[dict] | None = None,
) -> dict:
    """me None and no pages = curated-only snapshot (no Instagram token yet)."""
    check_curated(curated)
    today = kyiv_date(now)
    items = [item for page in media_pages for item in page.get("data", [])]
    team = build_team(curated.get("team", []), items, host)
    coaches = {person["instagram"].lower(): person["id"] for person in team if person.get("instagram")}
    joint = usable_joint(joint_pages or [], items)
    joint_ids = {item["id"] for item in joint}
    shown = visible_items(curated, items + joint, today)
    visible, visible_joint = ([i for i in shown if (i["id"] in joint_ids) == is_joint] for is_joint in (False, True))
    posts, instagram_notices = build_posts(visible, host, today, coaches)
    posts = sorted(posts + build_joint_posts(visible_joint, host, today, coaches), key=lambda p: p["publishedAt"], reverse=True)
    for mismatch in bio_mismatches((me or {}).get("biography"), curated):
        warn(f"{mismatch} (curated.json is published; fix whichever is wrong)")

    curated_notices = [
        {
            "id": notice["id"],
            "text": dict(notice["text"]),
            "startsOn": notice["startsOn"],
            "endsOn": notice["endsOn"],
            "severity": notice.get("severity", "info"),
            "postId": None,
        }
        for notice in curated.get("notices", [])
        if datetime.date.fromisoformat(notice["endsOn"]) >= today
    ]
    notices = sorted(curated_notices + instagram_notices, key=lambda n: (n["startsOn"], n["id"]))

    hours = curated["hours"]
    exceptions = []
    for exception in hours.get("exceptions", []):
        if datetime.date.fromisoformat(exception["date"]) < today:
            continue
        entry = {"date": exception["date"], "closed": exception["closed"]}
        if not exception["closed"]:
            entry.update(open=exception["open"], close=exception["close"])
        entry["note"] = _localized(exception.get("note"))
        exceptions.append(entry)

    club = curated["club"]
    avatar = None
    if me and me.get("profile_picture_url"):
        hosted = host(me["profile_picture_url"], "avatar")
        avatar = hosted[0] if hosted else None

    return {
        "schemaVersion": 1,
        "generatedAt": iso_utc(now),
        "source": source or ("instagram" if me is not None else "curated"),
        "club": {
            "name": club["name"],
            "instagram": (me or {}).get("username") or club["instagram"],
            # Reserved: no screen shows the bio, so it is read only for the cross-check above and published as null.
            "bio": None,
            "avatarUrl": avatar,
            "website": _website(me, club.get("website")),
        },
        "contacts": {
            "receptionPhone": curated["contacts"]["receptionPhone"],
            "telegram": curated["contacts"]["telegram"],
            "address": dict(curated["contacts"]["address"]),
            "location": dict(curated["contacts"]["location"]),
            "routeVideoUrl": curated["contacts"].get("routeVideoUrl"),
        },
        "hours": {
            "timeZone": hours["timeZone"],
            "weekly": [dict(day) for day in hours["weekly"]],
            "exceptions": exceptions,
        },
        "notices": notices,
        "posts": posts,
        "stories": build_stories((stories_page or {}).get("data", []), now, host),
        "team": team,
        "gym": build_gym(curated.get("gym") or [], visible, host),
        "pricesValidFrom": curated.get("pricesValidFrom"),
        "prices": [_price(p) for p in curated.get("prices", [])],
        "rules": [
            {"id": r["id"], "question": dict(r["question"]), "answer": dict(r["answer"])}
            for r in curated.get("rules", [])
        ],
    }


def _price(price: dict) -> dict:
    entry = {"id": price["id"], "title": dict(price["title"]), "priceUah": price["priceUah"], "note": _localized(price.get("note"))}
    # Optional fields: absent means a price for everyone, shown by its title.
    if price.get("group") is not None:
        entry["group"] = price["group"]
    if price.get("shortTitle") is not None:
        entry["shortTitle"] = dict(price["shortTitle"])
    return entry


def semantic_errors(snapshot: dict) -> list[str]:
    """What JSON Schema cannot say: unique ids, notice → post and post → team links, date order."""
    errors = []
    for section in ("notices", "posts", "stories", "team", "gym", "prices", "rules"):
        ids = [entry["id"] for entry in snapshot.get(section, [])]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            errors.append(f"$.{section}: duplicate ids {duplicates}")
    post_ids = {post["id"] for post in snapshot.get("posts", [])}
    for notice in snapshot.get("notices", []):
        if notice["postId"] is not None and notice["postId"] not in post_ids:
            errors.append(f"$.notices[{notice['id']}]: postId {notice['postId']} is not in posts")
        if notice["startsOn"] > notice["endsOn"]:
            errors.append(f"$.notices[{notice['id']}]: startsOn is after endsOn")
    team_ids = {person["id"] for person in snapshot.get("team", [])}
    for post in snapshot.get("posts", []):
        unknown = [i for i in post.get("teamIds", []) if i not in team_ids]
        if unknown:
            errors.append(f"$.posts[{post['id']}]: teamIds {unknown} are not in team")
    for story in snapshot.get("stories", []):
        if story["expiresAt"] <= story["publishedAt"]:
            errors.append(f"$.stories[{story['id']}]: expiresAt is not after publishedAt")
    dates = [e["date"] for e in snapshot.get("hours", {}).get("exceptions", [])]
    if len(dates) != len(set(dates)):
        errors.append("$.hours.exceptions: a date appears twice")
    for day in snapshot.get("hours", {}).get("weekly", []):
        if day["open"] >= day["close"]:
            errors.append(f"$.hours.weekly: {day['day']} opens at or after it closes")
    for exception in snapshot.get("hours", {}).get("exceptions", []):
        if not exception.get("closed") and exception.get("open", "") >= exception.get("close", ""):
            errors.append(f"$.hours.exceptions: {exception['date']} opens at or after it closes")
    return errors
