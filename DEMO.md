# Demo script (≤ 5 minutes)

Record the whole screen (Win+G / OBS). Keep the terminal font large. One profile,
end to end. Times are targets.

## 0:00 – 0:20  Setup and saved session
```powershell
cd C:\fb-crawler
.\.venv\Scripts\Activate.ps1
fbcrawl status
```
Say: "The browser profile in `.browser-profile` already holds my logged-in
session from `fbcrawl login`. The crawler never types credentials."

## 0:20 – 1:30  Start a crawl
```powershell
fbcrawl crawl https://www.facebook.com/TinyTrouble3/reels/
```
Point at:
- Chrome opens **already logged in** (no login screen).
- It visits About sections, then Timeline → Reels → Videos.
- Log lines: `pagination query is ...`, `+N (total M) cursor=... has_next=True`,
  `reading pause`, random waits between scrolls.

## 1:30 – 1:50  Interrupt
Press **Ctrl+C** in the middle of the Reels or Timeline tab.
Point at: `interrupted; checkpoint saved at cursor ...`.
```powershell
fbcrawl status
```
Show the tab row: `interrupted`, items seen, saved cursor.

## 1:50 – 3:00  Resume from the saved cursor
```powershell
fbcrawl resume <profile_key>
```
Point at:
- Completed tabs are skipped (`already complete, skipping`).
- `resume from cursor ...` then `resume: <Query> cursor rewritten to saved cursor ...`:
  the page's first pagination request is intercepted and sent with the saved
  cursor, so Facebook returns the page **after** where we stopped. Item totals
  continue from the previous count instead of restarting.
- It finishes with `reached the true end` (`has_next_page=false`).

## 3:00 – 3:40  Media download
Runs automatically after the crawl (outside the browser, plain HTTP + yt-dlp).
To show it on its own:
```powershell
fbcrawl download-media <profile_key>
```
Point at: `images N downloaded`, `videos N downloaded`, rerun shows `already had`.

## 3:40 – 4:50  Output
```powershell
explorer data\<profile_key>
Get-Content data\<profile_key>\crawl_report.json
Get-Content data\<profile_key>\profile.json
Get-Content data\<profile_key>\posts.jsonl -TotalCount 1
```
Point at: `media/profile`, `media/images`, `media/videos`, `raw/<tab>/` dumps,
`end_reached: true` per tab, counts, a post's text/timestamp/reaction counts and
its relative `local_path`. Mention `fbcrawl reparse <profile_key>` rebuilds all
JSON from `raw/` without touching Facebook.
