import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import build, graph, images, transform
from tests.support import FIXTURES, curated, fake_jpeg, without_placeholders

FIXTURE_CURATED = str(FIXTURES / "curated.json")
NOW = "2026-12-21T10:00:00Z"


def run(*argv):
    with contextlib.redirect_stdout(io.StringIO()) as stdout:
        build.main(list(argv))
    return stdout.getvalue()


class BuildCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def write_curated(self, data) -> str:
        path = self.out / "curated.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_fixture_build_writes_snapshot_and_images_that_validate(self):
        run("build", "--curated", FIXTURE_CURATED, "--raw", str(FIXTURES), "--out", str(self.out), "--now", NOW,
            "--source", "fixture", "--placeholder-images")
        snapshot_path = self.out / "v1" / "snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["source"], "fixture")
        for post in snapshot["posts"]:
            for media in post["media"]:
                self.assertTrue((self.out / "v1" / (media["url"] or media["thumbnailUrl"])).is_file())
        self.assertEqual(len(snapshot["stories"]), 3, "the fourth fixture story is older than 24 hours")
        self.assertNotIn(b"\r\n", snapshot_path.read_bytes())
        self.assertIn("valid against", run("validate", str(snapshot_path)))

    def test_a_published_build_scales_the_pictures(self):
        with mock.patch.object(images, "download", side_effect=lambda url: fake_jpeg(1440, 1800)), \
                mock.patch.object(images, "resize", side_effect=lambda data: fake_jpeg(1080, 1350)):
            run("build", "--curated", self.write_curated(without_placeholders(curated())), "--raw", str(FIXTURES),
                "--out", str(self.out), "--now", NOW)
        snapshot = json.loads((self.out / "v1" / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["source"], "instagram")
        self.assertEqual({media["width"] for post in snapshot["posts"] for media in post["media"]}, {1080})

    def test_without_raw_responses_the_snapshot_is_curated_only(self):
        run("build", "--curated", self.write_curated(without_placeholders(curated())), "--out", str(self.out), "--now", NOW)
        snapshot = json.loads((self.out / "v1" / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["source"], "curated")

    def test_the_privacy_policy_goes_out_with_every_build(self):
        run("build", "--curated", self.write_curated(without_placeholders(curated())), "--out", str(self.out), "--now", NOW)
        page = (self.out / "privacy" / "index.html").read_text(encoding="utf-8")
        for language in ("uk", "en"):
            self.assertIn(f'<section id="{language}" lang="{language}">', page)
        for loaded in ("<script", "<img", "<link", "<iframe", "@import", "url("):
            self.assertNotIn(loaded, page, "the page that promises no tracking must load nothing from elsewhere")

    def test_placeholders_block_a_published_build_but_not_a_fixture_build(self):
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stdout(io.StringIO()):
            build.main(["build", "--curated", FIXTURE_CURATED, "--out", str(self.out), "--now", NOW])
        message = str(raised.exception.code)
        self.assertIn("contacts.receptionPhone is +380000000000", message)
        self.assertIn("contacts.location is 0,0", message)
        self.assertIn("team[0].role.uk says placeholder", message)
        self.assertFalse((self.out / "v1" / "snapshot.json").exists())
        run("build", "--curated", FIXTURE_CURATED, "--out", str(self.out), "--now", NOW, "--source", "fixture")

    def test_curated_notice_without_english_is_refused(self):
        data = without_placeholders(curated())
        del data["notices"][0]["text"]["en"]
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stdout(io.StringIO()):
            build.main(["build", "--curated", self.write_curated(data), "--out", str(self.out), "--now", NOW])
        self.assertIn("notices[new-coach]: text needs en", str(raised.exception.code))

    def test_fixture_placeholders_are_all_detected_by_the_swap(self):
        self.assertTrue(transform.placeholder_markers(curated()))
        self.assertEqual(transform.placeholder_markers(without_placeholders(curated())), [])

    def test_raw_pages_are_read_in_page_order(self):
        _, pages, stories = build.read_raw(FIXTURES)
        self.assertEqual(pages[0]["data"][0]["id"], "17900000000000001")
        self.assertNotIn("next", pages[-1]["paging"])
        self.assertEqual(len(stories["data"]), 4)


class TokenCommandsTest(unittest.TestCase):
    ENV = {"IG_ACCESS_TOKEN": "TOKEN", "IG_USER_ID": "17841400000000000"}

    def check(self, result=None, error=None, env=None, argv=()):
        side_effect = error or (lambda *args, **kwargs: result)
        with mock.patch.dict("os.environ", env or self.ENV, clear=True), \
                mock.patch.object(graph, "check_token", side_effect=side_effect) as check_token:
            output = run("check-token", *argv)
        return output, check_token

    def test_healthy_never_expiring_token(self):
        output, _ = self.check({"username": "crossbee_fixture", "expires_at": 0})
        self.assertIn("token OK: reads @crossbee_fixture, never expires", output)

    def test_app_secret_is_passed_as_an_app_token(self):
        env = {**self.ENV, "META_APP_ID": "123", "META_APP_SECRET": "S"}
        _, check_token = self.check({"username": "x", "expires_at": 0}, env=env)
        self.assertEqual(check_token.call_args.kwargs["app_token"], "123|S")

    def test_failures_and_close_expiry_exit_non_zero(self):
        soon = int((datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=5)).timestamp())
        for kwargs, expected in (
            ({"error": graph.GraphError("HTTP 400: Error validating access token")}, "Error validating access token"),
            ({"result": {"username": "x", "expires_at": soon}}, "refresh it or generate a new one"),
        ):
            with self.assertRaises(SystemExit) as raised:
                self.check(**kwargs)
            self.assertIn("token health check FAILED", str(raised.exception.code))
            self.assertIn(expected, str(raised.exception.code))

    def test_data_access_end_fails_only_in_the_weeks_before_it(self):
        def result(days):
            moment = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days, hours=1)
            return {"username": "x", "expires_at": 0, "data_access_expires_at": int(moment.timestamp())}
        self.assertIn("never expires, data access until", self.check(result(60))[0])
        self.assertIn("but the account still reads", self.check(result(-3))[0])
        with self.assertRaises(SystemExit) as raised:
            self.check(result(5))
        self.assertIn("data access ends", str(raised.exception.code))

    def test_missing_ig_user_id_is_refused(self):
        with self.assertRaises(SystemExit) as raised:
            self.check({"username": "x", "expires_at": 0}, env={"IG_ACCESS_TOKEN": "TOKEN"})
        self.assertIn("IG_USER_ID", str(raised.exception.code))

    def test_check_reads_the_refreshed_token_file_when_it_exists(self):
        healthy = {"username": "x", "expires_at": 0}
        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "ig-token"
            _, check_token = self.check(healthy, argv=("--token-file", str(token_file)))
            self.assertEqual(check_token.call_args.args[0], "TOKEN")
            token_file.write_text("REFRESHED\n", encoding="utf-8")
            _, check_token = self.check(healthy, argv=("--token-file", str(token_file)))
            self.assertEqual(check_token.call_args.args[0], "REFRESHED")

    def test_workflow_refreshes_before_the_expiry_check(self):
        # PIPE-1: check-token fails 14 days before expiry, so a refresh after it never ran for a token close to its end.
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "token-health.yml").read_text(
            encoding="utf-8")
        steps = {block.split("\n", 1)[0].strip(): block for block in workflow.split("      - name: ")[1:]}
        names = list(steps)
        self.assertLess(names.index("Refresh the Instagram token"), names.index("Check the Instagram token"))
        check_step = steps["Check the Instagram token"]
        self.assertIn("always()", check_step)
        self.assertIn('--token-file "$RUNNER_TEMP/ig-token"', check_step)
        self.assertIn('--out "$RUNNER_TEMP/ig-token"', steps["Refresh the Instagram token"])

    def test_refresh_needs_the_app_secret(self):
        with mock.patch.dict("os.environ", self.ENV, clear=True), self.assertRaises(SystemExit) as raised:
            run("refresh-token", "--out", "unused")
        self.assertIn("META_APP_SECRET", str(raised.exception.code))


if __name__ == "__main__":
    unittest.main()
