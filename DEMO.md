# Demo script (5 minutes or less)

Record the whole screen with Win+G or OBS, with a large terminal font. The demo crawls
**TinyTrouble3** end to end into a separate `demo_data\` folder, so the final `data\` is
never touched. Times are targets.

## Before recording

1. Make sure no crawl is running and no crawler Chrome window is open. Both use the same
   browser session in `.browser-profile`.
2. Open **two** PowerShell windows in `C:\fb-crawler`. Window A runs the crawler and window B
   follows the log. In **both**, run:
   ```powershell
   cd C:\fb-crawler
   ```
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
   ```powershell
   $env:FBCRAWL_DATA = "demo_data"
   ```
   ```powershell
   $env:PYTHONUNBUFFERED = "1"; $env:PYTHONIOENCODING = "utf-8"
   ```
   `FBCRAWL_DATA=demo_data` sends all output **and** the state DB to `demo_data\`.
   `PYTHONUNBUFFERED=1` makes every line print and reach the log live; Python's `-u` flag
   does the same.
3. Start from an empty demo folder, so the crawl begins fresh:
   ```powershell
   Remove-Item -Recurse -Force demo_data -ErrorAction SilentlyContinue
   ```
4. **Don't click inside a running crawl window.** A text selection pauses its output, and
   the crawler blocks on its next line. If it happens, press Esc.

## 0:00 – 0:20  The saved session is reused
Window A:
```powershell
fbcrawl status
```
Say: "`fbcrawl login` saved my session in `.browser-profile`. I logged in by hand; the
crawler never types credentials. It checks only for the session cookie. This demo writes to
`demo_data`, so it starts with no profiles."

## 0:20 – 1:30  Start a crawl
Window A:
```powershell
python -u -m fbcrawl.cli crawl https://www.facebook.com/TinyTrouble3/reels/ 2>&1 | Tee-Object -FilePath demo.log -Append
```
Window B, to show the log filling line by line:
```powershell
Get-Content demo.log -Wait -Encoding Unicode
```
(Windows PowerShell's `Tee-Object` writes UTF-16, hence `-Encoding Unicode`.)

Point at:
- Chrome opens **already logged in**, with no login page.
- It reads the About sections without scrolling: `about: done (N duplicate reels-section requests not sent)`.
- Then Timeline → Reels → Videos:
  - `pagination query is ProfileCometTimelineFeedRefetchQuery (doc_id …)`
  - `+N (total M) cursor=… has_next=1`
  - random waits between scrolls, and `reading pause`

## 1:30 – 1:50  Interrupt
While the **timeline** is still paging (TinyTrouble3 has 16 posts, so do it early), click
window A and press **Ctrl+C**. The log shows
`timeline: interrupted; checkpoint saved at cursor …`. Then:
```powershell
fbcrawl status
```
Show the tab row: `interrupted`, the items seen and the saved cursor.

## 1:50 – 3:00  Resume from the saved cursor, not from the top
```powershell
python -u -m fbcrawl.cli resume 61596937344919 2>&1 | Tee-Object -FilePath demo.log -Append
```
Point at:
- Finished tabs are skipped: `already complete, skipping`.
- `resume from cursor …`, then `resume: <Query> cursor rewritten to saved cursor …`.
  The page's own first pagination request is intercepted and sent with the saved cursor,
  so Facebook returns the page **after** where we stopped.
- The item total continues from the earlier count; it doesn't restart.
- Every tab ends with `reached the true end` (`has_next_page=false`).

## 3:00 – 3:40  Media download (outside the browser)
Media downloads automatically after the crawl. Run it again to show that nothing is
fetched twice:
```powershell
fbcrawl download-media 61596937344919
```
Point at `already had N`: every file is tracked in SQLite with its sha256.

## 3:40 – 4:50  Output, and the privacy check
```powershell
explorer demo_data\61596937344919
```
```powershell
Get-Content demo_data\61596937344919\crawl_report.json
```
```powershell
Get-Content demo_data\61596937344919\posts.jsonl -TotalCount 1
```
```powershell
python scripts\package_output.py --check-only
```
Point at:
- the folders `media\profile`, `media\images` and `media\videos` (`.mp4` + `.info.json`)
- `raw\<tab>\` holds only profile queries and `_SSR.json` files, with **no HTML and none of
  my account's data**
- in the report: `end_reached: true` per tab, plus the counts
- in a post: its text, timestamp, reaction breakdown, comments, shares, and the relative
  `local_path`
- the `--check-only` output: `privacy check passed` (it checks `demo_data`, because
  `FBCRAWL_DATA` is set)

Close with: "`fbcrawl reparse <key>` rebuilds all of this JSON from `raw\` without
contacting Facebook. Network drops are handled as stalls: back off 2–5 minutes, then resume
from the cursor."

## After recording
```powershell
Remove-Item Env:FBCRAWL_DATA
```
The final data in `data\` was never touched. `demo_data\` and `demo.log` are git-ignored.
