import contextlib
import datetime
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import images, schema, transform
from tests.support import SCHEMA, StubDownload, curated, fake_jpeg, load

NOW = datetime.datetime(2026, 12, 21, 10, 0, tzinfo=datetime.timezone.utc)
D = datetime.date


class NoticeDatesTest(unittest.TestCase):
    def test_range_across_new_year_posted_before(self):
        self.assertEqual(transform.parse_notice_dates("[31.12–02.01] Свята", D(2026, 12, 28)), (D(2026, 12, 31), D(2027, 1, 2)))

    def test_range_across_new_year_posted_inside_it(self):
        self.assertEqual(transform.parse_notice_dates("[31.12–02.01]", D(2027, 1, 1)), (D(2026, 12, 31), D(2027, 1, 2)))

    def test_start_in_next_year_when_posted_in_december(self):
        self.assertEqual(transform.parse_notice_dates("[02.01-03.01]", D(2026, 12, 30)), (D(2027, 1, 2), D(2027, 1, 3)))

    def test_hyphen_em_dash_and_spaces_are_accepted(self):
        expected = (D(2026, 12, 1), D(2026, 12, 3))
        for marker in ("[01.12-03.12]", "[1.12 — 3.12]", "[ 01.12 – 03.12 ]"):
            self.assertEqual(transform.parse_notice_dates(marker, D(2026, 11, 30)), expected, marker)

    def test_single_day(self):
        self.assertEqual(transform.parse_notice_dates("Closed [08.03]", D(2027, 3, 1)), (D(2027, 3, 8), D(2027, 3, 8)))

    def test_end_on_29_february_of_the_next_leap_year(self):
        self.assertEqual(transform.parse_notice_dates("[20.12–29.02]", D(2027, 12, 15)), (D(2027, 12, 20), D(2028, 2, 29)))

    def test_first_bracket_with_valid_dates_wins(self):
        caption = "Працюємо [10.00–15.00], а [31.12] зачинено"
        self.assertEqual(transform.parse_notice_dates(caption, D(2026, 12, 20)), (D(2026, 12, 31), D(2026, 12, 31)))
        start, end, span = transform.notice_marker(caption, D(2026, 12, 20))
        self.assertEqual(transform.clean_caption(caption, span), "Працюємо [10.00–15.00], а зачинено")

    def test_no_marker_or_impossible_date_is_none(self):
        self.assertIsNone(transform.parse_notice_dates("Closed on 31.12", D(2026, 12, 1)))
        self.assertIsNone(transform.parse_notice_dates("[31.02–01.03]", D(2027, 2, 1)))
        self.assertIsNone(transform.parse_notice_dates("[01.12–31.02]", D(2026, 12, 1)))


class ClassifyTest(unittest.TestCase):
    day = D(2026, 12, 20)

    def kind(self, caption):
        return transform.classify(caption, self.day)[0]

    def test_each_hashtag(self):
        self.assertEqual(self.kind("[31.12–02.01] Holiday hours #crossbee_notice"), "notice")
        self.assertEqual(self.kind("AMRAP #crossbee_wod"), "wod")
        self.assertEqual(self.kind("January #crossbee_schedule"), "schedule")
        self.assertEqual(self.kind("Party #crossbee_event"), "event")
        self.assertEqual(self.kind("Our team #crossbee_achievement"), "achievement")
        self.assertEqual(self.kind("Our plans #crossbee_announcement"), "announcement")
        self.assertEqual(self.kind("Hello #crossfit"), "news")
        self.assertEqual(self.kind(None), "news")

    def test_congratulations_on_a_result_are_an_achievement(self):
        for caption in (
            "Вітаємо @athlete_a з чудовими результатами! 2 місце у жимі",
            "Щиро вітаємо @athlete_a з участю у «Дикій гонці»🔥",
            "Марафон у горах.\nПишаємося вашою витривалістю!",
            "Ну що, 100 км позаду. ВІТАЄМО!",
            "Пишаємось таким досягненням 🥇",
            "Вітаємо! 1-ше місце в абсолюті",
            "Вітаємо @athlete_a, перше місце!",
            "Вітаємо з ІІ місцем",
            "Пишаємося: 🏅 у скарбничку",
        ):
            self.assertEqual(self.kind(caption), "achievement", caption)

    def test_praise_or_a_competition_alone_is_news(self):
        for caption in (
            "Вітаємо з Днем народження! Це місце стало для нас домом",
            "Запрошуємо на забіг 20 червня о 9:00",
            "Вітаємо! Запрошуємо всіх на змагання 20 червня",
            "Вітаємо нових учасників клубу! Ми за 2 км від центру",
            "Вітаємо з Днем народження! Нехай буде більше рекордів",
            "Вітаємо! Залишилось 2 місця в групі",
        ):
            self.assertEqual(self.kind(caption), "news", caption)

    def test_changed_hours_prices_offers_events_and_fundraisers_are_announcements(self):
        for caption in (
            "Режим роботи клубу на Різдво",
            "Зміна графіка: 24 грудня працюємо з 9:00 до 14:00",
            "Святковий графік: читайте на картинці",
            "У неділю працюємо 10.00–15.00",
            "1 січня зал «Тест» не працюватиме!",
            "Завтра зал буде закритий",
            "З 4 січня нові ціни",
            "Оновили вартість абонемента",
            "До дня клубу діє спеціальна пропозиція",
            "Знижка 20% до п’ятниці",
            "Даруємо знижку на річний абонемент",
            "Збираємо на дрон.\nПосилання на банку в шапці профілю",
            "Картка для донатів: 4000 0000 0000 0000",
            "Реєстрація за посиланням у профілі",
            "Запрошуємо на відкрите тренування 27 грудня",
            "10.01 відбудеться семінар з мобільності",
            "Проведемо турнір 7 лютого 2027",
        ):
            self.assertEqual(self.kind(caption), "announcement", caption)

    def test_everyday_words_do_not_make_an_announcement(self):
        for caption in (
            "Попри щільний графік роботи ти знаходиш час на себе",
            "Зміни графік — зміниться життя",
            "Що не працює: дієти. Що працює: дисципліна",
            "У нашому залі відмовки не працюють",
            "Наш зал — це не закритий клуб, а дім",
            "Працюємо до результату",
            "Наші цінності: повага і праця",
            "Чемпіони не роблять знижки на втому",
            "Дякуємо всім! Збір закрито: 12 345 грн",
            "2023 2024 2025 2026 — чотири роки разом",
            "Семінар завершився, кошти з реєстрації передано",
            "Запрошуємо до перегляду вправ для спини",
        ):
            self.assertEqual(self.kind(caption), "news", caption)

    def test_an_event_needs_a_day_still_to_come(self):
        self.assertEqual(self.kind("6 грудня відбувся турнір. Запрошуємо на тренування!"), "news")
        self.assertEqual(self.kind("20 грудня нам 3 роки. Запрошуємо на тренування!"), "news", "the day of the post")
        self.assertEqual(self.kind("Чемпіонат був 27.12.2025, а ми запрошуємо і вас"), "news", "a past year")
        self.assertEqual(self.kind("Запрошуємо на літній табір 1 травня"), "news", "too far away to be sure of the year")
        self.assertEqual(self.kind("Запрошуємо в суботу"), "news", "no date")

    def test_an_achievement_is_not_an_announcement(self):
        self.assertEqual(self.kind("Вітаємо, 1 місце! Діє спеціальна пропозиція"), "achievement")
        self.assertEqual(self.kind("Вітаємо! Запрошуємо всіх на змагання 27 грудня"), "announcement")

    def test_a_tag_wins_over_the_recognised_announcement(self):
        self.assertEqual(self.kind("З 4 січня нові ціни #crossbee_event"), "event")
        self.assertEqual(self.kind("З 4 січня нові ціни #crossbee_notice"), "news")
        self.assertEqual(self.kind("З 4 січня нові ціни #crossfit"), "announcement")

    def test_a_tag_wins_over_the_recognised_achievement(self):
        self.assertEqual(self.kind("Вітаємо, 1 місце! #crossbee_event"), "event")
        self.assertEqual(self.kind("Вітаємо, 1 місце! #crossbee_notice"), "news")

    def test_case_insensitive_and_whole_tag_only(self):
        self.assertEqual(self.kind("#CrossBee_WOD"), "wod")
        self.assertEqual(self.kind("#crossbee_wodnesday"), "news")

    def test_notice_without_dates_is_news(self):
        self.assertEqual(self.kind("New lockers #crossbee_notice"), "news")

    def test_notice_without_text_is_news(self):
        self.assertEqual(self.kind("[31.12–02.01] #crossbee_notice"), "news")

    def test_priority_when_several_tags(self):
        self.assertEqual(self.kind("[31.12] Closed #crossbee_wod #crossbee_notice"), "notice")
        self.assertEqual(self.kind("#crossbee_event #crossbee_wod"), "wod")

    def test_caption_cleanup(self):
        caption = "[31.12–02.01]  Свята  #crossbee_notice\n\n\n\nДеталі"
        self.assertEqual(transform.clean_caption(caption, (0, 13)), "Свята\n\nДеталі")
        self.assertEqual(transform.clean_caption("[1.1] keeps brackets #crossbee_wod"), "[1.1] keeps brackets")
        self.assertIsNone(transform.clean_caption("#crossbee_wod"))
        self.assertEqual(transform.clean_caption("Готово.\ufffdДалі \ufffd тест"), "Готово. Далі тест")

    def test_notice_text_is_first_paragraph_and_capped(self):
        self.assertEqual(transform.notice_text("Line one\nline two\n\nSecond paragraph"), "Line one line two")
        long_text = transform.notice_text("x" * 500)
        self.assertEqual(len(long_text), transform.NOTICE_MAX_CHARS)
        self.assertTrue(long_text.endswith("…"))


def STUB_NAME(stem: str) -> str:  # noqa: N802 - reads like the constant names it stands for
    """The re-hosted name of a StubDownload image (every stub download returns the same bytes)."""
    return images.hosted_name(stem, fake_jpeg(1080, 1350))


class HostedNameTest(unittest.TestCase):
    def test_name_carries_a_content_hash(self):
        data = fake_jpeg(1080, 1350)
        self.assertRegex(images.hosted_name("team-coach-a", data), r"^team-coach-a-[0-9a-f]{12}\.jpg$")
        self.assertEqual(images.hosted_name("team-coach-a", data)[len("team-coach-a-"):-4], hashlib.sha256(data).hexdigest()[:12])

    def test_a_new_picture_under_the_same_stem_gets_a_new_name(self):
        old = images.hosted_name("team-coach-a", fake_jpeg(1080, 1350))
        new = images.hosted_name("team-coach-a", fake_jpeg(640, 640))
        self.assertNotEqual(old, new)

    def test_the_same_picture_keeps_its_name(self):
        self.assertEqual(images.hosted_name("avatar", fake_jpeg(10, 10)), images.hosted_name("avatar", fake_jpeg(10, 10)))

    def test_the_store_writes_the_hashed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = images.ImageStore(Path(tmp) / "v1", lambda url: fake_jpeg(1080, 1350))
            url, width, height = store.host("https://example.com/x.jpg", "team-coach-a")
            self.assertEqual(url, f"images/{STUB_NAME('team-coach-a')}")
            self.assertTrue((Path(tmp) / "v1" / url).is_file())
            self.assertEqual((width, height), (1080, 1350))


class BuildSnapshotTest(unittest.TestCase):
    def build(self, download=None, me="default", pages=None, data=None, stories="default", joint=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.download = download or StubDownload()
        store = images.ImageStore(Path(self.tmp.name) / "v1", self.download)
        me = load("profile.json") if me == "default" else me
        pages = [load("media.json"), load("media-page-2.json")] if pages is None else pages
        stories = load("stories.json") if stories == "default" else stories
        return transform.build_snapshot(data or curated(), me, pages, store.host, NOW, stories_page=stories, joint_pages=joint)

    def test_fixture_build_is_valid(self):
        snapshot = self.build()
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])
        self.assertEqual(transform.semantic_errors(snapshot), [])
        self.assertEqual(snapshot["source"], "instagram")
        self.assertEqual(snapshot["generatedAt"], "2026-12-21T10:00:00Z")

    def test_posts_from_both_pages_newest_first_with_every_kind(self):
        posts = self.build()["posts"]
        self.assertEqual(len(posts), 11)
        self.assertEqual([p["publishedAt"] for p in posts], sorted((p["publishedAt"] for p in posts), reverse=True))
        self.assertEqual({p["kind"] for p in posts}, {"news", "wod", "schedule", "notice", "event", "achievement", "announcement"})
        self.assertEqual(posts[0]["publishedAt"], "2026-12-21T05:30:00Z")

    def test_media_urls_are_rewritten_and_videos_keep_only_a_thumbnail(self):
        snapshot = self.build()
        by_id = {p["id"]: p for p in snapshot["posts"]}
        carousel = by_id["17900000000000002"]["media"]
        self.assertEqual([m["type"] for m in carousel], ["image", "image", "video"])
        self.assertEqual(carousel[0], {"type": "image", "url": f"images/{STUB_NAME('17900000000000002-0')}", "thumbnailUrl": None,
                                       "width": 1080, "height": 1350})
        self.assertEqual(carousel[2]["url"], None)
        self.assertEqual(carousel[2]["thumbnailUrl"], f"images/{STUB_NAME('17900000000000002-2')}")
        reel = by_id["17900000000000003"]["media"]
        self.assertEqual(reel[0]["type"], "video")
        self.assertTrue(all(".mp4" not in url for url in self.download.requested), "videos are never downloaded")
        text = json.dumps(snapshot)
        self.assertNotIn("cdninstagram", text)
        self.assertNotIn("access_token", text)
        self.assertNotIn("FAKE_TOKEN", text)
        written = sorted(p.name for p in (Path(self.tmp.name) / "v1" / "images").iterdir())
        self.assertIn(STUB_NAME("17900000000000002-2"), written)

    def test_notices_merge_curated_and_instagram_and_drop_ended_ones(self):
        notices = self.build()["notices"]
        self.assertEqual([n["id"] for n in notices], ["new-coach", "ig-17900000000000002", "water-maintenance"])
        instagram = notices[1]
        self.assertEqual(instagram["startsOn"], "2026-12-31")
        self.assertEqual(instagram["endsOn"], "2027-01-02")
        self.assertEqual(instagram["postId"], "17900000000000002")
        self.assertEqual(instagram["severity"], "warning")
        self.assertEqual(instagram["text"], {"uk": "Святковий графік роботи клубу (фікстура). Деталі в каруселі."})

    def test_ended_instagram_notice_stays_a_notice_post(self):
        by_id = {p["id"]: p for p in self.build()["posts"]}
        self.assertEqual(by_id["17900000000000007"]["kind"], "notice")
        self.assertEqual(by_id["17900000000000006"]["kind"], "news")
        self.assertIsNone(by_id["17900000000000009"]["caption"])

    def test_team_keeps_only_consented_people_with_photos_from_posts(self):
        team = self.build()["team"]
        self.assertEqual([t["id"] for t in team], ["coach-a", "coach-b", "coach-c"])
        self.assertEqual(team[0]["photoUrl"], f"images/{STUB_NAME('team-coach-a')}")
        self.assertIsNone(team[2]["photoUrl"])
        self.assertNotIn("consent", team[0])
        self.assertNotIn("photoPost", team[0])
        self.assertEqual(team[0]["about"]["en"], "First title (placeholder)\nSecond title (placeholder)")
        self.assertIsNone(team[1]["about"])
        self.assertEqual([p["nameLatin"] for p in team[:2]], ["Coach A (Latin)", None])

    def test_shortcode_from_copied_links(self):
        self.assertEqual(transform.shortcode("https://www.instagram.com/p/AbC_1-x/?igsh=xyz"), "AbC_1-x")
        self.assertEqual(transform.shortcode("https://www.instagram.com/reel/AbC/"), "AbC")
        self.assertEqual(transform.shortcode("https://www.instagram.com/reels/AbC/"), "AbC")
        self.assertEqual(transform.shortcode("https://instagram.com/crossbee/p/AbC"), "AbC")
        self.assertIsNone(transform.shortcode("https://example.com/p/AbC"))
        for no_post in ("share/p/AbC", "share/reel/AbC", "reels/audio/123", "reel/audio/123", "stories/crossbee/123"):
            self.assertIsNone(transform.shortcode(f"https://www.instagram.com/{no_post}/"), no_post)
        self.assertIsNone(transform.shortcode(None))

    def test_a_hidden_post_is_gone_with_its_notice_and_its_pictures(self):
        snapshot = self.build()
        self.assertNotIn("FIXTURE0010", json.dumps(snapshot))
        self.assertNotIn("ig-17900000000000010", [n["id"] for n in snapshot["notices"]], "the notice is still running")
        self.assertNotIn("fixture_0010", " ".join(self.download.requested))
        self.assertNotIn("hiddenPosts", snapshot)
        data = curated()
        data["hiddenPosts"] = []
        self.assertIn("ig-17900000000000010", [n["id"] for n in self.build(data=data)["notices"]])

    def hidden_ids(self, *entries, pages=None):
        data = curated()
        data["hiddenPosts"] = list(entries)
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(data=data, pages=pages)
        return {p["id"] for p in snapshot["posts"]}, stderr.getvalue()

    def test_after_is_the_last_day_a_post_is_shown(self):
        for after, shown in (("2026-12-20", False), ("2026-12-21", True), ("2027-01-02", True), (None, False)):
            ids, warnings = self.hidden_ids({"post": "FIXTURE0004", "after": after})  # NOW is 2026-12-21 in Kyiv
            self.assertEqual("17900000000000004" in ids, shown, after)
            self.assertEqual(warnings, "")

    def test_a_hidden_post_does_not_come_back_as_the_newest_of_its_kind(self):
        ids, _ = self.hidden_ids({"post": "https://www.instagram.com/p/FIXTURE0001/"}, {"post": "FIXTURE0004"})
        self.assertFalse({"17900000000000001", "17900000000000004"} & ids, "the only WOD and the only schedule")

    def test_older_posts_take_the_place_of_hidden_ones(self):
        posts = [{"id": f"1800000000000{n:04d}", "caption": "Новина", "media_type": "IMAGE",
                  "media_url": f"https://scontent.cdninstagram.com/news_{n}.jpg",
                  "permalink": f"https://www.instagram.com/p/NEWS{n}/", "timestamp": f"2026-11-{n + 1:02d}T08:00:00+0000"}
                 for n in range(30)] + [load("media-page-2.json")["data"][1]]
        posts[-1]["timestamp"] = "2026-10-01T08:00:00+0000"
        ids, _ = self.hidden_ids({"post": "NEWS29"}, pages=[{"data": posts}])
        self.assertEqual(len(ids), transform.MAX_POSTS)
        self.assertIn(posts[-1]["id"], ids)

    def test_a_coach_photo_from_a_hidden_post_stays(self):
        data = curated()
        data["hiddenPosts"] = [{"post": "FIXTURE0008"}]
        snapshot = self.build(data=data)
        self.assertNotIn("17900000000000008", {p["id"] for p in snapshot["posts"]})
        self.assertEqual(snapshot["team"][1]["photoUrl"], f"images/{STUB_NAME('team-coach-b')}")

    def test_an_unknown_hidden_post_warns_and_builds(self):
        ids, warnings = self.hidden_ids({"post": "GONE"}, {"post": "FIXTURE0001"})
        self.assertIn("hiddenPosts GONE: not among the fetched posts", warnings)
        self.assertNotIn("FIXTURE0001", warnings)
        self.assertNotIn("17900000000000001", ids)
        data = curated()
        data["hiddenPosts"] = [{"post": "GONE"}]
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.build(data=data, me=None, pages=[])
        self.assertEqual(stderr.getvalue(), "", "a curated-only build has no posts to look in")

    def test_a_mistake_in_hidden_posts_stops_the_build(self):
        for entry, expected in (
            ("FIXTURE0001", 'needs "post"'),
            ({"after": "2026-12-01"}, 'needs "post"'),
            ({"post": "https://example.com/p/ABC"}, "not the link of an Instagram post"),
            ({"post": "https://www.instagram.com/share/p/ABC/"}, "is a share link and does not name the post"),
            ({"post": "https://www.instagram.com/share/reel/ABC"}, "is a share link and does not name the post"),
            ({"post": "https://www.instagram.com/reels/audio/123/"}, "not the link of an Instagram post"),
            ({"post": "https://www.instagram.com/p/ABC,"}, "not the link of an Instagram post"),
            ({"post": "ABC", "after": "01.12.2026"}, "after must be a date like 2027-01-31"),
            ({"post": "ABC", "after": "2026-02-30"}, "after must be a date like 2027-01-31"),
            ({"post": "ABC", "until": "2026-12-01"}, 'only "post" and "after" are allowed, not until'),
        ):
            data = curated()
            data["hiddenPosts"] = [{"post": "FIXTURE0010"}, entry]
            with self.assertRaises(transform.CuratedError) as raised:
                self.build(data=data)
            self.assertIn("curated.json hiddenPosts[1]: ", str(raised.exception))
            self.assertIn(expected, str(raised.exception))

    def test_price_date_and_route_video_are_published_or_null(self):
        snapshot = self.build()
        self.assertEqual(snapshot["pricesValidFrom"], "2026-11-01")
        self.assertEqual(snapshot["contacts"]["routeVideoUrl"], "https://www.instagram.com/reel/FIXTURE_ROUTE/")
        data = curated()
        del data["pricesValidFrom"], data["contacts"]["routeVideoUrl"], data["hiddenPosts"], data["factsCheckedOn"]
        snapshot = self.build(data=data)
        self.assertIsNone(snapshot["pricesValidFrom"])
        self.assertIsNone(snapshot["contacts"]["routeVideoUrl"])
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_the_date_of_the_last_comparison_is_not_published(self):
        self.assertIn("factsCheckedOn", curated())
        self.assertNotIn("factsCheckedOn", json.dumps(self.build()))

    def test_club_from_instagram_profile(self):
        club = self.build()["club"]
        self.assertEqual(club["instagram"], "crossbee_fixture")
        self.assertEqual(club["avatarUrl"], f"images/{STUB_NAME('avatar')}")

    def test_failed_download_skips_the_media_and_empty_posts(self):
        with contextlib.redirect_stderr(io.StringIO()):
            snapshot = self.build(download=StubDownload(failing=("fixture_0021", "fixture_0001")))
        by_id = {p["id"]: p for p in snapshot["posts"]}
        self.assertNotIn("17900000000000001", by_id)
        self.assertEqual(len(by_id["17900000000000002"]["media"]), 2)
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_notice_whose_media_fails_still_reaches_the_banner(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(download=StubDownload(failing=("fixture_002",)))
        self.assertNotIn("17900000000000002", {p["id"] for p in snapshot["posts"]})
        notice = next(n for n in snapshot["notices"] if n["id"] == "ig-17900000000000002")
        self.assertIsNone(notice["postId"])
        self.assertIn("banner published without the post", stderr.getvalue())
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])
        self.assertEqual(transform.semantic_errors(snapshot), [])

    def test_old_schedule_and_running_notice_survive_many_newer_posts(self):
        pages = [load("media.json"), load("media-page-2.json")]
        wods = [{"id": f"1800000000000{n:04d}", "caption": f"WOD {n} #crossbee_wod", "media_type": "IMAGE",
                 "media_url": f"https://scontent.cdninstagram.com/wod_{n}.jpg",
                 "permalink": f"https://www.instagram.com/p/WOD{n}/", "timestamp": f"2026-12-21T0{n % 10}:{n:02d}:00+0000"}
                for n in range(40)]
        summer = {"id": "17900000000000099", "caption": "[01.06–31.12] Літній графік до кінця року #crossbee_notice",
                  "media_type": "IMAGE", "media_url": "https://scontent.cdninstagram.com/summer.jpg",
                  "permalink": "https://www.instagram.com/p/SUMMER/", "timestamp": "2026-05-25T08:00:00+0000"}
        snapshot = self.build(pages=[{"data": wods + [summer]}] + pages)
        kinds = [p["kind"] for p in snapshot["posts"]]
        self.assertIn("schedule", kinds)
        self.assertIn("event", kinds)
        self.assertIn("ig-17900000000000099", [n["id"] for n in snapshot["notices"]])
        # 30 newest (all WODs) + newest schedule, event, news, achievement, announcement + the two running notices (holiday, summer).
        self.assertEqual(len(snapshot["posts"]), transform.MAX_POSTS + 7)
        self.assertNotIn("17900000000000007", {p["id"] for p in snapshot["posts"]}, "an ended old notice is not kept")
        published = [p["publishedAt"] for p in snapshot["posts"]]
        self.assertEqual(published, sorted(published, reverse=True))

    def test_photo_post_outside_the_fetched_posts_warns(self):
        data = curated()
        data["team"][0]["photoPost"] = "https://www.instagram.com/p/VERY_OLD/"
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            team = transform.build_team(data["team"], load("media.json")["data"], lambda url, stem: ("images/x.jpg", 1, 1))
        self.assertIsNone(team[0]["photoUrl"])
        self.assertIn("team coach-a: photoPost is not among the fetched posts", stderr.getvalue())

    def test_website_without_scheme_is_left_empty(self):
        me = load("profile.json")
        me["website"] = "crossbee.example"
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(me=me)
        self.assertIsNone(snapshot["club"]["website"])
        self.assertIn("has no http(s):// scheme", stderr.getvalue())
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_curated_website_wins_over_the_instagram_one(self):
        data = curated()
        data["club"]["website"] = "https://crossbee.example/"
        me = load("profile.json")
        me["website"] = "https://maps.app.goo.gl/fake"
        self.assertEqual(self.build(me=me, data=data)["club"]["website"], "https://crossbee.example/")

    def test_mentions_link_posts_to_consented_coaches_only(self):
        by_id = {p["id"]: p for p in self.build()["posts"]}
        self.assertEqual(by_id["17900000000000001"]["teamIds"], ["coach-a"])
        self.assertEqual(by_id["17900000000000003"]["teamIds"], ["coach-a"], "case-insensitive; guests are ignored")
        self.assertEqual(by_id["17900000000000005"]["teamIds"], ["coach-c"], "coach-d has no consent")
        self.assertEqual(by_id["17900000000000004"]["teamIds"], [])

    def test_mention_parsing(self):
        self.assertEqual(transform.mentions("@Coach_A. hi @coach_a, write to a@b.com or @x.y"), ["coach_a", "x.y"])
        self.assertEqual(transform.mentions(None), [])

    def test_mentions_follow_the_app_rule(self):
        # Same cases as the app's CaptionsTest (CONTENT-5, CONTENT-6), so the two parsers agree on teamIds and links.
        cases = (
            ("дякуємо@coach_test і пошта@example.com", []),
            ("ß@coach_test, 7@coach_test, _@coach_test", []),
            ("@" + "a" * 31, []),
            ("@" + "a" * 30, ["a" * 30]),
            ("Thanks @" + "a" * 30 + ".", ["a" * 30]),
            ("Thanks @" + "a" * 30 + "…", ["a" * 30]),
            ("Thanks @" + "a" * 30 + "..", ["a" * 30]),
            ("Thanks @" + "a" * 30 + ".x", []),
            ("@@x and (@x)", ["x"]),
            ("Thanks @handle_ and @a.b.", ["handle_", "a.b"]),
            ("Meet @ 10:00, @... and @@coach_test", []),
            ("(@coach_test) «@coach_b»", ["coach_test", "coach_b"]),
        )
        for caption, expected in cases:
            self.assertEqual(transform.mentions(caption), expected, caption)

    def test_reels_keep_only_a_thumbnail_and_reels_off_the_feed_are_kept(self):
        by_id = {p["id"]: p for p in self.build()["posts"]}
        reel = by_id["17900000000000009"]
        self.assertEqual(reel["permalink"], "https://www.instagram.com/reel/FIXTURE0009/")
        self.assertEqual([(m["type"], m["url"]) for m in reel["media"]], [("video", None)])
        self.assertTrue(reel["media"][0]["thumbnailUrl"].startswith("images/17900000000000009-0-"))

    def test_video_without_a_thumbnail_is_skipped_with_a_warning(self):
        page = {"data": [{"id": "17900000000000077", "caption": "Reel", "media_type": "VIDEO", "media_product_type": "REELS",
                          "media_url": "https://scontent.cdninstagram.com/x.mp4", "permalink": "https://www.instagram.com/reel/NOTHUMB/",
                          "timestamp": "2026-12-21T06:00:00+0000"}]}
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(pages=[page])
        self.assertEqual(snapshot["posts"], [])
        self.assertIn("reel/NOTHUMB/ has no media that could be copied", stderr.getvalue())

    def test_stories_are_live_only_newest_first_with_their_pictures(self):
        stories = self.build()["stories"]
        self.assertEqual([s["id"] for s in stories], ["17950000000000001", "17950000000000002", "17950000000000003"])
        video, without_picture, image = stories
        self.assertEqual((video["type"], image["type"]), ("video", "image"))
        self.assertEqual(video["expiresAt"], "2026-12-22T08:15:00Z")
        for story in (video, image):
            self.assertEqual((story["thumbnailUrl"], story["width"], story["height"]),
                             (f"images/{STUB_NAME('story-' + story['id'])}", 1080, 1350), story["id"])
        self.assertEqual((without_picture["thumbnailUrl"], without_picture["width"], without_picture["height"]), (None, None, None))
        copied = [url.split("/")[-1].split("?")[0] for url in self.download.requested if "story" in url]
        self.assertEqual(copied, ["fixture_story_01_thumb.jpg", "fixture_story_03.jpg"], "no picture of an expired story")
        self.assertTrue(all(".mp4" not in url for url in self.download.requested), "videos are never downloaded")

    def test_joint_posts_carry_their_author_and_never_speak_for_the_club(self):
        store_notices = self.build()["notices"]
        snapshot = self.build(joint=[load("joint.json")])
        joint = {p["id"]: p for p in snapshot["posts"] if p.get("author")}
        reel, album = joint["17970000000000001"], joint["17970000000000002"]
        self.assertEqual((reel["author"], reel["kind"], reel["teamIds"]), ("coach_a_placeholder", "news", ["coach-a"]))
        self.assertEqual((album["author"], album["kind"], len(album["media"])), ("partner.fixture", "achievement", 2))
        page = load("joint.json")
        del page["data"][1]["children"]
        cover = next(p for p in self.build(joint=[page])["posts"] if p["id"] == album["id"])
        self.assertEqual(len(cover["media"]), 1, "without its pictures a set shows the cover")
        self.assertEqual(snapshot["notices"], store_notices, "a notice hashtag of somebody else makes no banner")
        dates = [p["publishedAt"] for p in snapshot["posts"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_odd_or_repeated_joint_posts_never_stop_the_snapshot(self):
        good, album = load("joint.json")["data"]
        own = load("media.json")["data"][0]
        odd = [{}, None, "text", {**good, "id": None}, {**good, "id": "1", "timestamp": "yesterday"}, {**good, "id": "2", "username": "a b"},
               {**good, "id": "3", "permalink": "http://example.org/p/A/"}, {**good, "id": "4", "media_type": "LIVE"}]
        pages = [{"data": [*odd, good, {**own, "username": "crossbee_fixture"}]}, {"data": [good, {**album, "children": None}]}, {"data": None}, []]
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(joint=pages)
        self.assertEqual(schema.validate(snapshot, SCHEMA) + transform.semantic_errors(snapshot), [])
        self.assertEqual([p["id"] for p in snapshot["posts"] if p.get("author")], [good["id"], album["id"]])
        self.assertIn(f"{len(odd)} joint posts left out", stderr.getvalue())

    def test_a_video_file_is_never_published_as_a_picture(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            store = images.ImageStore(Path(tmp) / "v1", lambda url: b"\x00\x00\x00\x20ftypisom")
            self.assertIsNone(store.host("https://scontent.cdninstagram.com/a.mp4", "post"))

    def test_a_joint_post_can_be_hidden_and_the_club_keeps_its_own_thirty(self):
        data = curated()
        data["hiddenPosts"].append({"post": "FIXTUREJOINT1"})
        page = load("joint.json")
        page["data"] += [{**page["data"][0], "id": f"9{n}", "permalink": f"https://www.instagram.com/reel/MORE{n}/"} for n in range(40)]
        posts = self.build(data=data, joint=[page])["posts"]
        self.assertNotIn("17970000000000001", [p["id"] for p in posts])
        self.assertEqual(sum(bool(p.get("author")) for p in posts), transform.MAX_JOINT_POSTS)
        self.assertEqual(sum(not p.get("author") for p in posts), len(self.build()["posts"]))

    def test_gym_pictures_come_from_posts_in_the_listed_order(self):
        data = curated()
        title = {"uk": "Зал", "en": "Gym"}
        data["gym"] = [{"id": "reel", "post": "FIXTURE0003", "title": title}, {"id": "gone", "post": "NOTTHERE", "title": title},
                       {"id": "photo", "post": "FIXTURE0002", "title": title}]
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            gym = self.build(data=data)["gym"]
        self.assertEqual(gym, [{"id": i, "title": title, "imageUrl": f"images/{STUB_NAME('gym-' + i)}", "width": 1080, "height": 1350}
                               for i in ("reel", "photo")])
        self.assertIn("gym gone: no picture from post NOTTHERE", stderr.getvalue())
        reel, carousel = (next(i for i in load("media.json")["data"] if transform.shortcode(i["permalink"]) == code)
                          for code in ("FIXTURE0003", "FIXTURE0002"))
        self.assertEqual(self.download.requested.count(reel["thumbnail_url"]), 2 + 1, "news, coach photo, gym")
        self.assertEqual(self.download.requested.count(carousel["children"]["data"][0]["media_url"]), 2, "news and gym: the first picture")

    def test_a_hidden_post_gives_no_gym_picture(self):
        data = curated()
        data["gym"] = [{"id": "reel", "post": "FIXTURE0003", "title": {"uk": "Зал", "en": "Gym"}}]
        data["hiddenPosts"] = [{"post": "FIXTURE0003"}]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.build(data=data)["gym"], [])

    def test_a_broken_story_never_stops_the_snapshot(self):
        page = load("stories.json")
        good = page["data"][0]
        page["data"] = [good, {"id": "1"}, {**good, "id": "2", "media_type": "CAROUSEL_ALBUM"}]
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            stories = self.build(stories=page, download=StubDownload(failing=("story",)))["stories"]
        self.assertEqual([(s["id"], s["thumbnailUrl"]) for s in stories], [(good["id"], None)])
        self.assertIn("2 stories left out", stderr.getvalue())

    def test_a_wrong_gym_entry_stops_the_build(self):
        for entry in ("text", {"id": "a", "title": "a", "post": "A"}, {"id": "a", "title": {"uk": "a", "en": "a"}}, {"id": "a", "title": {}, "post": "https://www.instagram.com/p/A/"}):
            data = curated()
            data["gym"] = [entry]
            with self.assertRaisesRegex(transform.CuratedError, r"gym\[0\]"):
                self.build(data=data)

    def test_no_stories_response_is_an_empty_list(self):
        snapshot = self.build(stories=None)
        self.assertEqual(snapshot["stories"], [])
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_unknown_telegram_is_published_as_null(self):
        data = curated()
        data["contacts"]["telegram"] = None
        snapshot = self.build(data=data)
        self.assertIsNone(snapshot["contacts"]["telegram"])
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_bio_that_matches_curated_json_is_quiet(self):
        self.assertEqual(transform.bio_mismatches(load("profile.json")["biography"], curated()), [])
        self.assertEqual(transform.bio_mismatches(None, curated()), [])
        self.assertEqual(transform.bio_mismatches("CrossFit у Луцьку", curated()), [])

    def test_bio_that_differs_warns_but_never_changes_the_snapshot(self):
        me = load("profile.json")
        me["biography"] = "Пн-Пт 08:00-22:00, Сб 09.00 – 18.00, Нд вихідний\nРецепція: 067 000 00 01"
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            snapshot = self.build(me=me)
        warnings = stderr.getvalue()
        self.assertIn("the phone in the Instagram bio differs from contacts.receptionPhone", warnings)
        self.assertIn("the Instagram bio says MONDAY 08:00–22:00, curated.json hours.weekly says 07:00–22:00", warnings)
        self.assertIn("the Instagram bio says SUNDAY closed, curated.json hours.weekly says 10:00–16:00", warnings)
        self.assertNotIn("SATURDAY", warnings)
        self.assertNotIn("067", warnings, "the bio phone itself is not logged")
        self.assertEqual(snapshot["contacts"]["receptionPhone"], "+380000000000")
        self.assertEqual(snapshot["hours"]["weekly"], curated()["hours"]["weekly"])

    def test_bio_is_read_for_the_cross_check_but_not_published(self):
        self.assertTrue(load("profile.json")["biography"])
        self.assertIsNone(self.build()["club"]["bio"])

    def test_bio_day_range_across_the_week_end(self):
        self.assertEqual(sorted(transform._bio_hours("Сб–Пн 10:00–14:00")), [0, 5, 6])

    def test_warnings_use_the_actions_format_on_github(self):
        with mock.patch.dict("os.environ", {"GITHUB_ACTIONS": "true"}), contextlib.redirect_stdout(io.StringIO()) as out:
            transform.warn("x")
        self.assertEqual(out.getvalue(), "::warning::x\n")

    def test_curated_only_snapshot_without_instagram(self):
        snapshot = self.build(me=None, pages=[])
        self.assertEqual(snapshot["source"], "curated")
        self.assertEqual(snapshot["posts"], [])
        self.assertEqual([n["id"] for n in snapshot["notices"]], ["new-coach", "water-maintenance"])
        self.assertEqual(snapshot["club"]["instagram"], "crossbee_placeholder")
        self.assertIsNone(snapshot["club"]["avatarUrl"])
        self.assertIsNone(snapshot["team"][0]["photoUrl"])
        self.assertEqual(schema.validate(snapshot, SCHEMA), [])

    def test_price_group_and_short_title_are_published_only_when_given(self):
        source = curated()
        grouped = {"id": "af", "title": {"uk": "Група: тест", "en": "Group: test"}, "priceUah": 11,
                   "group": "armed-forces", "shortTitle": {"uk": "Тест", "en": "Test"}}
        source["prices"] = [source["prices"][0], grouped]
        snapshot = transform.build_snapshot(source, None, [], lambda *args: None, NOW)
        self.assertEqual([p.get("group") for p in snapshot["prices"]], [None, "armed-forces"])
        self.assertEqual(snapshot["prices"][1]["shortTitle"], {"uk": "Тест", "en": "Test"})
        self.assertNotIn("shortTitle", snapshot["prices"][0])

    def test_past_hours_exceptions_are_dropped(self):
        data = curated()
        data["hours"]["exceptions"].append({"date": "2026-12-01", "closed": False, "open": "10:00", "close": "14:00", "note": None})
        snapshot = transform.build_snapshot(data, None, [], lambda url, stem: None, NOW)
        self.assertEqual([e["date"] for e in snapshot["hours"]["exceptions"]], ["2027-01-01"])


class SemanticErrorsTest(unittest.TestCase):
    def test_reports_duplicates_dangling_post_and_reversed_dates(self):
        snapshot = {
            "posts": [],
            "notices": [
                {"id": "a", "postId": "123", "startsOn": "2027-01-02", "endsOn": "2027-01-01"},
                {"id": "a", "postId": None, "startsOn": "2027-01-01", "endsOn": "2027-01-01"},
            ],
            "hours": {
                "weekly": [{"day": "MONDAY", "open": "22:00", "close": "07:00"}],
                "exceptions": [{"date": "2027-01-05", "closed": False, "open": "14:00", "close": "10:00", "note": None},
                               {"date": "2027-01-06", "closed": True, "note": None}],
            },
        }
        snapshot["team"] = [{"id": "coach-a"}]
        snapshot["posts"] = [{"id": "p1", "teamIds": ["coach-a", "coach-z"]}]
        snapshot["stories"] = [{"id": "s1", "publishedAt": "2026-12-21T10:00:00Z", "expiresAt": "2026-12-21T10:00:00Z"}]
        errors = transform.semantic_errors(snapshot)
        self.assertEqual(len(errors), 7, errors)
        self.assertIn("$.posts[p1]: teamIds ['coach-z'] are not in team", errors)
        self.assertIn("$.hours.exceptions: 2027-01-05 opens at or after it closes", errors)


class ImageSizeTest(unittest.TestCase):
    def test_png_and_jpeg(self):
        self.assertEqual(images.image_size(images.placeholder_png("x")), images.image_size(images.placeholder_png("x")))
        width, height = images.image_size(images.placeholder_png("seed"))
        self.assertEqual(width, 1080)
        self.assertIn(height, (1350, 1080, 566))
        from tests.support import fake_jpeg
        self.assertEqual(images.image_size(fake_jpeg(640, 800)), (640, 800))
        self.assertEqual(images.image_size(b"not an image"), (None, None))


if __name__ == "__main__":
    unittest.main()
