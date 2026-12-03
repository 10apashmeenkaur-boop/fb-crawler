"""Zip crawled data for upload (Google Drive etc.), after a privacy check.

    python scripts/package_output.py                 # data/ -> dist/fb-crawl-data-<date>.zip
    python scripts/package_output.py --no-raw        # leave out raw GraphQL dumps (much smaller)
    python scripts/package_output.py --no-videos     # leave out video files
    python scripts/package_output.py --check-only    # run the privacy check, write nothing

Included: profile.json, posts.jsonl, reels.json, videos.json, crawl_report.json,
data/summary.json, media/, and (unless --no-raw) the scrubbed raw/ dumps.
Never included: the SQLite state DB, any .html, partial downloads.

Privacy check (blocks the zip if anything is found): the crawling account's
id and name (from the local DB), and CSRF/session token markers.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import time
import zipfile
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE_SUFFIXES = {".sqlite", ".sqlite-journal", ".part", ".html", ".htm", ".ytdl"}
TEXT_SUFFIXES = {".json", ".jsonl", ".txt", ".csv", ".md", ".vtt", ".srt"}
TOKEN_MARKERS = ["DTSGInitialData", "DTSGInitData", "fb_dtsg", "jazoest", "async_get_token",
                 '"LSD"', "CurrentUserInitialData", "__user=", "c_user", "xs="]


def load_secrets(db: Path) -> tuple[list[str], list[str]]:
    if not db.exists():
        return [], []
    con = sqlite3.connect(str(db))
    try:
        rows = dict(con.execute("SELECT k, v FROM local_secrets").fetchall())
    except sqlite3.OperationalError:
        rows = {}
    con.close()
    vid = json.loads(rows["viewer_id"]) if "viewer_id" in rows else None
    names = json.loads(rows["viewer_names"]) if "viewer_names" in rows else []
    return ([str(vid)] if vid else []), [n for n in names if n and len(n) >= 3]


def select_files(data: Path, no_raw: bool, no_videos: bool) -> list[Path]:
    out = []
    for f in sorted(data.rglob("*")):
        if not f.is_file() or f.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        parts = f.relative_to(data).parts
        if no_raw and "raw" in parts:
            continue
        if no_videos and len(parts) >= 3 and parts[1:3] == ("media", "videos"):
            continue
        out.append(f)
    return out


def privacy_check(files: list[Path], ids: list[str], names: list[str]) -> list[str]:
    id_re = re.compile(r"(?<!\d)(" + "|".join(map(re.escape, ids)) + r")(?!\d)") if ids else None
    problems = []
    for f in files:
        if f.suffix.lower() not in TEXT_SUFFIXES:
            continue
        t = f.read_text(encoding="utf-8", errors="ignore")
        hits = []
        if id_re and id_re.search(t):
            hits.append("account id")
        if any(n in t for n in names):
            hits.append("account name")
        hits += [m for m in TOKEN_MARKERS if m in t]
        if hits:
            problems.append(f"{f}: {', '.join(hits)}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--db", default=str(ROOT / "data" / "crawl.sqlite"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-raw", action="store_true", help="skip raw/ GraphQL dumps")
    ap.add_argument("--no-videos", action="store_true", help="skip media/videos/")
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()

    data = Path(args.data)
    if not data.exists():
        print(f"no data directory at {data}", file=sys.stderr)
        return 1
    ids, names = load_secrets(Path(args.db))
    if not ids:
        print("refusing: the crawling account's id is unknown (run a crawl or scripts/scrub_raw.py first), "
              "so the privacy check cannot be done", file=sys.stderr)
        return 2
    files = select_files(data, args.no_raw, args.no_videos)
    problems = privacy_check(files, ids, names)
    if problems:
        print(f"PRIVACY CHECK FAILED in {len(problems)} file(s); nothing was zipped. Run scripts/scrub_raw.py.", file=sys.stderr)
        for p in problems[:20]:
            print("  " + p, file=sys.stderr)
        return 3
    print(f"privacy check passed: {len(files)} files, no account id/name or token markers")
    if args.check_only:
        return 0

    out = Path(args.out) if args.out else ROOT / "dist" / f"fb-crawl-data-{time.strftime('%Y%m%d-%H%M')}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            # media is already compressed; store it as is
            ctype = zipfile.ZIP_STORED if f.suffix.lower() in {".mp4", ".webm", ".jpg", ".jpeg", ".png", ".webp"} else zipfile.ZIP_DEFLATED
            z.write(f, Path("data") / f.relative_to(data), compress_type=ctype)
            size += f.stat().st_size
    print(f"wrote {out} ({len(files)} files, {size / 1e6:.1f} MB before compression, {out.stat().st_size / 1e6:.1f} MB zipped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
