import contextlib
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from pipeline import build, facts
from tests.support import FIXTURES, ROOT, curated

WORKFLOW = ROOT / ".github" / "workflows" / "content.yml"


def moment(value: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def post(code: str, day: str, caption: str) -> dict:
    return {"id": code, "caption": caption, "permalink": f"https://www.instagram.com/p/{code}/", "timestamp": f"{day}T10:00:00+0000"}


class TopicsTest(unittest.TestCase):
    def test_hours_and_prices(self):
        for caption, expected in (
            ("Графік роботи тренажерної зони", "hours"),
            ("3 травня працюємо до 14:00", "hours"),
            ("У понеділок не працюємо", "hours"),
            ("Субота — вихідний день", "hours"),
            ("6 січня працюємо до 14", "hours"),
            ("Завтра працюватимемо з 9 до 13", "hours"),
            ("8 березня — вихідний", "hours"),
            ("Скорочений день: 24 грудня до 14:00", "hours"),
            ("Скорочені дні перед святом", "hours"),
            ("Працюємо до результату", ""),
            ("На вихідних відбувся турнір", ""),
            ("З 4 травня нові ціни", "prices"),
            ("Підвищення цін з 1 березня", "prices"),
            ("Оновлено ціни", "prices"),
            ("Ціни на абонементи в каруселі", "prices"),
            ("Сертифікат на річний абонемент — лише 9999 грн", "prices"),
            ("З 1 червня нові ціни та зміни у графіку", "hours and prices"),
            ("Вітаємо, 1 місце!", ""),
            ("Збираємо на дрон: 80 000 грн", ""),
            ("Наші цінності", ""),
            (None, ""),
        ):
            self.assertEqual(facts.topics(caption), expected, caption)


class CheckedUntilTest(unittest.TestCase):
    def test_a_day_is_its_first_minute_in_kyiv_and_a_time_is_utc(self):
        self.assertEqual(facts.checked_until("2026-12-30"), moment("2026-12-29T22:00:00Z"))
        self.assertEqual(facts.checked_until("2026-07-01"), moment("2026-06-30T21:00:00Z"))
        self.assertEqual(facts.checked_until("2026-12-30T08:15:00Z"), moment("2026-12-30T08:15:00Z"))
        for value in ("30.12.2026", "2026-02-30", "2026-12-30 08:15", "2026-12-30T08:15:00", 20261230, None):
            self.assertIsNone(facts.checked_until(value), value)


class PendingTest(unittest.TestCase):
    ITEMS = [
        post("OLD", "2026-12-19", "Нові ціни"),
        post("SAME_DAY", "2026-12-20", "Нові ціни"),
        post("HOURS", "2026-12-22", "Графік роботи залу #crossbee_notice"),
        post("PRICES", "2026-12-24", "Нові ціни"),
        post("OTHER", "2026-12-25", "Гарних свят!"),
    ]

    def test_only_newer_posts_about_hours_or_prices_newest_first(self):
        self.assertEqual([p.line() for p in facts.pending(self.ITEMS, facts.checked_until("2026-12-21"))], [
            "- 2026-12-24, prices: https://www.instagram.com/p/PRICES/",
            "- 2026-12-22, hours: https://www.instagram.com/p/HOURS/",
        ])
        self.assertEqual(facts.pending(self.ITEMS, facts.checked_until("2026-12-25")), [])

    def test_a_plain_day_still_lists_the_posts_of_that_day(self):
        self.assertIn("SAME_DAY", facts.pending(self.ITEMS, facts.checked_until("2026-12-20"))[-1].link)

    def test_the_day_shown_is_the_day_in_kyiv(self):
        late = dict(post("LATE", "2026-12-20", "Нові ціни"), timestamp="2026-12-20T22:30:00+0000")
        self.assertTrue(facts.pending([late], facts.checked_until("2026-12-21"))[0].line().startswith("- 2026-12-21, "))

    def test_the_time_in_the_issue_silences_the_listed_posts_and_no_later_one(self):
        first = post("FIRST", "2026-12-22", "Нові ціни")
        second = dict(post("SECOND", "2026-12-22", "Графік роботи залу"), timestamp="2026-12-22T10:00:01+0000")
        body = facts.issue_body(facts.pending([first], facts.checked_until("2026-12-20")), "2026-12-20")
        advised = facts.checked_until(re.search(r"set `factsCheckedOn` to `([^`]+)`", body).group(1))
        self.assertEqual(facts.pending([first], advised), [])
        self.assertEqual([p.link for p in facts.pending([first, second], advised)], [second["permalink"]], "the same day, later")

    def test_the_issue_says_which_posts_what_to_compare_and_how_to_silence_it(self):
        items = self.ITEMS + [post("NAMES", "2026-12-23", "Нові ціни, питайте @somebody")]
        body = facts.issue_body(facts.pending(items, facts.checked_until("2026-12-20")), "2026-12-20")
        for expected in ("(`2026-12-20`)", "https://www.instagram.com/p/PRICES/", "https://www.instagram.com/p/HOURS/",
                         "`hours.weekly`", "`prices`", "set `factsCheckedOn` to `2026-12-24T10:00:00Z`"):
            self.assertIn(expected, body)
        self.assertNotIn("@", body, "no captions: a handle would notify a stranger on GitHub")


class HighlightsTest(unittest.TestCase):
    LINK = "https://www.instagram.com/stories/highlights/1/"
    HIGHLIGHTS = {"checkedOn": "2027-01-01", "links": [LINK]}

    def test_due_after_a_month_and_the_line_stays_the_same(self):
        line = f"- 2027-01-31, highlight not compared for a month: {self.LINK}"
        for now, expected in (("2027-01-30T21:59:59Z", []), ("2027-01-30T22:00:00Z", [line]), ("2027-05-01T10:00:00Z", [line])):
            self.assertEqual(facts.highlights_due(self.HIGHLIGHTS, moment(now)), expected, now)

    def test_a_typing_mistake_never_turns_the_reminder_off_unnoticed(self):
        now = moment("2027-05-01T10:00:00Z")
        self.assertEqual(facts.highlights_due(None, now), [], "not set is a choice")
        for highlights in ({}, [self.LINK], {"links": [self.LINK]}, {"checkedOn": "01.02.2027", "links": [self.LINK]},
                           {"checkedOn": "2072-01-01", "links": [self.LINK]}, {"checkedOn": "2027-01-01"},
                           {"checkedOn": "2027-01-01", "links": None}):
            with self.assertRaises(ValueError, msg=highlights):
                facts.highlights_due(highlights, now)


class FactsCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_facts(self, checked_on="2026-12-16", raw=FIXTURES, highlights=None):
        data = curated()
        data["factsCheckedOn"] = checked_on
        data["highlights"] = highlights
        path, output = self.dir / "curated.json", self.dir / "output"
        path.write_text(json.dumps(data), encoding="utf-8")
        output.write_text("", encoding="utf-8")
        with mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(output)}), \
                contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()) as stderr:
            build.main(["facts", "--curated", str(path), "--raw", str(raw)])
        text = output.read_text(encoding="utf-8")
        outputs = dict(re.findall(r"^(\w+)<<END_OF_\1\n(.*?)\nEND_OF_\1$", text, re.MULTILINE | re.DOTALL))
        return outputs, stdout.getvalue() + stderr.getvalue()

    def test_passes_the_posts_and_the_issue_text_on(self):
        outputs, _ = self.run_facts()
        self.assertEqual(outputs["checked"], "true")
        self.assertEqual(outputs["posts"], "- 2026-12-20, hours: https://www.instagram.com/p/FIXTURE0002/")
        self.assertIn(outputs["posts"], outputs["body"])

    def test_nothing_pending_is_not_the_same_as_not_checked(self):
        self.assertEqual(self.run_facts("2026-12-20T16:00:00Z")[0], {"checked": "true", "posts": "", "body": ""})
        self.assertEqual(self.run_facts(raw=self.dir / "no-instagram")[0], {}, "a curated-only run must not close the issue")
        self.assertEqual(self.run_facts(None)[0], {})

    def test_old_highlights_join_the_posts_or_come_alone(self):
        old = {"checkedOn": "2026-09-01", "links": [HighlightsTest.LINK]}
        line = f"- 2026-10-01, highlight not compared for a month: {HighlightsTest.LINK}"
        both, _ = self.run_facts(highlights=old)
        self.assertEqual(both["posts"].splitlines(), ["- 2026-12-20, hours: https://www.instagram.com/p/FIXTURE0002/", line])
        self.assertIn("`factsCheckedOn`", both["body"])
        alone, _ = self.run_facts("2026-12-20T16:00:00Z", highlights=old)
        self.assertEqual(alone["posts"], line)
        self.assertNotIn("`factsCheckedOn`", alone["body"])
        self.assertIn("set `highlights.checkedOn`", alone["body"])

    def test_wrong_highlights_warn_and_the_posts_are_still_listed(self):
        outputs, printed = self.run_facts(highlights={"checkedOn": "01.02.2027", "links": [HighlightsTest.LINK]})
        self.assertEqual(outputs["posts"], "- 2026-12-20, hours: https://www.instagram.com/p/FIXTURE0002/")
        self.assertIn("nobody is reminded", printed)

    def test_a_wrong_date_warns_and_never_fails(self):
        for value in ("30.12.2026", "2999-01-01", 20261230):
            outputs, printed = self.run_facts(value)
            self.assertEqual(outputs, {})
            self.assertIn("is not a past day like 2026-12-30 or a time like", printed)

    def test_hidden_posts_are_compared_too(self):
        outputs, _ = self.run_facts("2026-11-17")
        self.assertIn("/p/FIXTURE0010/", outputs["posts"])


FAKE_GH = """#!/bin/sh
# Stands in for gh: writes down what it is asked and answers from files.
{ for a in "$@"; do printf '%s\\n' "$a"; done; echo ---; } >> "$FAKE/calls"
case "$*" in
  *issues?state=open*) cat "$FAKE/number" ;;
  *PATCH*) ;;
  api*) cat "$FAKE/body" ;;
esac
"""


@unittest.skipUnless(shutil.which("bash"), "the workflow script needs bash")
class IssueStepTest(unittest.TestCase):
    """Runs the script of the job facts-alarm with a stand-in for gh."""
    A = "- 2026-12-22, hours: https://www.instagram.com/p/AAA/"
    B = "- 2026-12-24, prices: https://www.instagram.com/p/BBB/"

    def run_step(self, posts, number="", listed=""):
        step = WORKFLOW.read_text(encoding="utf-8").split("- name: Open, update or close the issue\n")[1]
        script = textwrap.dedent(step.split("run: |\n")[1])
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp)
            (fake / "gh").write_text(FAKE_GH, encoding="utf-8")
            (fake / "gh").chmod(0o755)
            (fake / "number").write_text(number, encoding="utf-8")
            (fake / "body").write_text(listed, encoding="utf-8")
            (fake / "calls").write_text("", encoding="utf-8")
            env = {"PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}", "FAKE": tmp, "GITHUB_REPOSITORY": "example/repo",
                   "ISSUE_TITLE": "Title", "POSTS": "\n".join(posts), "BODY": "\n".join(["Body:", *posts]) if posts else ""}
            subprocess.run(["bash", "-e", "-c", script], env=env, check=True, capture_output=True, timeout=30)
            calls = (fake / "calls").read_text(encoding="utf-8").split("---\n")[:-1]
        self.assertIn("issues?state=open&creator=github-actions%5Bbot%5D", calls[0])
        return [call for call in calls[1:] if "PATCH" in call or call.startswith("issue\n")]

    def test_opens_one_issue(self):
        calls = self.run_step([self.A])
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("issue\ncreate\n"))
        self.assertIn(self.A, calls[0])

    def test_stays_quiet_while_the_same_posts_are_pending(self):
        self.assertEqual(self.run_step([self.A], number="7", listed=f"Body:\n{self.A}"), [])

    def test_comments_only_on_the_post_that_joined(self):
        comment, edit = self.run_step([self.B, self.A], number="7", listed=f"Body:\n{self.A}")
        self.assertTrue(comment.startswith("issue\ncomment\n7\n"))
        self.assertIn(self.B, comment)
        self.assertNotIn(self.A, comment)
        self.assertIn("PATCH", edit)
        self.assertIn(f"body=Body:\n{self.B}\n{self.A}", edit)

    def test_a_post_that_leaves_the_list_only_updates_the_text(self):
        calls = self.run_step([self.B], number="7", listed=f"Body:\n{self.B}\n{self.A}")
        self.assertEqual(len(calls), 1)
        self.assertIn("PATCH", calls[0])

    def test_closes_the_issue_when_nothing_is_pending(self):
        calls = self.run_step([], number="7")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("issue\nclose\n7\n"))
        self.assertEqual(self.run_step([]), [])

    def test_the_alarm_cannot_stop_publishing(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        look = workflow.split("- name: Look for new posts about hours or prices\n")[1].split("\n\n")[0]
        self.assertIn("continue-on-error: true", look)
        deploy, alarm = workflow.split("\n  deploy:\n")[1].split("\n  facts-alarm:\n")
        self.assertIn("needs: build\n", deploy)
        self.assertNotIn("issues: write", deploy)
        self.assertEqual(re.findall(r"^      ([\w-]+): (?:write|read)$", alarm, re.MULTILINE), ["issues"])


if __name__ == "__main__":
    unittest.main()
