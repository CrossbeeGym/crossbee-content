"""Command line: fetch | build | facts | dev | validate | check-token | refresh-token. Run from the repository root:
python3 -m pipeline.build …"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

from pipeline import facts, graph, images, schema, transform
from pipeline.report import set_output, warn

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "snapshot-v1.schema.json"
PAGES = ROOT / "pages"
DEV_OUT = ROOT / "build" / "dev-content"
APP_LOCAL_PROPERTIES = ROOT.parent / "crossbee-pass" / "local.properties"
# Fail the weekly health check this long before an expiring token dies (refresh, or regenerate by hand).
EXPIRY_WARNING_DAYS = 14


def _token() -> str:
    token = os.environ.get("IG_ACCESS_TOKEN", "")
    if not token:
        sys.exit("IG_ACCESS_TOKEN is not set")
    return token


def _ig_user_id() -> str:
    ig_user_id = os.environ.get("IG_USER_ID", "").strip()
    if not re.fullmatch(r"\d{5,30}", ig_user_id):
        sys.exit("IG_USER_ID is not set or not numeric (README, step 2: the Instagram account id from Business settings)")
    return ig_user_id


def _app_token() -> str | None:
    app_id, secret = os.environ.get("META_APP_ID", ""), os.environ.get("META_APP_SECRET", "")
    return f"{app_id}|{secret}" if app_id and secret else None


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _page_number(path: Path) -> int:
    match = re.search(r"-page-(\d+)\.json$", path.name)
    return int(match.group(1)) if match else 1


def read_raw(raw_dir: Path):
    """profile.json + media.json, media-page-2.json, … + stories.json (optional), as written by `fetch` and as the
    fixtures are laid out. Returns (profile, media pages, stories page or None)."""
    profile = json.loads((raw_dir / "profile.json").read_text(encoding="utf-8"))
    pages = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw_dir.glob("media*.json"), key=_page_number)]
    stories_path = raw_dir / "stories.json"
    stories = json.loads(stories_path.read_text(encoding="utf-8")) if stories_path.exists() else None
    return profile, pages, stories


def read_joint(raw_dir: Path) -> list[dict]:
    """joint.json, joint-page-2.json, …; none in responses fetched before joint posts were read."""
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(raw_dir.glob("joint*.json"), key=_page_number)]


def fetch_joint(token: str, ig_user_id: str) -> list[dict]:
    """An extra: without it the club's own posts, hours and prices still go out."""
    try:
        return [{**page, "paging": page.get("paging") or {}} for page in graph.fetch_joint_pages(token, ig_user_id)]
    except (graph.GraphError, AttributeError, TypeError) as error:
        warn(f"joint posts not read: {error if isinstance(error, graph.GraphError) else 'an unusual answer'}")
        return []


def check(snapshot: dict, schema_path: Path = SCHEMA) -> list[str]:
    return schema.validate(snapshot, json.loads(schema_path.read_text(encoding="utf-8"))) + transform.semantic_errors(snapshot)


def cmd_fetch(args) -> None:
    token, ig_user_id = _token(), _ig_user_id()
    out = Path(args.out)
    _write_json(out / "profile.json", graph.fetch_profile(token, ig_user_id))
    for number, page in enumerate(graph.fetch_media_pages(token, ig_user_id), start=1):
        _write_json(out / ("media.json" if number == 1 else f"media-page-{number}.json"), graph.scrub(page))
    for number, page in enumerate(fetch_joint(token, ig_user_id), start=1):
        _write_json(out / ("joint.json" if number == 1 else f"joint-page-{number}.json"), graph.scrub(page))
    _write_json(out / "stories.json", graph.scrub(graph.fetch_stories(token, ig_user_id)))
    print(f"fetched into {out} (token removed from paging links; still keep raw responses out of the site)")


def cmd_build(args) -> None:
    curated = json.loads(Path(args.curated).read_text(encoding="utf-8"))
    raw = Path(args.raw) if args.raw else None
    me, pages, stories = read_raw(raw) if raw and (raw / "profile.json").exists() else (None, [], None)
    version_dir = Path(args.out) / "v1"
    fetch = images.placeholder_png if args.placeholder_images else images.download_resized
    store = images.ImageStore(version_dir, fetch)
    now = datetime.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else datetime.datetime.now(datetime.timezone.utc)
    source = args.source or ("instagram" if me is not None else "curated")
    if source != "fixture":
        placeholders = transform.placeholder_markers(curated)
        if placeholders:
            sys.exit(f"{args.curated} still has placeholder values; replace them before publishing (README, step 0):\n  "
                     + "\n  ".join(placeholders))
    try:
        joint = read_joint(raw) if raw and me is not None else []
        snapshot = transform.build_snapshot(curated, me, pages, store.host, now, source=source, stories_page=stories, joint_pages=joint)
    except transform.CuratedError as error:
        sys.exit(str(error))
    errors = check(snapshot)
    if errors:
        sys.exit("snapshot is invalid:\n  " + "\n  ".join(errors))
    _write_json(version_dir / "snapshot.json", snapshot)
    shutil.copytree(PAGES, args.out, dirs_exist_ok=True)
    print(f"{version_dir / 'snapshot.json'}: source={snapshot['source']}, {len(snapshot['posts'])} posts, "
          f"{len(snapshot['notices'])} notices, {len(snapshot['stories'])} stories, {len(snapshot['team'])} team")


def cmd_facts(args) -> None:
    """Looks for posts that may have made curated.json out of date. Never an error exit for a wrong date: this only raises
    an alarm, and publishing does not depend on it. On GitHub the result goes to the job that keeps the issue."""
    data = json.loads(Path(args.curated).read_text(encoding="utf-8"))
    value = data.get("factsCheckedOn")
    checked = facts.checked_until(value)
    if value is None:
        print("factsCheckedOn is not set: posts are not compared with curated.json")
        return
    now = datetime.datetime.now(datetime.timezone.utc)
    if checked is None or checked > now:
        warn(f"factsCheckedOn {value!r} is not a past day like 2026-12-30 or a time like 2026-12-30T08:15:00Z: "
             "new posts about hours and prices are not looked for")
        return
    raw = Path(args.raw)
    if not (raw / "profile.json").exists():
        print("no Instagram responses: nothing to compare with curated.json")
        return
    _, pages, _ = read_raw(raw)
    posts = facts.pending([item for page in pages for item in page.get("data", [])], checked)
    print(f"posts about hours or prices newer than {value}: {len(posts)}")
    try:
        highlights = facts.highlights_due(data.get("highlights"), now)
    except ValueError as error:
        warn(f"{error}: nobody is reminded to compare the highlights")
        highlights = []
    lines = [post.line() for post in posts] + highlights
    for line in lines:
        print(line)
    bodies = ([facts.issue_body(posts, value)] if posts else []) + ([facts.highlights_body(highlights)] if highlights else [])
    set_output("checked", "true")
    set_output("posts", "\n".join(lines))
    set_output("body", "\n\n---\n\n".join(bodies))


def read_property(path: Path, key: str) -> str:
    """One value of a Java .properties file (key=value or key: value lines; # and ! comments)."""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line[0] in "#!":
            continue
        match = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)", line)
        if match and match.group(1) == key:
            return match.group(2).strip()
    return ""


def cmd_dev(args) -> None:
    """A local snapshot with the real Instagram posts of the test account, for debug builds pointed at a dev server.
    GET-only. The token is read from a git-ignored local.properties and never printed. The output folder holds another
    account's posts: it must stay git-ignored and is never published."""
    properties = Path(args.local_properties)
    if not properties.is_file():
        sys.exit(f"{properties} not found (pass --local-properties)")
    token = read_property(properties, args.token_key)
    if not token:
        sys.exit(f"{properties} has no {args.token_key}")
    ig_user_id = (args.ig_user_id or os.environ.get("IG_USER_ID", "")).strip()
    if not re.fullmatch(r"\d{5,30}", ig_user_id):
        sys.exit("pass --ig-user-id or set IG_USER_ID (the numeric Instagram user id)")
    try:
        me = graph.fetch_profile(token, ig_user_id)
        pages = graph.fetch_media_pages(token, ig_user_id)
        stories = graph.fetch_stories(token, ig_user_id)
        joint = fetch_joint(token, ig_user_id)
    except graph.GraphError as error:
        sys.exit(f"Instagram fetch FAILED: {error}")
    curated = json.loads(Path(args.curated).read_text(encoding="utf-8"))
    version_dir = Path(args.out) / "v1"
    if version_dir.exists():
        shutil.rmtree(version_dir)  # stale images from an earlier run would otherwise pile up
    store = images.ImageStore(version_dir, images.download_resized)
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        snapshot = transform.build_snapshot(curated, me, pages, store.host, now, source="instagram", stories_page=stories, joint_pages=joint)
    except transform.CuratedError as error:
        sys.exit(str(error))
    errors = check(snapshot)
    if errors:
        sys.exit("snapshot is invalid:\n  " + "\n  ".join(errors))
    _write_json(version_dir / "snapshot.json", snapshot)
    media = [m for post in snapshot["posts"] for m in post["media"]]
    print(f"{version_dir / 'snapshot.json'}: valid; {len(snapshot['posts'])} posts "
          f"({sum(m['type'] == 'video' for m in media)} video covers, {len(media)} media), "
          f"{len(snapshot['notices'])} notices, {len(snapshot['stories'])} stories, {len(snapshot['team'])} team. "
          "Serve it with `make serve-dev`.")


def cmd_validate(args) -> None:
    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    errors = check(snapshot, Path(args.schema))
    if errors:
        sys.exit(f"{args.snapshot}: INVALID\n  " + "\n  ".join(errors))
    print(f"{args.snapshot}: valid against {args.schema}")


def _days_until(epoch: int) -> tuple[str, int]:
    moment = datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc)
    return f"{moment:%Y-%m-%d}", (moment - datetime.datetime.now(datetime.timezone.utc)).days


def cmd_check_token(args) -> None:
    """Exit status 1 (a red run) when the token cannot read the account, or when it expires or its data access ends within
    EXPIRY_WARNING_DAYS. A data access date in the past is only reported: the check has just read the account."""
    token = _token()
    # Secrets are read when the job starts, so a token refreshed earlier in the same run reaches the check as a file.
    if args.token_file and Path(args.token_file).is_file():
        token = Path(args.token_file).read_text(encoding="utf-8").strip() or token
    try:
        result = graph.check_token(token, _ig_user_id(), app_token=_app_token())
    except graph.GraphError as error:
        sys.exit(f"token health check FAILED: {error}")
    expires_at = result["expires_at"]
    if expires_at is None:
        expiry = "expiry unknown (set META_APP_ID and META_APP_SECRET to read it)"
    elif expires_at == 0:
        expiry = "never expires"
    else:
        date, days = _days_until(expires_at)
        expiry = f"expires {date} (in {days} days)"
        if days < EXPIRY_WARNING_DAYS:
            sys.exit(f"token health check FAILED: the token {expiry}; refresh it or generate a new one (README, step 2)")
    if result.get("data_access_expires_at"):  # 0 for a System User token
        date, days = _days_until(result["data_access_expires_at"])
        if 0 <= days < EXPIRY_WARNING_DAYS:
            sys.exit(f"token health check FAILED: the token's data access ends {date} (in {days} days); "
                     "generate a new one (README, step 2)")
        expiry += f", data access until {date}" if days >= 0 else f", data access ended {date} but the account still reads"
    print(f"token OK: reads @{result['username']}, {expiry}")


def cmd_refresh_token(args) -> None:
    app_id, secret = os.environ.get("META_APP_ID", ""), os.environ.get("META_APP_SECRET", "")
    if not app_id or not secret:
        sys.exit("META_APP_ID and META_APP_SECRET are needed to refresh an expiring System User token")
    try:
        response = graph.refresh_token(_token(), app_id, secret)
    except graph.GraphError as error:
        sys.exit(f"token refresh FAILED: {error}")
    new_token = response["access_token"]
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::add-mask::{new_token}")
    out = Path(args.out)
    out.touch(mode=0o600)
    out.write_text(new_token, encoding="utf-8")
    days = int(response.get("expires_in", 0)) // 86400
    print(f"token refreshed, valid for about {days} days")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python3 -m pipeline.build")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch", help="read Instagram (IG_ACCESS_TOKEN, IG_USER_ID) into a raw directory")
    fetch.add_argument("--out", default="raw")
    fetch.set_defaults(run=cmd_fetch)

    build = commands.add_parser("build", help="curated.json (+ raw responses) → <out>/v1/snapshot.json + images, plus pages/ as it is")
    build.add_argument("--curated", default="curated.json")
    build.add_argument("--raw", help="directory with profile.json, media*.json, stories.json; omit for curated only")
    build.add_argument("--out", default="site")
    build.add_argument("--now", help="ISO time instead of the clock (fixture builds)")
    build.add_argument("--source", choices=["fixture", "curated", "instagram"])
    build.add_argument("--placeholder-images", action="store_true", help="generate PNGs instead of downloading")
    build.set_defaults(run=cmd_build)

    alarm = commands.add_parser("facts", help="list what to compare with curated.json: new posts about hours or prices, old highlights")
    alarm.add_argument("--curated", default="curated.json")
    alarm.add_argument("--raw", default="raw", help="directory written by fetch")
    alarm.set_defaults(run=cmd_facts)

    dev = commands.add_parser("dev", help="local test snapshot: real Instagram posts + fixture curated.json → build/dev-content")
    dev.add_argument("--local-properties", default=str(APP_LOCAL_PROPERTIES), help="file with the token (git-ignored)")
    dev.add_argument("--token-key", default="instagram.token")
    dev.add_argument("--ig-user-id", help="numeric Instagram user id (default: IG_USER_ID)")
    dev.add_argument("--curated", default=str(ROOT / "fixtures" / "curated.json"))
    dev.add_argument("--out", default=str(DEV_OUT))
    dev.set_defaults(run=cmd_dev)

    validate = commands.add_parser("validate", help="check a snapshot against the schema and the semantic rules")
    validate.add_argument("snapshot")
    validate.add_argument("--schema", default=str(SCHEMA))
    validate.set_defaults(run=cmd_validate)

    health = commands.add_parser("check-token", help="weekly health check of IG_ACCESS_TOKEN (fails loudly)")
    health.add_argument("--token-file", help="check this token (written by refresh-token) instead, when the file exists")
    health.set_defaults(run=cmd_check_token)

    refresh = commands.add_parser("refresh-token", help="expiring tokens only: refresh IG_ACCESS_TOKEN into a file")
    refresh.add_argument("--out", required=True)
    refresh.set_defaults(run=cmd_refresh_token)

    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
