# crossbee-content

Public content for the **Crossbee Club** app. A scheduled GitHub Actions workflow merges the hand-edited
[`curated.json`](curated.json) with the club's Instagram posts and publishes one file on GitHub Pages:

```
https://crossbeegym.github.io/crossbee-content/v1/snapshot.json   (+ v1/images/…)
https://crossbeegym.github.io/crossbee-content/privacy/           (the app's privacy policy)
```

The app downloads that file (one GET, no identifiers, ETag cache) and falls back to a copy bundled in the app.
Decision record: ADR 0003 in the app repository (`docs/adr/0003-remote-content-snapshot.md`). The contract is
`schema/snapshot-v1.schema.json`, a copy of the app repository's `docs/content/snapshot-v1.schema.json`.

Everything here is public: put only public club information in `curated.json`. Images are never committed; they
exist only in the Pages deployment. Re-hosted image names end in a content hash (`team-coach-a-<12 hex>.jpg`): the app
caches images by URL, so a changed picture must get a new name.

| Path | What |
| --- | --- |
| `curated.json` | Contacts, hours, exceptions, notices, hidden posts, team, prices, rules (edit this) |
| `pages/` | Web pages published as they are. `privacy/index.html` is the app's privacy policy, Ukrainian and English: the app and the store listings link to its address, so never move it. Change both languages, the date, and the app repository's `docs/store/store-forms.md` together |
| `pipeline/` | Python 3.9+ standard library only: `graph.py` (Instagram calls), `transform.py` (merge), `images.py` (re-hosting), `facts.py` (alarm for old hours and prices), `schema.py` (JSON Schema subset), `build.py` (command line) |
| `fixtures/` | Instagram Graph API responses in the shapes of a real probe (2026-12-21) with invented content, and a test copy of `curated.json` (all fake data) |
| `tests/` | `unittest` tests on the fixtures only (never on the live `curated.json`) |
| `Makefile` | `make test`, `make dev-content`, `make serve-dev` (local dev snapshot, see "Real posts in a debug build") |
| `build/` | Git-ignored output of `make dev-content` |
| `.github/workflows/content.yml` | Every two hours from morning to night, and on every change of `curated.json` or `pages/`: fetch → build → validate → deploy to Pages. Also keeps one issue open while new posts about hours or prices, or the profile's highlights, wait to be compared (see `factsCheckedOn` and `highlights`). To publish sooner: Actions → **content** → Run workflow |
| `.github/workflows/token-health.yml` | Weekly: check the Instagram token (red run + issue when broken), refresh it only if it expires, keep the schedules enabled |

## Owner setup (once)

Nothing runs until step 5 is done. Steps 1–4 can wait: with steps 0 and 5 the site publishes a curated-only
snapshot (`"source": "curated"`) — hours, notices, team, prices, rules — and Instagram posts join once the token
works. Meta renames dashboard items often; if a name below differs, look for the closest match.

### 0. Check the facts in `curated.json`

Since 2026-12-28 `curated.json` holds the club's real address, phone, hours and prices, read from its Instagram and Google
Maps. Check them before the first publication. `telegram` is `null`, and `team` and `rules` are empty, until the owner
gives them; the app hides or explains what is missing. The build **refuses to publish** while a placeholder is left (phone
`+380000000000`, location `0, 0`, a text with "заглушка" / "placeholder") and lists where; check locally with:

```bash
python3 -m pipeline.build build --out site
```

### 1. Instagram professional account in a Business portfolio

1. The club's Instagram account must be a **professional** account (Business or Creator): Instagram app → Settings →
   Account type and tools → Switch to professional account.
2. It must belong to the club's **Meta Business portfolio** (Business Manager, <https://business.facebook.com>):
   Business settings → Accounts → **Instagram accounts** → Add. A Facebook Page is not needed for this pipeline.

### 2. System User token (Facebook Login)

The pipeline reads Instagram with a **System User** token: it belongs to the business, not to a person, so it keeps
working when people leave, and it can be generated so it **never expires**.

1. Create a Meta app: <https://developers.facebook.com/apps> → **Create app** → type **Business**, connected to the
   club's Business portfolio. It can stay in **Development** mode: it reads only the business's own account.
2. Business settings → Users → **System users** → Add → name `crossbee-content`, role **Employee** (not Admin).
3. Select the system user → **Assign assets** → Instagram accounts → the club's account, with the smallest set of
   permissions offered (full control is not needed to read). Then **Assign assets** → Apps → the app from step 2.1.
4. **Generate new token** → the app → **Token expiration: Never** (recommended) → permissions: `instagram_basic`
   (required). `pages_show_list` and `pages_read_engagement` are optional; the pipeline does not need them.
   Copy the token (it starts with `EAA`). Treat it like a password: never paste it into chat, issues, commits or
   screenshots.
5. The **Instagram user id** (a number, not the username): Business settings → Accounts → Instagram accounts → the
   club's account; the id is shown next to the name (or in the address bar). If it is not shown, run the check below
   with `pages_show_list` granted and read `instagram_business_account.id` from
   `me/accounts?fields=instagram_business_account`.
6. Quick check in a terminal (the output must show the club's username). `read -rs` asks for the token without
   showing it, so it stays out of the shell history and the process list:

   ```bash
   read -rs IG_ACCESS_TOKEN && export IG_ACCESS_TOKEN
   ```

   ```bash
   read -r IG_USER_ID && export IG_USER_ID
   ```

   ```bash
   python3 -m pipeline.build check-token
   ```

**Never vs 60 days.** With *Never*, nothing else is needed: the weekly **token-health** run only checks it. If the
business requires expiring tokens, choose 60 days and also set: repository variable `IG_TOKEN_EXPIRES` = `true`,
variable `META_APP_ID` (the app id, App settings → Basic), secret `META_APP_SECRET` (the app secret, same page) and
secret `SECRETS_PAT` (step 4). The weekly run then refreshes the token (Meta's `fb_exchange_token` exchange with
`set_token_expires_in_60_days=true`) before the check, stores the new one, and checks that new token.
The health check reads the expiry date with the token itself; `META_APP_ID` + `META_APP_SECRET` alone (without
`IG_TOKEN_EXPIRES`) are only needed if Meta refuses that.

**Stopgap: a Page token.** When nobody can assign the club's account to the system user (step 2.3 needs a person with
full control of the Facebook Page, or an Instagram login), a token of the Facebook Page linked to the account works too:
`GET /{page-id}?fields=access_token` with a long-lived personal token that has `instagram_basic`, `pages_show_list` and
`pages_read_engagement`. In use for local runs since 2026-12-27. Meta reports no expiry date for it, but a data access
date about 90 days ahead; whether reads stop then is not verified, so the health check fails in the two weeks before it.
It depends on one person's Facebook account: replace it with the System User token when that becomes possible.

Not available with `instagram_basic`: other accounts' profiles (`business_discovery`) and posts the club is tagged in
(`tags`) answer error #10. That is why coach names and photos stay in `curated.json`.

### 3. Repository secret `IG_ACCESS_TOKEN` and variable `IG_USER_ID`

Repository → Settings → Secrets and variables → Actions:

- **Secrets** → New repository secret: `IG_ACCESS_TOKEN` = the token.
- **Variables** → New repository variable: `IG_USER_ID` = the Instagram user id from step 2.5 (not secret: it only
  names the public account).

### 4. Only for a 60-day token: fine-grained personal access token `SECRETS_PAT`

Skip this step with a *Never* token. The refresh must write the new token back into the secret, and the built-in
`GITHUB_TOKEN` cannot write secrets. So it uses a fine-grained token limited to this one repository:

1. <https://github.com/settings/personal-access-tokens/new>
2. **Resource owner**: `CrossbeeGym` (if the organization requires approval, an organization owner approves it under
   Organization settings → Personal access tokens).
3. **Expiration**: the longest allowed (at most a year). Put a calendar reminder two weeks before it expires.
4. **Repository access**: Only select repositories → `crossbee-content`.
5. **Repository permissions**: **Secrets: Read and write**. (Metadata: Read-only is added automatically.) Nothing else.
6. Generate, copy, and save it as the repository secret `SECRETS_PAT` (same place as step 3).

Renewing: generate a new token with the same settings, replace `SECRETS_PAT`, delete the old token.

### 5. GitHub Pages and the switch

1. Repository → Settings → Pages → Build and deployment → Source: **GitHub Actions**.
2. Repository → Settings → Secrets and variables → Actions → **Variables** → New repository variable:
   `CONTENT_ENABLED` = `true`.
3. Actions → **content** → Run workflow. When it is green, open
   `https://crossbeegym.github.io/crossbee-content/v1/snapshot.json`.
4. Actions → **token-health** → Run workflow, and check it is green.

The build job installs ImageMagick to scale pictures to 1080 px (about half the size of the site). If the install fails,
the run still publishes, with full-size pictures and a warning in the log. Their file names differ from the scaled ones,
so phones download them again.

To pause publishing, set `CONTENT_ENABLED` to `false`. Do not disable the content workflow in the Actions tab: the
weekly job re-enables it (that is how it survives GitHub's 60-day pause of scheduled workflows).

### What can go wrong

When the weekly check fails it opens the issue **"Instagram token health check failed"** (and comments on it while it
stays broken); it closes the issue by itself once the check is green again.

| Symptom | Cause | Fix |
| --- | --- | --- |
| token-health: "Error validating access token" / "session has been invalidated" | The token was revoked, the system user lost the asset, or a 60-day token expired | Step 2.3–2.4 (new token), update `IG_ACCESS_TOKEN` |
| token-health: "the token lacks instagram_basic" | Generated without the permission | Step 2.4 with `instagram_basic` ticked |
| token-health: "IG_USER_ID is not set or not numeric" / "does not carry the configured IG_USER_ID" | Variable missing or another account's id | Step 2.5, then step 3 |
| token-health: "the token expires … refresh it or generate a new one" | A 60-day token close to its end (refresh not set up or failing) | Step 2.4 with *Never*, or the 60-day settings above |
| token-health: "the token's data access ends …" | A Page or personal token about 90 days after it was made | Step 2.4, or make the Page token again (step 2, "Stopgap") |
| token-health fails at `gh secret set` (HTTP 403/401) | `SECRETS_PAT` expired or lacks *Secrets: write* | Step 4 |
| content fails at "Fetch Instagram" | Token problem (see above) or Meta outage | The app keeps the last good snapshot; fix the token. Urgent `curated.json` change (a closure notice) meanwhile: Actions → content → Run workflow with **Instagram unticked** — publishes curated content only, so posts disappear from the app until the next normal run |
| content fails at "Build and validate" | A mistake in `curated.json` (the message names the field), or a placeholder left | Fix the field; the push runs the workflow again |
| Run summary warns "photoPost is not among the fetched posts" | The post was deleted, or is older than all the posts Instagram gives (about 150) | Use a newer post of that person |
| Run summary warns "hiddenPosts …: not among the fetched posts" | The post was deleted (then remove the entry), is an old joint post or joint posts were not read in this run (then leave it), or the short code has a typing mistake (then the post is still in the app) | Check the entry in `curated.json` |
| The issue "Hours and prices: compare curated.json with Instagram" is open | The club posted about hours or prices after `factsCheckedOn`, or its highlights were not compared for a month | Do what the issue says (see "Editing `curated.json`"); the next run closes it |
| The job **facts-alarm** is red | GitHub refused to open or close that issue | The snapshot is published all the same; the next run tries again |
| Run summary warns "the Instagram bio says …" or "the phone in the Instagram bio differs" | The Instagram bio and `curated.json` disagree (hours or reception phone) | Fix whichever is wrong; the app always shows `curated.json` |
| GitHub email "scheduled workflows will be disabled" | 60 days without repository activity | Any commit (e.g. a `curated.json` edit) resets it |

## Hashtag conventions (for posts on Instagram)

One tag per post, anywhere in the caption, any letter case. Tags are removed from the caption the app shows.

| Tag | The app shows it as | Notes |
| --- | --- | --- |
| `#crossbee_notice` | **Banner on Home** (and a post) | Needs the dates in square brackets, see below; without valid dates it is a normal news post |
| `#crossbee_wod` | **Today's WOD** card on Home | The newest `#crossbee_wod` post is today's WOD |
| `#crossbee_schedule` | **Schedule** in Club | The newest `#crossbee_schedule` image is the current schedule |
| `#crossbee_event` | Event post | "Add to calendar" comes later |
| `#crossbee_achievement` | News, and the **Achievements** filter in Club | Rarely needed: a caption that congratulates (вітаємо, пишаємося) and names a competition or a result (1 місце, 🥇, чемпіонат, марафон, 52 км) is recognised without it; birthdays and invitations are not |
| `#crossbee_announcement` | News | Rarely needed: changed hours, prices, offers, an event with a coming date or a registration, and fundraisers (a jar link or a card number) are recognised without it. When in doubt the post stays ordinary news |
| (none) | News | Latest 3 on Home, all in Club |

If a post has several tags, the order is: notice (with valid dates) → wod → schedule → event →
achievement → announcement; any tag wins over a recognised achievement or announcement, and a recognised achievement wins
over an announcement. Other hashtags
(`#crossfit`, …) are fine and stay in the caption. A schedule change posted **without** `#crossbee_notice` and a date
marker is an announcement at most: it never becomes a banner and never changes the hours in the app.

- **Coaches**: write `@handle` of a coach in the caption (any letter case). If that handle is the coach's `instagram`
  in `curated.json` and the coach gave consent, the app links the post to the coach.
- **Reels and videos**: the app shows the cover image with a play badge and opens the post in Instagram to play it
  (videos are never copied). Reels not shared to the feed are included too.
- **Joint posts**: posts of coaches and partners where the club accepted to be a co-author stand on the club's page, so the newest 20
  come too (`/collaborative_media`, no extra permission), with the author's name. They are only news or a result: their hashtags never
  make a banner, a schedule or a WOD. To hide one, list it in `hiddenPosts`. Of a joint set of photos Instagram gives only the cover.
- **Stories**: while a story is live (24 hours), the app shows its picture on Home, for a video its still; the video plays on
  Instagram. Instagram does not give stories that the club reshared from others. To take a story out of the app, delete it on
  Instagram: the next run removes the picture, within two hours in the daytime and by about 6:30 after the last evening run. Sooner:
  Actions → **content** → Run workflow. The app hides a story after its 24 hours by itself; the picture file goes with the
  next successful run, so a broken token keeps the last ones on the site until it is repaired.
  **Close Friends**: Meta does not say whether the API returns such stories. Before using them, post one and look at the app.

The app gets the 30 newest posts, plus the newest post of each kind (so the schedule stays even after a month of
daily WODs) and every notice that has not ended yet, from all posts Instagram gives (about 150). Posts in `hiddenPosts` are left out
first, so older ones take their place.

**Notice dates**: one marker in the fixed form `[DD.MM–DD.MM]` (from–to, both days included) or `[DD.MM]` (one day):

```
[31.12–02.01] Святковий графік: 31.12 до 14:00, 1–2 січня зачинено. #crossbee_notice
```

- No year: the dates nearest to the posting day are used, so `[31.12–02.01]` posted on 28 December means
  31.12 this year to 02.01 next year.
- A hyphen `-` instead of the dash `–` works too; spaces inside the brackets are fine. The first bracket that holds
  valid dates counts, so a time range like `[10.00–15.00]` earlier in the caption is left in the text.
- The banner shows the **first paragraph** of the caption (up to 200 characters), without the marker and the tag.
  Write the essential sentence first; details can follow after an empty line.
- The banner appears from the first day to the last day (Kyiv time) and disappears by itself.
- Notices from Instagram are shown as warnings; notices in `curated.json` choose `info` or `warning`.

## Editing `curated.json`

- Text in several languages is a map: `uk` and `en` are required; `pl`, `sk`, `lt`, `de`, `hu`, `ro`, `it`, `fr`,
  `es` are optional. **Never `ru`** (the build rejects it).
- `hours.weekly`: a day that is missing is closed; a day may appear twice (a break). `hours.exceptions`: one entry per
  date, `"closed": true`, or `"closed": false` with `open` and `close`. Past dates are dropped automatically.
- `notices`: `id` (letters, digits, `-`, `_`), `text` (needs `uk` **and** `en`; the build refuses otherwise),
  `startsOn`, `endsOn` (`YYYY-MM-DD`, both included), `severity` (`info` or `warning`). Ended notices are dropped
  automatically.
- `hiddenPosts`: Instagram posts the app must not show, for example an offer that has ended. `post` is the post's link
  (Instagram → ⋯ → Copy link) or its short code, the part after `/p/` or `/reel/`. A link
  with `/share/` does not name the post and is refused: open it in a browser and copy the address from there. `after`
  (optional, `YYYY-MM-DD`) is the last day the app still shows it; without `after` it is hidden from the next run on:

  ```json
  "hiddenPosts": [
    { "post": "https://www.instagram.com/p/ABC123/" },
    { "post": "DEF456", "after": "2027-01-01" }
  ]
  ```

  A hidden post is gone completely: no news, no banner, no schedule or WOD, and its pictures are not copied. It stays on
  Instagram. A coach's `photoPost` still works with a hidden post. The list is not in the snapshot, but this file is
  public: do not write here why a post is hidden (other fields than `post` and `after` are refused).
- `team`: a person appears **only with `"consent": true`** (name and photo). `photoPost` = the link of one of the
  club's Instagram posts that shows the person (Instagram → ⋯ → Copy link); its first image becomes the photo. When
  the post was deleted, the person has no photo and the run summary shows a warning. `nameLatin` (optional): the name in Latin letters, shown in every
  language but Ukrainian. `about` (optional text map): experience
  and titles, one per line (`\n`). Set `consent` to `false` or remove the entry to take
  the name and photo down on the next run. `instagram` (handle without `@`, or `null`) links posts that `@mention`
  the coach.
- `gym`: pictures for the tab "Зал", in this order (a post in `hiddenPosts` gives none). `post` is the short code of one of the club's posts (the part after `/p/` or
  `/reel/`), `title` the text under the picture. The first picture of the post is used, for a video its cover. Choose
  pictures without people.
- `club.website`: when set, it wins over the Instagram profile's website (often a maps or link-in-bio share link).
- `contacts.telegram`: the handle without `@`, or `null` (the app then shows no Telegram row).
- `contacts.routeVideoUrl`: an `https://` link to the club's own video of the walk to the door, or `null`.
- `contacts.receptionPhone` and `hours.weekly` are what the app shows. Each run compares them with the Instagram bio
  and warns when they disagree. The bio itself is not published (`club.bio` stays empty) and never becomes the
  hours or the phone.
- `prices`: `priceUah` is a whole number of hryvnias; `note` is a text map or `null`. `group` (optional, only
  `"armed-forces"`) puts a price under its own heading in the app, and `shortTitle` is its title there. `title` still names
  the group ("ЗСУ: ранковий"): older versions of the app show only that.
- `pricesValidFrom`: the first day of the price list (`YYYY-MM-DD`), or `null`. Change it together with `prices`.
- `factsCheckedOn`: until when the club's posts were compared with the hours, holidays and prices here. Not published.
  While a newer post talks about hours or prices, the content workflow keeps **one** issue open, "Hours and prices:
  compare curated.json with Instagram", with the links; a further post adds a comment. Compare (the numbers are often only in the
  picture), correct what differs, and copy the time given in the issue (`"2026-12-30T08:15:00Z"`) here: it is the time of the newest listed post, so the next run closes the issue and any later
  post is still noticed. A plain day (`"2026-12-30"`) works too, but posts of that day are then still listed. The workflow
  reads captions only, so a post that says nothing about hours or prices in its text is not noticed.
- `highlights`: the profile's highlights with the price list and the opening hours (`links`), and the day a person last compared
  them with this file (`checkedOn`). Not published. Instagram's API does not give highlights, so 30 days after that day the same
  issue asks to look again. On 2026-09-15 the club changed its prices only there.

Check locally before pushing (refuses while placeholders are left):

```bash
python3 -m pipeline.build build --out site
```

## Developer commands

```bash
python3 -m unittest discover -s tests -t .                       # tests (fixtures only, no network; Windows: needs tzdata)
python3 -m pipeline.build build --curated fixtures/curated.json --raw fixtures --source fixture \
  --now 2026-12-21T10:00:00Z --placeholder-images --out site     # fixture snapshot + generated placeholder images
python3 -m pipeline.build validate path/to/snapshot.json         # schema + semantic checks
python3 -m pipeline.build fetch --out raw                        # real responses, needs IG_ACCESS_TOKEN and IG_USER_ID
python3 -m pipeline.build dev --ig-user-id <id>                  # local dev snapshot into build/dev-content (make dev-content)
python3 -m pipeline.build facts --raw raw                        # what to compare with curated.json now
python3 -m pipeline.build check-token                            # the weekly health check, locally
```

### Real posts in a debug build (local dev server)

To see real Instagram posts in a debug build without publishing anything:

```bash
make dev-content IG_USER_ID=<numeric Instagram user id>
```

```bash
make serve-dev
```

`make dev-content` runs `python3 -m pipeline.build dev`: it reads the token from `instagram.token` in
`../crossbee-pass/local.properties` (`--local-properties` for another file; the token is never printed), fetches the
profile, all posts and the live stories (GET only), merges them with `fixtures/curated.json` (fake hours,
team and prices; `--curated` for another file), copies the images, scales any wider than 1080 px down (macOS `sips`
or ImageMagick), validates the result against the schema and writes `build/dev-content/v1/snapshot.json` + `v1/images/`.
Every run starts from an empty `v1/`. `make serve-dev` serves that folder on `127.0.0.1:8000` (Ctrl-C stops it).

In the app's debug build: Home → debug tools → **Content source: Local dev server**. The Android emulator loads
`http://10.0.2.2:8000/v1/snapshot.json`, the iOS simulator `http://localhost:8000/v1/snapshot.json`; switching clears
the content cache and refreshes. Release builds have neither the switch nor cleartext HTTP. On an Android 17 emulator
the debug build also needs the local-network permission, once per install:

```bash
adb shell pm grant ua.com.crossbee.club android.permission.ACCESS_LOCAL_NETWORK
```

`build/` is git-ignored and must stay so: with a test account's token it holds **another account's posts**. Never
copy anything from it into `fixtures/`, tests or docs.

The fixture build (from `fixtures/curated.json`, never the live file) is the source of the app repository's
`docs/content/sample-snapshot.json`. When the schema
changes, change it in the app repository first, copy it to `schema/`, and check they match:

```bash
diff ../crossbee-pass/docs/content/snapshot-v1.schema.json schema/snapshot-v1.schema.json
```
## Check the fixtures against the club's real responses (once the token works)

The fixtures follow the shapes of a read-only probe with a System User token of **another** gym (2026-12-21): Reels
are `VIDEO` + `media_product_type: REELS` with `thumbnail_url` and `is_shared_to_feed`, carousels carry `children`,
stories come from `/{ig-user-id}/stories`. Every caption, handle, id and URL in `fixtures/` is invented; never copy
real ones from another account into this repository. Once the club's token works, compare once:

1. Fetch with the pipeline (it removes the token from paging links); enter the token with `read -rs`:

   ```bash
   python3 -m pipeline.build fetch --out raw
   ```

2. Compare `raw/profile.json`, `raw/media*.json` and `raw/stories.json` with `fixtures/`: field names, the
   `timestamp` format, `children`, `paging`, and whether video stories carry `thumbnail_url`. Also note the API
   version Meta's changelog lists as current and update `API_VERSION` in `pipeline/graph.py`.
3. Check the real data builds: `python3 -m pipeline.build build --curated fixtures/curated.json --raw raw --source fixture --out site`.
4. If a shape differs, change `fixtures/` (keep the content invented; never a token: search the files for
   `access_token=` and make sure it reads `REDACTED`), fix the tests, and note the date in the commit message.
   Delete `raw/` afterwards.
