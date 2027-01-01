import io
import socket
import unittest
import urllib.error
import urllib.parse
from unittest import mock

from pipeline import graph
from tests.support import load

IG = "17841400000000000"


class FakeGraph:
    """Maps request URLs to fixture files and records them."""

    def __init__(self, permissions=("instagram_basic", "public_profile"), debug=None, page_token=False):
        self.urls = []
        self.permissions = permissions
        self.debug = debug  # None: Meta refuses to inspect the token
        self.page_token = page_token

    def __call__(self, url: str) -> dict:
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        query = urllib.parse.parse_qs(parsed.query)
        path = parsed.path.removeprefix(f"/{graph.API_VERSION}/")
        if path == IG:
            return load("profile.json")
        if path == f"{IG}/media":
            return load("media-page-2.json") if "after" in query else load("media.json")
        if path == f"{IG}/collaborative_media":
            return load("joint.json")
        if path == f"{IG}/stories":
            return load("stories.json")
        if path == "me/permissions" and self.page_token:
            raise graph.GraphError("HTTP 400: (#100) Tried accessing nonexisting field (permissions)", 100)
        if path == "me/permissions":
            return {"data": [{"permission": p, "status": "granted"} for p in self.permissions]
                    + [{"permission": "pages_show_list", "status": "declined"}]}
        if path == "debug_token":
            if self.debug is None:
                raise graph.GraphError("HTTP 400: (#100) You must provide an app access token", 100)
            return {"data": self.debug}
        if path == "oauth/access_token":
            return {"access_token": "NEW_FAKE", "token_type": "bearer", "expires_in": 5183944}
        raise AssertionError(f"unexpected request {parsed.path}")

    def query(self, index: int) -> dict:
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.urls[index]).query)


class GraphTest(unittest.TestCase):
    def test_every_call_goes_to_graph_facebook_com_under_the_configured_account(self):
        fake = FakeGraph()
        graph.fetch_profile("TOKEN", IG, get=fake)
        graph.fetch_media_pages("TOKEN", IG, get=fake)
        graph.fetch_joint_pages("TOKEN", IG, get=fake)
        graph.fetch_stories("TOKEN", IG, get=fake)
        for url in fake.urls[:2] + fake.urls[3:]:  # the second media page is Meta's own paging link
            self.assertTrue(url.startswith(f"https://graph.facebook.com/{graph.API_VERSION}/{IG}"), url)
        self.assertEqual(fake.query(0)["fields"], [graph.PROFILE_FIELDS])
        self.assertEqual(fake.query(-1)["fields"], [graph.STORY_FIELDS])
        self.assertTrue({"media_url", "thumbnail_url"} <= set(graph.STORY_FIELDS.split(",")), "the pictures of stories")

    def test_joint_posts_keep_the_first_page_when_the_next_fails(self):
        answers = iter([{"data": [1], "paging": {"next": "https://graph.facebook.com/next"}}, graph.GraphError("timeout")])

        def get(url):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.assertEqual([page["data"] for page in graph.fetch_joint_pages("TOKEN", IG, get=get)], [[1]])

    def test_media_follows_paging_next_until_the_last_page(self):
        fake = FakeGraph()
        pages = graph.fetch_media_pages("TOKEN", IG, get=fake)
        self.assertEqual(len(pages), 2)
        self.assertEqual(sum(len(p["data"]) for p in pages), 12)
        self.assertEqual(fake.query(0)["fields"], [graph.MEDIA_FIELDS])
        self.assertEqual(fake.query(0)["access_token"], ["TOKEN"])
        self.assertIn("is_shared_to_feed", graph.MEDIA_FIELDS)

    def test_media_stops_at_max_pages(self):
        self.assertEqual(len(graph.fetch_media_pages("TOKEN", IG, get=FakeGraph(), max_pages=1)), 1)

    def test_errors_do_not_carry_the_token(self):
        def failing(url):
            raise graph.GraphError("HTTP 400: Error validating access token", 190)
        with self.assertRaises(graph.GraphError) as raised:
            graph.fetch_profile("SECRET_TOKEN", IG, get=failing)
        self.assertNotIn("SECRET_TOKEN", str(raised.exception))

    def test_scrub_removes_the_token_from_paging_links(self):
        page = graph.scrub(load("media.json"))
        self.assertNotIn("FAKE_TOKEN_NEVER_REAL", page["paging"]["next"])
        self.assertIn("access_token=REDACTED", page["paging"]["next"])
        self.assertIn("after=QVFIUmZAKRV9maXh0dXJlX2FmdGVyZAZDZD", page["paging"]["next"])

    def test_read_timeout_and_bad_bodies_become_one_line_errors(self):
        class SlowResponse(io.BytesIO):
            def read(self, *args):
                raise socket.timeout("timed out")

        cases = [
            (SlowResponse(), f"network error: {socket.timeout.__name__}"),  # "TimeoutError" since Python 3.10
            (io.BytesIO(b"<html>not json</html>"), "network error: JSONDecodeError"),
        ]
        for response, expected in cases:
            with mock.patch("urllib.request.urlopen", return_value=response):
                with self.assertRaises(graph.GraphError) as raised:
                    graph.get_json("https://graph.facebook.com/x?access_token=SECRET")
            self.assertEqual(str(raised.exception), expected)
            self.assertNotIn("SECRET", str(raised.exception))

    def test_http_error_with_a_non_object_body(self):
        error = urllib.error.HTTPError("https://x", 500, "boom", {}, io.BytesIO(b'["not", "an object"]'))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(graph.GraphError) as raised:
                graph.get_json("https://graph.facebook.com/x")
        self.assertEqual(str(raised.exception), "HTTP 500: no message")


class TokenHealthTest(unittest.TestCase):
    def test_a_token_that_may_not_inspect_itself_has_unknown_expiry(self):
        self.assertEqual(graph.check_token("TOKEN", IG, get=FakeGraph()),
                         {"username": "crossbee_fixture", "expires_at": None, "data_access_expires_at": None})

    def test_a_token_inspects_itself_without_an_app_token(self):
        fake = FakeGraph(debug={"is_valid": True, "expires_at": 1800000000, "data_access_expires_at": 1800500000,
                                "scopes": ["instagram_basic"]})
        self.assertEqual(graph.check_token("TOKEN", IG, get=fake), {
            "username": "crossbee_fixture", "expires_at": 1800000000, "data_access_expires_at": 1800500000})
        self.assertEqual((fake.query(0)["input_token"], fake.query(0)["access_token"]), (["TOKEN"], ["TOKEN"]))

    def test_page_token_is_checked_by_its_scopes(self):
        debug = {"type": "PAGE", "is_valid": True, "expires_at": 0, "data_access_expires_at": 1800500000}
        healthy = FakeGraph(page_token=True, debug={**debug, "scopes": ["pages_show_list", "instagram_basic"]})
        self.assertEqual(graph.check_token("TOKEN", IG, get=healthy)["expires_at"], 0)
        with self.assertRaises(graph.GraphError) as raised:
            graph.check_token("TOKEN", IG, get=FakeGraph(page_token=True, debug={**debug, "scopes": ["pages_show_list"]}))
        self.assertIn("lacks instagram_basic", str(raised.exception))

    def test_a_token_that_reports_itself_invalid_fails(self):
        with self.assertRaises(graph.GraphError) as raised:
            graph.check_token("TOKEN", IG, get=FakeGraph(debug={"is_valid": False, "scopes": ["instagram_basic"]}))
        self.assertIn("not valid", str(raised.exception))

    def test_missing_permission_fails(self):
        with self.assertRaises(graph.GraphError) as raised:
            graph.check_token("TOKEN", IG, get=FakeGraph(permissions=("public_profile",)))
        self.assertIn("lacks instagram_basic", str(raised.exception))

    def test_wrong_account_id_fails(self):
        with self.assertRaises(graph.GraphError):
            graph.check_token("TOKEN", "17841499999999999", get=lambda url: {"id": "1", "data": {
                "is_valid": True, "scopes": ["instagram_basic"]}})

    def test_app_token_reads_the_expiry(self):
        never = FakeGraph(debug={"is_valid": True, "expires_at": 0})
        self.assertEqual(graph.check_token("TOKEN", IG, get=never, app_token="1|S")["expires_at"], 0)
        self.assertEqual((never.query(0)["input_token"], never.query(0)["access_token"]), (["TOKEN"], ["1|S"]))
        with self.assertRaises(graph.GraphError):
            graph.check_token("TOKEN", IG, get=FakeGraph(debug={"is_valid": False}), app_token="1|S")

    def test_refresh_uses_the_system_user_exchange(self):
        fake = FakeGraph()
        self.assertEqual(graph.refresh_token("OLD", "APP", "SECRET", get=fake)["access_token"], "NEW_FAKE")
        query = fake.query(0)
        self.assertEqual(query["grant_type"], ["fb_exchange_token"])
        self.assertEqual(query["set_token_expires_in_60_days"], ["true"])
        self.assertEqual(query["fb_exchange_token"], ["OLD"])
        with self.assertRaises(graph.GraphError):
            graph.refresh_token("OLD", "APP", "SECRET", get=lambda url: {"error": {}})


if __name__ == "__main__":
    unittest.main()
