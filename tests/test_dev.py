import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import build, graph, images
from tests.support import fake_jpeg, load

FAKE_TOKEN = "EAAFAKE_TOKEN_FOR_TESTS"
IG = "17841400000000000"


class DevCommandTest(unittest.TestCase):
    """`dev` with the Graph API and image downloads stubbed: fixtures only, no network."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.properties = self.dir / "local.properties"
        self.properties.write_text(
            f"# comment\nsdk.dir=/nowhere\ngithub.token = other\ninstagram.token={FAKE_TOKEN}\n", encoding="utf-8")
        self.out = self.dir / "dev-content"
        self.tokens = []
        self.downloads = []

    def fetcher(self, name):
        def fetch(token, ig_user_id, **kwargs):
            self.tokens.append((token, ig_user_id))
            return load(name)
        return fetch

    def download(self, url):
        self.downloads.append(url)
        return fake_jpeg(1440, 1800)

    def run_dev(self, *extra, env=None, fetch_error=None):
        patches = [
            mock.patch.dict("os.environ", env or {}, clear=True),
            mock.patch.object(graph, "fetch_profile", side_effect=fetch_error or self.fetcher("profile.json")),
            mock.patch.object(graph, "fetch_media_pages",
                              side_effect=lambda token, ig, **kw: [self.fetcher("media.json")(token, ig),
                                                                    self.fetcher("media-page-2.json")(token, ig)]),
            mock.patch.object(graph, "fetch_stories", side_effect=self.fetcher("stories.json")),
            mock.patch.object(graph, "fetch_joint_pages", side_effect=graph.GraphError("HTTP 400: (#10) no permission", 10)),
            mock.patch.object(images, "download", side_effect=self.download),
            mock.patch.object(images, "resize", side_effect=lambda data: fake_jpeg(1080, 1350)),
        ]
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            stdout = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stderr = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            build.main(["dev", "--local-properties", str(self.properties), "--out", str(self.out), *extra])
        return stdout.getvalue() + stderr.getvalue()

    def test_writes_a_valid_snapshot_with_resized_images_from_the_token_in_local_properties(self):
        output = self.run_dev("--ig-user-id", IG)
        snapshot_path = self.out / "v1" / "snapshot.json"
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        self.assertEqual(build.check(snapshot), [])
        self.assertEqual(snapshot["source"], "instagram")
        self.assertTrue(snapshot["posts"])
        self.assertEqual({t for t in self.tokens}, {(FAKE_TOKEN, IG)})
        for post in snapshot["posts"]:
            for media in post["media"]:
                self.assertEqual((media["width"], media["height"]), (1080, 1350))
                self.assertTrue((self.out / "v1" / (media["url"] or media["thumbnailUrl"])).is_file())
        self.assertNotIn(b"\r\n", snapshot_path.read_bytes())
        self.assertIn("valid;", output)
        self.assertNotIn(FAKE_TOKEN, output)
        self.assertFalse(any(FAKE_TOKEN in url for url in self.downloads))

    def test_ig_user_id_comes_from_the_environment(self):
        self.run_dev(env={"IG_USER_ID": IG})
        self.assertEqual(self.tokens[0], (FAKE_TOKEN, IG))

    def test_a_second_run_drops_images_of_the_first(self):
        stale = self.out / "v1" / "images" / "stale.jpg"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"old")
        self.run_dev("--ig-user-id", IG)
        self.assertFalse(stale.exists())

    def test_refuses_without_token_or_user_id_and_reports_graph_errors_without_the_token(self):
        for setup, extra, expected in (
            (lambda: self.properties.write_text("sdk.dir=/x\n", encoding="utf-8"), ("--ig-user-id", IG),
             "has no instagram.token"),
            (lambda: None, (), "--ig-user-id or set IG_USER_ID"),
            (lambda: self.properties.unlink(), ("--ig-user-id", IG), "not found"),
        ):
            with self.subTest(expected=expected):
                self.setUp()
                setup()
                with self.assertRaises(SystemExit) as raised:
                    self.run_dev(*extra)
                self.assertIn(expected, str(raised.exception.code))
        self.setUp()
        with self.assertRaises(SystemExit) as raised:
            self.run_dev("--ig-user-id", IG, fetch_error=graph.GraphError("HTTP 400: Invalid OAuth access token"))
        self.assertIn("Instagram fetch FAILED: HTTP 400", str(raised.exception.code))
        self.assertNotIn(FAKE_TOKEN, str(raised.exception.code))
        self.assertFalse((self.out / "v1" / "snapshot.json").exists())


class ResizeTest(unittest.TestCase):
    def test_narrow_images_are_untouched_and_wide_ones_go_through_sips(self):
        calls = []
        narrow = fake_jpeg(1080, 1350)
        self.assertIs(images.resize(narrow, run=calls.append, tool="sips"), narrow)
        self.assertEqual(calls, [])

        def fake_sips(command):
            calls.append(command)
            Path(command[-1]).write_bytes(fake_jpeg(1080, 1350))

        resized = images.resize(fake_jpeg(1440, 1800), run=fake_sips, tool="sips")
        self.assertEqual(images.image_size(resized), (1080, 1350))
        self.assertEqual(calls[0][:3], ["sips", "--resampleWidth", "1080"])

    def test_mogrify_writes_the_scaled_jpeg_where_it_is_read_from(self):
        calls = []

        def fake_mogrify(command):
            calls.append(command)
            folder, source = Path(command[command.index("-path") + 1]), Path(command[-1])
            (folder / f"{source.stem}.jpg").write_bytes(fake_jpeg(1080, 1350))

        resized = images.resize(fake_jpeg(1440, 1800), run=fake_mogrify, tool="/usr/bin/mogrify")
        self.assertEqual(images.image_size(resized), (1080, 1350))
        self.assertEqual(calls[0][:5], ["/usr/bin/mogrify", "-resize", "1080x", "-format", "jpg"])

    def test_without_a_tool_or_when_it_fails_the_original_is_kept(self):
        wide = fake_jpeg(1440, 1800)
        with mock.patch("shutil.which", return_value=None), contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertIs(images.resize(wide), wide)
        self.assertIn("neither sips nor mogrify found", stderr.getvalue())

        def failing(command):
            raise OSError("boom")

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIs(images.resize(wide, run=failing, tool="sips"), wide)


class ReadPropertyTest(unittest.TestCase):
    def test_reads_equals_and_colon_forms_and_skips_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.properties"
            path.write_text("#instagram.token=commented\n! also\na.b : 1\ninstagram.token= x=y \n", encoding="utf-8")
            self.assertEqual(build.read_property(path, "instagram.token"), "x=y")
            self.assertEqual(build.read_property(path, "a.b"), "1")
            self.assertEqual(build.read_property(path, "missing"), "")


if __name__ == "__main__":
    unittest.main()
