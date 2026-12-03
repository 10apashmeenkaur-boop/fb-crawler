# fbcrawl — Facebook public-profile crawler

Give it a Facebook URL (a profile, or a video/reel link) and it downloads everything
publicly visible on the profile behind it:

- **Profile:** name, username, numeric id, profile vs page, bio, category, verified flag,
  followers / following / likes / friends (each as the number *and* the text Facebook
  shows), the About sections, links, and the full-size profile and cover photos.
- **Every post:** text, timestamp, type (status / photo / video / reel / shared / link),
  photos, videos, the reaction count with its per-type breakdown, comment, share and view
  counts, hashtags, mentions, links, location, and the original post when it's a share.
- **Every reel and video:** caption, publish time, duration, play count, reactions,
  comments, shares, thumbnail, music, and the downloaded video file with yt-dlp's
  `.info.json`.

It always crawls the **whole** profile, whatever tab the URL points to. It scrolls each tab
to its **true end** (`page_info.has_next_page = false`), and it **resumes from the saved
cursor** after a stall, a crash or Ctrl+C.

It is our own code: Playwright drives a real Chrome, the crawler captures Facebook's own
GraphQL JSON, and extraction works by `__typename`. There are no paid APIs and no
ready-made Facebook scrapers. yt-dlp is used only to download video files.

**Links:**
- **Demo walkthrough (video):** https://www.loom.com/share/ca95f446dc6b41dfb894b8af7e7f25b2
- **Crawled data (Google Drive):** https://drive.google.com/drive/folders/1ko1IwqdU0FwZcpNhbpKBXbzi3PEiLjK6?usp=drive_link
- **Code:** https://github.com/10apashmeenkaur-boop/fb-crawler

---

## Contents
- [Setup](#setup)
- [How to run](#how-to-run)
- [Output](#output)
- [Results](#results)
- [Design decisions](#design-decisions)
- [How it stays undetected](#how-it-stays-undetected)
- [Coverage and resume](#coverage-and-resume)
- [Privacy of the crawling account](#privacy-of-the-crawling-account)
- [Scaling](#scaling-from-1-to-thousands-of-profiles)
- [Known limitations](#known-limitations)
- [Why not the Graph API?](#why-not-the-graph-api)
- [Responsible use](#responsible-use)
- [Tests](#tests)
- [Project layout](#project-layout)

---

## Setup

Requires Windows, macOS or Linux, Python 3.11+, and Google Chrome (or Playwright's Chromium,
by setting `channel: null` in `config.yaml`).

```powershell
git clone <this repo> fb-crawler; cd fb-crawler
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"               # add ",stealth" for patchright
playwright install chromium           # only needed if not using installed Chrome
fbcrawl login                         # opens Chrome: YOU log in by hand
```

`fbcrawl login` opens a visible Chrome window using the persistent profile
`.browser-profile/`, then waits up to 10 minutes. It checks every 2 seconds for
Facebook's `c_user` session cookie. It **never** types credentials, and it never decides
you're logged in from the URL. Once the cookie appears it prints
`Logged in, session saved`, closes the browser and exits. Every later run reuses that
session.

Use a **secondary account**, and run the crawler from a home connection, not a cloud server.

## How to run

```powershell
fbcrawl crawl https://www.facebook.com/TinyTrouble3/reels/    # any profile or video/reel URL
fbcrawl crawl <url> --tabs timeline,reels --max-posts 200      # subset / cap per tab
fbcrawl crawl-file urls.txt                                    # many, one at a time, with cool-downs
fbcrawl crawl-file urls.txt --profile-cap-min 30 --stop-at 21:15  # breadth-first, then 2nd pass; hard stop
powershell -NoExit -File scripts\run_crawl.ps1 [-Log x.log] [fbcrawl args]  # own window, live UTF-8 log
fbcrawl status                                                 # checkpoint per profile and tab
fbcrawl resume <profile_key>                                   # continue unfinished tabs from saved cursors
fbcrawl download-media [profile_key]                           # (re)download images and videos
fbcrawl reparse <profile_key>                                  # rebuild all JSON from raw dumps, no crawling
python scripts/package_output.py                               # privacy check + zip data/ for upload
```

### URLs it accepts

`facebook.com/<user>` and any of its tabs, `profile.php?id=<id>&sk=...`,
`/people/<name>/<id>`, `/reel/<id>`, `/watch/?v=<id>`, `/<user>/videos/<id>`,
`/videos/<id>`, `fb.watch/<code>`, and `/share/r/...` or `/share/v/...` (these redirect).

For a video link, the crawler opens it and reads the owner from the `Video.owner`
object in the captured JSON. If that's missing it falls back to `og:url` or the canonical
link, then crawls that owner's whole profile. The profile key is the numeric id.

All tuning lives in [`config.yaml`](config.yaml): browser engine (Playwright or
patchright), Chrome channel, locale, timezone, viewport, pacing, stall thresholds, caps.

## Output

```
data/
  summary.json                     one row per profile: counts + end reached per tab
  crawl.sqlite                     checkpoints, seen ids, media files (local state; never packaged)
  <profile_key>/
    profile.json
    posts.jsonl                    one post per line, newest first
    reels.json
    videos.json                    Videos tab; items that are also reels carry duplicate_of_reel
    crawl_report.json              per tab: status, end_reached, items, stalls, reloads, pagination query
    media/profile/                 profile_photo.jpg, cover_photo.jpg
    media/images/                  post photos, reel/video thumbnails
    media/videos/                  <id>.mp4 + <id>.info.json (yt-dlp)
    raw/<tab>/<seq>_<query>.json   scrubbed GraphQL responses (see Privacy)
    raw/<tab>/<seq>_SSR.json       scrubbed embedded data from each page load
```

All media paths inside the JSON are **relative to the profile folder**
(`media/videos/1168813099459069.mp4`). Every post, reel and video has a `raw_ref`
pointing to the dump it was extracted from.

<details><summary>profile.json</summary>

```json
{
  "id": "61596937344919", "username": "TinyTrouble3", "name": "Tiny Trouble",
  "type": "page", "bio": "Tiny boss, big attitude! ...", "category": "Digital creator",
  "verified": false,
  "followers": 90000, "followers_text": "90K followers",
  "following": 0, "following_text": "0 following",
  "likes": null, "likes_text": null,
  "friends": null, "friends_text": null,
  "profile_photo": {"url": "https://scontent...", "width": 1254, "height": 1254, "local_path": "media/profile/profile_photo.jpg"},
  "cover_photo": {"url": "https://scontent...", "width": 960, "height": 356, "local_path": "media/profile/cover_photo.jpg"},
  "intro_items": {"category": "Digital creator"},
  "about": [{"field_type": "bio", "text": "..."}, {"field_type": "profile_email", "text": "..."}],
  "links": null, "profile_key": "61596937344919"
}
```
`friends` is only set for personal profiles; pages have none, so it's `null`.
</details>

<details><summary>a post (posts.jsonl)</summary>

```json
{
  "id": "122098929141564578", "story_id": "UzpfST...", "type": "reel",
  "permalink": "https://www.facebook.com/reel/1773161093767290/",
  "created_time": "2026-11-28T04:19:30+00:00", "created_unix": 1764303570,
  "author": {"id": "61596937344919", "name": "Tiny Trouble"},
  "text": "Mom Gets a Kiss. Dad Gets Shoelace Duty. ... #familyfun #funnybaby",
  "photos": [],
  "videos": [{"id": "1773161093767290", "type": "reel", "permalink": "...", "thumbnail": {...},
              "duration_s": 10.041, "view_count": 2600000, "local_path": "media/videos/1773161093767290.mp4"}],
  "reaction_count": 24928, "reaction_count_text": null,
  "reactions_breakdown": [{"type": "Like", "count": 22408, "text": "22K"}, {"type": "Love", "count": 1835, "text": "1.8K"}, ...],
  "comment_count": 306, "share_count": 416, "share_count_text": "416",
  "view_count": 2600000,
  "hashtags": ["familyfun", "funnybaby", "funnymoments"], "mentions": null, "links": null,
  "location": null, "shared_post": null,
  "raw_ref": "raw/timeline/0123_ProfileCometTimelineFeedRefetchQuery.json"
}
```
`reaction_count_text` is `null` because Facebook sends no display text for the *total*,
only the number. The per-type text (e.g. "22K" for Like) is kept in `reactions_breakdown`.
</details>

<details><summary>a reel (reels.json)</summary>

```json
{
  "id": "1773161093767290", "type": "reel", "post_id": "122098929141564578",
  "permalink": "https://www.facebook.com/reel/1773161093767290/",
  "caption": "Mom Gets a Kiss. ...", "created_time": "2026-11-28T04:18:38+00:00",
  "duration_s": 10.041, "view_count": 2600000,
  "reaction_count": 24928, "reactions_breakdown": [...], "comment_count": 306, "share_count": 416,
  "thumbnail": {"url": "...", "width": null, "height": null}, "thumbnail_local_path": "media/images/thumb_1773161093767290.jpg",
  "playable_url_hd": null, "playable_url_sd": null,
  "owner": {"id": "61596937344919", "name": "Tiny Trouble"}, "music": null,
  "hashtags": [...], "local_path": "media/videos/1773161093767290.mp4",
  "ytdlp_info_path": "media/videos/1773161093767290.info.json"
}
```
</details>

## Results

<!-- RESULTS:START -->
| # | Profile | Key | Posts | Reels | Videos (dup. of reels) | End reached (timeline / reels / videos) | Status |
|---|---|---|---|---|---|---|---|
| 1 | TinyTrouble3 | 61596937344919 | 16 | 15 | 15 (15) | ✅ / ✅ / ✅ | complete, 0 stalls |
| 2 | digitalsophiaaa | 61594721986494 | 155 | 153 | 153 (153) | ✅ / ✅ / ✅ | complete, 0 stalls |
| 3 | profile.php?id=61596767847159 | 61596767847159 | 36 | 33 | 32 (32) | ✅ / ✅ / ✅ | complete, 0 stalls |
| 4 | Alexander.Blake5p | 61595241673260 | 70 | 50 ¹ | – | ⏸ / – / – | **partial**: hit the 30-min per-profile cap on the breadth-first pass, during the timeline; checkpoint saved, resumable |
| 5 | profile.php?id=61596822062123 | 61596822062123 | 21 | 21 | 21 (21) | ✅ / ✅ / ✅ | complete, 0 stalls |
| 6 | alexnazarovfilm | – | – | – | – | – / – / – | **not crawled**: failed in the 17:00 network drop; the Facebook session had ended before its retry slot |
| 7 | profile.php?id=100046911284829 | 100046911284829 | 155 | 49 ¹ | – | ⏸ / – / – | **partial**: stopped by the 21:15 hard stop at 157 timeline items; checkpoint saved, resumable |
| 8 | profile.php?id=61595419017309 | 61595419017309 | 38 | 36 | 36 (36) | ✅ / ✅ / ✅ | complete, 0 stalls |

✅ = the tab ended on `page_info.has_next_page=false`. ⏸ = stopped with a saved cursor;
`fbcrawl resume <key>` continues from it.

¹ Reels found inside the captured timeline posts. The Reels tab itself wasn't reached.

Counts come from the output files (`crawl_report.json` per profile, `data/summary.json`).
"Reels" counts every reel object found, including reels embedded in timeline posts, so it
can exceed the Reels tab's item count (digitalsophiaaa: 143 tab items, 153 reels). On these
creator profiles, the Videos tab lists the same clips as the Reels tab, so every video is
also a reel (`duplicate_of_reel`).
<!-- RESULTS:END -->

The crawled data is here: **[Google Drive folder](https://drive.google.com/drive/folders/1ko1IwqdU0FwZcpNhbpKBXbzi3PEiLjK6?usp=drive_link)**. Every zip passed the
privacy check.
- `fb-crawl-metadata-all.zip` (29 MB) holds all 8 profiles' JSON outputs, thumbnails, post
  images, profile and cover photos, and each video's yt-dlp `.info.json`. It has no video
  files and no raw dumps. It's built with
  `python scripts/package_output.py --metadata-only --out dist/fb-crawl-metadata-all.zip`.
- `fb-crawl-<key>[-<name>].zip` is one per profile, with everything including videos and the
  scrubbed raw dumps. They're built with `python scripts/package_output.py --per-profile`.

### What happened during the crawl (3 Dec 2026)
- **16:20–17:00:** profiles 1–2 finished with 0 stalls.
- **17:00–17:31:** the internet connection to Facebook dropped. Requests were reset
  ("connection forcibly closed") and `Page.goto` timed out on About pages. The crawler at the
  time logged each affected profile as failed and moved on. No data was corrupted: each
  profile's checkpoints held everything captured up to the drop.
- **The fix:** network errors are now treated as stalls (see
  [Network errors are stalls](#network-errors-are-stalls-not-failures)):
  - a 2–5 min backoff, then resume from the saved cursor
  - failure only after 3 backoffs
  - doubled cool-downs if drops repeat
- **18:08 retry batch:** breadth-first, 30-min cap per profile, hard stop at 21:15.
  - Profile 3 resumed: About and Timeline were already done, so it continued with Reels.
  - Profiles 3, 5 and 8 completed with 0 stalls.
  - Profile 4 hit the cap.
  - Profile 7 was stopped by the hard stop.
- **About 19:45–20:50:** the crawl paused because a text selection in its console window
  blocked output. Pressing Esc resumed it.
- **21:15:** the follow-up batch found that the Facebook session had ended (no `c_user`
  cookie). The crawler refuses to run without a session and never logs in by itself, so it
  stopped there. Profile 6 had no turn left.
- **22:30, a bug found while resuming profile 7:** the privacy scrubber ran before the
  pagination cursor was read. Profile 7's cursor happened to contain text the scrubber
  matched, so the saved cursor was altered and Facebook returned nothing after it.
  - **Fix (`70f7041`):** cursors are read from the response before scrubbing. They live only
    in the local SQLite database, which is never packaged. The dumps on disk are still
    scrubbed.
  - A cursor already damaged is detected. That tab restarts from the top, and seen ids skip
    the posts already captured.
  - The other 16 saved cursors were not affected.
- **After submission:** the crawl continues for profiles 4, 6 and 7. This table and the
  zips will be updated when it finishes.

---

## Design decisions

### Capture Facebook's own JSON, not the page's HTML or CSS
Facebook's web app (Comet) gets all its data as GraphQL JSON: POSTs to `/api/graphql/`
plus preloaded results embedded in the first HTML load. The crawler:

1. **Listens to every response** (`page.on("response")`). A body can hold several JSON
   documents, one per line for `@defer`/`@stream` chunks, sometimes behind a
   `for (;;);` guard. It is split with `json.JSONDecoder.raw_decode`. Each response is
   tagged with `fb_api_req_friendly_name` and `doc_id` from the request's form data.
2. **Reads the embedded data** in `<script type="application/json">` blocks
   (`… "adp_<Query>RelayPreloader_…", {"__bbox": {"result": …}}`). That holds each tab's
   first page, the profile header and the About sections.
3. **Extracts by type, not by path.** It walks the JSON and picks objects by `__typename`
   (`Story`, `Video`, `Photo`, `User`, `Page`). Facebook spreads one object over many partial
   copies (the same Story id appears under `content`, `context_layout`, `feedback`, …), so
   copies are grouped by id and searched breadth-first; the shallowest match wins. Every
   field name is in one file, [`fbcrawl/extract/fields.py`](fbcrawl/extract/fields.py).

Why this beats the alternatives:
- **CSS selectors** break every time the class names change, which happens constantly. They
  also only see what's rendered: no exact counts, no ids, no cursors.
- **Plain HTTP requests** to GraphQL need valid `fb_dtsg`/`lsd` tokens, the right `doc_id`
  and dozens of `__relay_internal__pv__*` variables that change often. They also send
  traffic no real browser produces, which is the easiest kind to flag.
- **A real browser plus network capture** gets exactly the requests Facebook's own client
  makes, with exact numbers, ids and pagination cursors.

### Keep raw dumps and parse offline
Every relevant response is saved under `raw/` before it is parsed. Output JSON is always
rebuilt from these dumps (`fbcrawl reparse`), so:
- When an extractor is wrong, or Facebook renames a field, you fix `fields.py` and reparse.
  **No re-crawl**, and no extra requests to Facebook. This happened during development:
  the full-size profile photo, category, bio, the reel/post cross-fill, and the Videos-tab
  duplicates were all fixed after the first crawl, using only reparse.
- Crawling (slow, rate-limited, risky) is separate from parsing (fast, safe, repeatable).

### Download media separately
Images and videos come from Facebook's file servers (`*.fbcdn.net`) over plain HTTP,
**outside the browser session**:
- **Images:** httpx (async), 5 at a time, with retries and backoff, de-duplicated by sha256.
- **Videos and reels:** yt-dlp on the permalink with `--write-info-json`. Timeline and reels
  responses carry no progressive video URL (playback uses DASH), so yt-dlp resolves a fresh
  one. The direct HD/SD URL is a fallback.
- **Tracking:** every file is recorded in SQLite (status, bytes, sha256, local path), so a
  rerun only fetches what's missing.

Media signed URLs expire, so the downloader for a profile starts **right after that
profile is captured**. It runs during the cool-down before the next profile.

### Persistent profile, installed Chrome
The crawler uses installed Google Chrome (`channel: chrome`) with one persistent user-data
directory. That gives it a genuine Chrome fingerprint, and Chrome's H.264 codecs, which
reels need to play. Playwright's bundled Chromium lacks them. The user agent is left as the
browser's own, because a hand-pinned UA that disagrees with the real version and its
`sec-ch-ua` client hints is itself a red flag.

## How it stays undetected

Everything below is configured in `config.yaml`.

**Session and environment**
- One persistent browser profile, reused on every run, so there are no repeated logins.
- The same Chrome, user agent, locale (`en-US`), timezone (`Asia/Kolkata`) and viewport on
  every run.
- A visible window by default, run from a home connection.
- One browser per account, and never two profiles crawled at once.
- `--disable-blink-features=AutomationControlled` on Playwright. Switching to
  **patchright** (`browser.engine: patchright`), an open-source drop-in fork that patches
  common automation leaks, is a one-line change.

**Pacing**
- Scrolling uses `mouse.wheel` in small random steps (120–380 px), with an occasional small
  scroll back up and random mouse moves.
- 2–7 s random wait between scroll steps.
- A 20–60 s "reading pause" every 15–30 scrolls.
- Sessions are capped at about 45 minutes, then a cool-down.
- 2–4 min between profiles, and a daily cap on profiles (10).
- About pages are only *loaded*, never scrolled, with a reader's dwell time. The reels
  shelf that About pages mount (`ProfileCometAppSectionFeed*`, about 8.5 MB each, a
  duplicate of the Reels tab) is **not requested at all**.

**Fewer requests overall**
- Each item is fetched once, and media is downloaded outside the browser.
- Nothing is re-crawled to fix parsing.
- Resume starts at the saved cursor instead of re-scrolling from the top.

**Danger detection: stop, don't fight**
- Checked after every page load and every 5 scroll cycles.
- Signs:
  - the URL contains `/checkpoint/` or `/login`
  - the page says "temporarily blocked", "confirm it's you" or "suspended"
  - a CAPTCHA frame appears
- On any of these, the crawler saves the checkpoint, stops and prints a clear message.
  **It never tries to solve or bypass a CAPTCHA or checkpoint.** A person handles it in a
  normal browser.

## Coverage and resume

### A tab is finished only at its true end
For each tab, the crawler learns the pagination query at runtime: the first response with
a `cursor` variable, new items for that tab and a `page_info`. It records that query's
`end_cursor` after every batch. It takes the **shallowest** `page_info` in a response,
because comment lists inside posts have their own deeper ones. A tab is marked `complete`
**only** when that query returns `has_next_page: false` (or the first page already says so).

Pagination queries seen so far:

| Tab | Query | Where `page_info` sits |
|---|---|---|
| Timeline | `ProfileCometTimelineFeedRefetchQuery` | `data.page_info` (its own streamed chunk) |
| Reels | `ProfileCometAppCollectionReelsRendererPaginationQuery` | `node.aggregated_fb_shorts.page_info` |
| Videos (creator/page) | `PagesCometChannelTabAllVideosCardImplPaginationQuery` | `page_info` |

### Stalls
Anything else that stops progress is a **stall**:
- no new items after 5 scroll cycles
- no GraphQL response for 30 s
- a "Something went wrong" style banner

Recovery, in order:
1. Wait, with backoff.
2. Scroll up a little and back down.
3. Reload the tab and **resume from the saved cursor**.

After 3 failed attempts the tab is marked `stalled` with the reason, and the crawler moves on.
`fbcrawl resume <key>` continues it later.

### Network errors are stalls, not failures
A dropped connection (`net::ERR_CONNECTION_RESET` / `CLOSED` / `INTERNET_DISCONNECTED`, or a
`Page.goto` timeout) raises out of the tab. `Crawler.with_net_retry` catches it around
resolve, About and every tab:
1. It backs off for 2–5 minutes (`pacing.net_backoff_s`).
2. It reruns the step. The tab checkpoints after every batch, so the rerun **resumes from the
   saved cursor**, and finished tabs are skipped.
3. The profile is marked `failed` only after **3 failed backoffs** (`pacing.net_max_backoffs`).
4. From the second network drop on, every cool-down between profiles is **doubled**: repeated
   resets can mean Facebook is rate-limiting the IP.

Security walls are never retried. A login page, checkpoint, "confirm it's you" or CAPTCHA
stops the whole batch.

### Breadth-first batches and a hard stop
`crawl-file --profile-cap-min 30` gives each profile at most 30 minutes on the first pass.
When the time runs out, the current tab is saved as `capped` with its cursor, and the crawler
moves to the next profile. Once every profile has some data, a second pass resumes the
capped ones from their cursors.

`--stop-at 21:15` is a hard stop. Every loop and every cool-down checks it. The tab is saved
as `interrupted`, the outputs are written, pending media downloads finish, and
`fbcrawl resume <key>` continues later.

### Checkpoints
SQLite is updated after every batch with the tab status, the pagination query and its
`doc_id`, the last `end_cursor`, `has_next_page`, items seen, stalls, reloads and timestamps.
Seen item ids are stored too, so counts and de-duplication survive restarts.

### Resuming without scrolling from the top
1. Load the tab.
2. `page.route("**/api/graphql/**")` intercepts requests.
3. When the tab's own first pagination request goes out, the `cursor` inside its
   `variables` form field is **replaced with the saved `end_cursor`**
   (`fbcrawl.capture.rewrite_cursor`). It is sent on with `route.continue_(post_data=…)`.
4. Facebook returns the page after where we stopped, and its own client keeps paging from
   there.

The same trick powers the **proactive reload every 400 items**. Without it the DOM grows
until the tab slows down or crashes.

**Ctrl+C** is safe: the current batch is processed, the tab is saved as `interrupted` with
its cursor, and the process exits cleanly. `fbcrawl resume <key>` skips finished tabs and
continues the rest from their cursors.

## Privacy of the crawling account

A logged-in page is full of *your* data and secrets: CSRF tokens (`fb_dtsg`/`DTSGInitialData`,
`LSD`, `jazoest`), your user id and name, and your Messenger, notifications, search history
and settings. None of that belongs in a dataset.
[`fbcrawl/privacy.py`](fbcrawl/privacy.py) makes sure it never reaches disk:

1. **Allowlist.** Only profile-related GraphQL queries and embedded preloaded queries are
   saved: Profile, Timeline, Reel, Video, About, Hovercard, ChannelTab, AppSection, Tiles.
   Your account's own traffic is never parsed or saved: Messenger, chat, encrypted backups,
   notifications, search keywords and history, settings, time limits, call settings.
2. **No raw HTML.** From each page load, only the allowlisted embedded results are kept,
   as JSON.
3. **Scrubbing** before every write:
   - token keys are removed
   - `viewer_*` objects (e.g. `viewer_actor`) are blanked
   - your account id and name are replaced with `REDACTED_VIEWER` everywhere
4. **Package guard.** `scripts/package_output.py` refuses to build the zip if any file
   contains your account id or name, or a token marker. It never includes HTML or the
   SQLite state. Your account's id and name are kept only in the local SQLite file, purely
   so this check can run.

## Scaling: from 1 to thousands of profiles

The single-machine tool is already split the way a fleet needs it to be:

1. **Discovery (browser).** The only stage that talks to `facebook.com`, and the only
   rate-limited one. It captures raw JSON and cursors.
2. **Parsing (offline).** Pure functions over raw dumps. Any number of CPU workers can run
   it, and it can be re-run at any time (`reparse`).
3. **Media (plain HTTP).** Parallel downloads from the CDN, with no account involved.

At scale:

- **Job queue.** Profiles go into a queue (Redis streams, or Postgres with
  `SELECT … FOR UPDATE SKIP LOCKED`). Each job is a profile and its tabs. One very large
  profile is split into per-tab jobs, so tens of thousands of posts don't block one worker
  for days.
- **Worker = one account + one residential IP + one browser.** These are never shared, and
  a worker never runs two profiles in parallel. Accounts get IPs from the region they
  normally log in from.
- **Account pool.**
  - Each account has a health state (fresh, active, cooling, checkpointed, banned) and a
    rate budget: pages per hour, profiles per day, session minutes.
  - The scheduler only hands out jobs within that budget.
  - A checkpoint or block retires the account and returns its job to the queue.
- **Crawl state in Postgres.** The checkpoint table moves from SQLite to Postgres (tab
  status, pagination query, doc_id, end_cursor, seen ids). Any worker can resume any job,
  so a lost worker costs one batch, not the whole crawl.
- **Storage.**
  - Raw dumps and media go to S3 or another object store, keyed by sha256 so duplicates are
    stored once.
  - Metadata goes to Postgres, or to Parquet for analytics.
  - Parsing runs as a separate consumer of new raw objects.
- **Repeat crawls.** Store the newest post id or timestamp per profile and stop at the first
  item already seen. Refresh counts (reactions, views) on a separate, slower schedule.
- **Monitoring.**
  - Track, per account, IP and profile: block and checkpoint rate, stall rate per tab,
    items per minute, and the share of tabs that reach their true end.
  - Alert when a `doc_id` or `friendly_name` disappears, which means Facebook shipped a
    change. Then re-run `scripts/recon.py` and update `fields.py`.
- **Optional fast path: replay GraphQL directly.** Take a captured request (`doc_id` plus
  variables) and page with plain HTTP using the account's cookies and tokens. It is roughly
  10–50× faster and skips rendering, but it's much easier to detect: no rendering, no
  scrolling, perfectly regular timing, and a stale `__relay_internal__pv__*` variable set.
  Use it only for low-risk refreshes, within the same rate budget.

## Known limitations

- **Hidden data**
  - Friend lists and counts are hidden by many profiles' privacy settings. Pages and
    creator profiles have followers, not friends, so `friends` is `null`.
  - Some fields depend on the viewer or region (e.g. About items, some reels) and may be
    missing for one account and present for another.
  - Facebook sends **no display text for the total reaction count**, so
    `reaction_count_text` is `null` (the per-type text is in `reactions_breakdown`).
- **Facebook changes often**
  - `doc_id`s and JSON structure change frequently. The recon tool (`scripts/recon.py`)
    plus all field names living in `fields.py`, plus reparse from raw dumps, keep a fix
    small. The pagination query is learned at runtime, not hard-coded.
  - Personal (non-creator) profiles can use different tab queries than the creator/page
    profiles mapped above. The engine finds them automatically; new field names may need a
    `fields.py` entry.
- **Duplicates.** On creator profiles the Videos tab lists the same items as the Reels tab.
  They're kept in `videos.json` with `duplicate_of_reel`, and the report gives
  `unique_videos_and_reels`.
- **Expiring URLs.** Media URLs are signed and expire. Videos are re-resolved by yt-dlp from
  the permalink. An image whose URL has expired is marked failed; re-crawling the tab gets
  fresh URLs, because automatic image URL refresh isn't implemented.
- **Speed.** Per-account rate limits make large crawls slow by design, at roughly a few
  hundred items per hour per account.
- **Not covered:** the Photos tab and albums, full comment threads, and the reactor lists
  (who reacted).
- **Terms of service.** Meta's Terms prohibit automated collection without permission.
  This was built only for this assignment (see Responsible use).

## Why not the Graph API?

Meta's official Graph API cannot do this job:
- **Pages only.** The API returns a Page's posts and videos only for Pages you manage, or
  through *Page Public Content Access*, which needs Meta app review and business
  verification. Even then it covers only Pages.
- **No personal profiles.** Third-party apps can't read personal profiles' posts, reels or
  About data at all.
- **No research shortcut.** CrowdTangle, the old public-content tool, was shut down in
  August 2024. Its successor, the Meta Content Library, is only for approved academic and
  non-profit researchers, inside Meta's own environment.
- **Fields missing.** Even where API access exists, it doesn't return reel play counts or
  the per-type reaction breakdown the way the site shows them, and it gives no access to
  arbitrary public reels.

For arbitrary public profiles and reels there's no official route. That is why this
assignment asks for a crawler, and why the crawler is built conservatively.

## Responsible use

- **Data:** public data only, viewed exactly as a logged-in person would see it. No private
  content, no friends-only posts, no messages.
- **Account:** a secondary account, used at a human pace with daily caps. The crawler
  **stops** at any checkpoint, block or CAPTCHA and never tries to bypass one.
- **Credentials:** never handled by the code. A person logs in by hand, and the session
  stays in a local browser profile that is git-ignored and never packaged.
- **The crawling account:** its own data and tokens are never saved (see
  [Privacy](#privacy-of-the-crawling-account)), and the package guard enforces this.
- **Personal information:** crawled About sections can contain personal details such as
  public emails or phone numbers. Treat the dataset as personal data, share it only with
  the evaluators, and delete it after evaluation.
- **Purpose:** built for a hiring assignment, not for running at scale against Meta's
  Terms. Scaling as described above would need Meta's permission or a lawful basis such as
  approved research access.

## Tests

```powershell
python -m pytest -q        # 41 tests
```

They cover:
- the URL resolver (every pattern)
- the extractors, against fixtures shaped like real responses (profile, posts with the
  reaction breakdown, reels, owner filtering)
- the multi-JSON splitter and the `for (;;);` guard
- `rewrite_cursor`, and choosing the shallowest `page_info`
- checkpoint and resume across a simulated interruption, using a new process and SQLite
  state
- the privacy allowlist and scrubber

## Project layout

```
fbcrawl/
  cli.py            typer CLI
  browser.py        persistent Chrome/Chromium (Playwright or patchright), login wait
  capture.py        GraphQL + embedded-data capture, multi-JSON split, cursor rewrite
  crawler.py        tab loop, pacing, stalls and recovery, resume, proactive reload
  extract/fields.py ALL Facebook field names
  extract/parse.py  type-driven extractors (profile, posts, reels, videos)
  output.py         rebuild JSON outputs and reports from raw dumps
  media.py          httpx images + yt-dlp videos, tracked in SQLite
  privacy.py        allowlist, scrubber, crawling-account protection
  store.py          SQLite: checkpoints, seen ids, media, caps
  resolver.py       URL patterns, video owner lookup
  danger.py         checkpoint/block/CAPTCHA detection
scripts/
  recon.py          map a profile's GraphQL queries (Phase 0)
  recon_paths.py    list JSON paths of interesting keys in dumps
  run_crawl.ps1     run any fbcrawl command unbuffered (python -u) with a live UTF-8 log
  scrub_raw.py      migrate/scrub dumps written before privacy.py
  package_output.py privacy check + zip for upload
config.yaml         every tunable
DEMO.md             screen-recording script
```
