"""Zip crawled data for upload (Google Drive etc.), after a privacy check.

    python scripts/package_output.py                 # data/ -> dist/fb-crawl-data-<date>.zip
    python scripts/package_output.py --no-raw        # leave out raw GraphQL dumps (much smaller)
    python scripts/package_output.py --no-videos     # leave out video files
    python scripts/package_output.py --check-only    # run the privacy check, write nothing
    python scripts/package_output.py --per-profile [--profiles k1,k2]
                                                     # one zip per profile -> dist/profiles/, each checked

Included: profile.json, posts.jsonl, reels.json, videos.json, crawl_report.json,
data/summary.json, media/, and (unless --no-raw) the scrubbed raw/ dumps.
Never included: the SQLite state DB, any .html, partial downloads.

Privacy check (blocks the zip if anything is found): the crawling account's
id and name (from the local DB), and CSRF/session token markers.
"""

from __future__ import annotations

import argparse
import os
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


VIDEO_SUFFIXES = {".mp4", ".webm", ".mkv", ".mov", ".m4a"}


def select_files(data: Path, no_raw: bool, no_videos: bool, metadata_only: bool = False) -> list[Path]:
    out = []
    for f in sorted(data.rglob("*")):
        if not f.is_file() or f.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        if metadata_only and f.suffix.lower() in VIDEO_SUFFIXES:
            continue  # keep the .info.json next to each video, drop the video file
        parts = f.relative_to(data).parts
        if no_raw and "raw" in parts:
            continue
        if no_videos and any(parts[i:i + 2] == ("media", "videos") for i in range(len(parts) - 1)):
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


MEDIA_STORED = {".mp4", ".webm", ".jpg", ".jpeg", ".png", ".webp"}


def write_zip(out: Path, files: list[Path], base: Path, prefix: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".zip.part")
    size = 0
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            # media is already compressed; store it as is
            ctype = zipfile.ZIP_STORED if f.suffix.lower() in MEDIA_STORED else zipfile.ZIP_DEFLATED
            z.write(f, prefix / f.relative_to(base), compress_type=ctype)
            size += f.stat().st_size
    tmp.replace(out)
    print(f"wrote {out} ({len(files)} files, {size / 1e6:.1f} MB before compression, {out.stat().st_size / 1e6:.1f} MB zipped)")


def profile_names(db: Path) -> dict[str, str]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {k: (u or k) for k, u in con.execute("SELECT profile_key, username FROM profiles")}
    finally:
        con.close()


def per_profile(args) -> int:
    """One zip per profile, each privacy-checked on its own. A failing profile is skipped, not zipped."""
    data, db = Path(args.data), Path(args.db)
    ids, names = load_secrets(db)
    if not ids:
        print("refusing: the crawling account's id is unknown, so the privacy check cannot be done", file=sys.stderr)
        return 2
    labels = profile_names(db)
    keys = [k.strip() for k in args.profiles.split(",")] if args.profiles else sorted(
        d.name for d in data.iterdir() if d.is_dir() and d.name in labels)
    out_dir = Path(args.out) if args.out else ROOT / "dist" / "profiles"
    failed = 0
    for key in keys:
        pdir = data / key
        if not pdir.is_dir():
            print(f"{key}: no folder in {data}, skipped", file=sys.stderr)
            failed += 1
            continue
        files = select_files(pdir, args.no_raw, args.no_videos, args.metadata_only)
        problems = privacy_check(files, ids, names)
        if problems:
            print(f"{key}: PRIVACY CHECK FAILED in {len(problems)} file(s); not zipped", file=sys.stderr)
            for p in problems[:10]:
                print("  " + p, file=sys.stderr)
            failed += 1
            continue
        print(f"{key}: privacy check passed ({len(files)} files)")
        if args.check_only:
            continue
        label = re.sub(r"[^A-Za-z0-9._-]+", "_", labels.get(key) or key)
        name = f"fb-crawl-{key}.zip" if label == key else f"fb-crawl-{key}-{label}.zip"
        write_zip(out_dir / name, files, pdir, Path(key))
    return 3 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    data_default = ROOT / os.environ.get("FBCRAWL_DATA", "data")  # same switch as fbcrawl
    ap.add_argument("--data", default=str(data_default))
    ap.add_argument("--db", default=str(data_default / "crawl.sqlite"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-raw", action="store_true", help="skip raw/ GraphQL dumps")
    ap.add_argument("--no-videos", action="store_true", help="skip media/videos/")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--per-profile", action="store_true",
                    help="one zip per profile (dist/profiles/fb-crawl-<key>-<name>.zip), privacy check on each")
    ap.add_argument("--profiles", default=None, help="with --per-profile: comma list of profile keys (default: all)")
    ap.add_argument("--metadata-only", action="store_true",
                    help="JSON + images (thumbnails, photos) + video .info.json; no video files, no raw/")
    args = ap.parse_args()
    if args.metadata_only:
        args.no_raw = True
    if args.per_profile:
        return per_profile(args)

    data = Path(args.data)
    if not data.exists():
        print(f"no data directory at {data}", file=sys.stderr)
        return 1
    ids, names = load_secrets(Path(args.db))
    if not ids:
        print("refusing: the crawling account's id is unknown (run a crawl or scripts/scrub_raw.py first), "
              "so the privacy check cannot be done", file=sys.stderr)
        return 2
    files = select_files(data, args.no_raw, args.no_videos, args.metadata_only)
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
    write_zip(out, files, data, Path("data"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
