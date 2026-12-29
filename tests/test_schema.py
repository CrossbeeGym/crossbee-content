import copy
import tempfile
import unittest
from pathlib import Path

from pipeline import images, schema, transform
from tests.support import SCHEMA, StubDownload, curated, load
from tests.test_transform import NOW


def valid_snapshot() -> dict:
    tmp = tempfile.TemporaryDirectory()
    store = images.ImageStore(Path(tmp.name), StubDownload())
    snapshot = transform.build_snapshot(curated(), load("profile.json"), [load("media.json"), load("media-page-2.json")], store.host, NOW,
                                        stories_page=load("stories.json"))
    tmp.cleanup()
    return snapshot


class SchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = valid_snapshot()

    def errors_after(self, change) -> list:
        snapshot = copy.deepcopy(self.base)
        change(snapshot)
        return schema.validate(snapshot, SCHEMA)

    def test_base_is_valid(self):
        self.assertEqual(schema.validate(self.base, SCHEMA), [])

    def test_snapshots_from_before_stories_and_team_ids_stay_valid(self):
        def drop(s):
            del s["stories"]
            for post in s["posts"]:
                del post["teamIds"]
        self.assertTrue(self.base["stories"])
        self.assertEqual(self.errors_after(drop), [])

    def test_snapshots_from_before_the_price_date_and_the_route_video_stay_valid(self):
        def drop(s):
            del s["pricesValidFrom"], s["contacts"]["routeVideoUrl"]
        self.assertEqual(self.errors_after(drop), [])

    def test_story_without_expiry_is_invalid(self):
        self.assertTrue(self.errors_after(lambda s: s["stories"][0].pop("expiresAt")))

    def test_russian_is_never_allowed(self):
        errors = self.errors_after(lambda s: s["rules"][0]["answer"].update(ru="..."))
        self.assertTrue(any("unexpected property 'ru'" in e for e in errors), errors)

    def test_curated_text_needs_english_but_notice_text_does_not(self):
        self.assertTrue(self.errors_after(lambda s: s["prices"][0]["title"].pop("en")))
        self.assertEqual(self.errors_after(lambda s: s["notices"][0]["text"].pop("en")), [])

    def test_price_group_is_optional_and_only_a_known_one(self):
        def group(value):
            return lambda s: s["prices"][0].update(group=value, shortTitle={"uk": "Тест", "en": "Test"})
        self.assertNotIn("group", self.base["prices"][0])
        self.assertEqual(self.errors_after(group("armed-forces")), [])
        self.assertTrue(self.errors_after(group("students")))

    def test_open_hours_exception_needs_times(self):
        def change(s):
            s["hours"]["exceptions"][0]["closed"] = False
        self.assertTrue(any("missing 'open'" in e for e in self.errors_after(change)))

    def test_video_needs_a_thumbnail_and_image_needs_a_url(self):
        def no_thumbnail(s):
            s["posts"][1]["media"][2]["thumbnailUrl"] = None
        def no_url(s):
            s["posts"][0]["media"][0]["url"] = None
        self.assertTrue(self.errors_after(no_thumbnail))
        self.assertTrue(self.errors_after(no_url))

    def test_formats_patterns_and_types(self):
        cases = [
            lambda s: s["contacts"].update(receptionPhone="0000000000"),
            lambda s: s["notices"][0].update(startsOn="2026-02-30"),
            lambda s: s["posts"][0].update(publishedAt="2026-12-21 05:30"),
            lambda s: s["posts"][0]["media"][0].update(url="http://insecure.example/x.jpg"),
            lambda s: s["hours"]["weekly"][0].update(open="7:00"),
            lambda s: s["prices"][0].update(priceUah=True),
            lambda s: s.update(schemaVersion=2),
            lambda s: s.update(extra=1),
            lambda s: s["posts"][0].update(kind="reel"),
            lambda s: s["team"][0].update(instagram="@coach"),
            lambda s: s.update(pricesValidFrom="04.05.2026"),
            lambda s: s.update(pricesValidFrom="2026-02-30"),
            lambda s: s["contacts"].update(routeVideoUrl="http://insecure.example/video"),
            lambda s: s["contacts"].update(routeVideoUrl=""),
        ]
        for index, change in enumerate(cases):
            self.assertTrue(self.errors_after(change), f"case {index} should fail")

    def test_unknown_keyword_is_refused(self):
        with self.assertRaises(schema.SchemaError):
            schema.validate("x", {"type": "string", "maxLength": 3})


if __name__ == "__main__":
    unittest.main()
