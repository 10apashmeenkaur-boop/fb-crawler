"""Build all output JSON from the raw dumps (used by crawl, reparse and download-media)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .capture import extract_script_json, iter_bbox_results
from .extract.parse import Record, build
from .store import Store

RAW_FILE_RE = re.compile(r"^(\d{4,})_(.+)\.(json|html)$")


def max_seq(raw_dir: Path) -> int:
    best = 0
    if raw_dir.exists():
        for f in raw_dir.glob("*/*"):
            m = RAW_FILE_RE.match(f.name)
            if m:
                best = max(best, int(m.group(1)))
    return best


def load_records(profile_dir: Path) -> list[Record]:
    raw = profile_dir / "raw"
    files = []
    for f in raw.glob("*/*"):
        m = RAW_FILE_RE.match(f.name)
        if m:
            files.append((int(m.group(1)), f))
    files.sort()
    out: list[Record] = []
    for _, f in files:
        tab = f.parent.name
        ref = f.relative_to(profile_dir).as_posix()
        try:
            if f.suffix == ".html":
                continue  # legacy raw HTML is not read (and is removed by scripts/scrub_raw.py)
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("friendly_name") == "SSR":
                out.append(Record(ref, tab, "SSR", [x["result"] for x in d.get("results") or []]))
            else:
                out.append(Record(ref, tab, d.get("friendly_name"), d.get("payloads") or []))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _attach_media(data: dict, paths: dict[tuple[str, str], str]) -> None:
    prof = data["profile"]
    for kind in ("profile_photo", "cover_photo"):
        if prof.get(kind):
            prof[kind]["local_path"] = paths.get((kind, "profile"))
    for p in data["posts"]:
        for ph in p["photos"]:
            ph["local_path"] = paths.get((ph["id"], "image"))
        for v in p["videos"]:
            v["local_path"] = paths.get((v["id"], "video"))
        if p.get("shared_post"):
            for ph in p["shared_post"]["photos"]:
                ph["local_path"] = paths.get((ph["id"], "image"))
    for v in data["reels"] + data["videos"]:
        v["local_path"] = paths.get((v["id"], "video"))
        v["thumbnail_local_path"] = paths.get((v["id"], "thumb"))
        info = paths.get((v["id"], "info"))
        v["ytdlp_info_path"] = info


def _merge_ytdlp(profile_dir: Path, data: dict) -> None:
    """Fill gaps (caption, counts, time) from yt-dlp's info.json when the crawl lacked them."""
    for v in data["reels"] + data["videos"]:
        p = v.get("ytdlp_info_path")
        if not p:
            continue
        try:
            info = json.loads((profile_dir / p).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        fill = {
            "caption": info.get("description") or info.get("title"),
            "reaction_count": info.get("like_count"),
            "comment_count": info.get("comment_count"),
            "view_count": info.get("view_count"),
            "duration_s": info.get("duration"),
            "created_unix": info.get("timestamp"),
        }
        for k, val in fill.items():
            if v.get(k) in (None, "") and val not in (None, ""):
                v[k] = val
                v.setdefault("filled_from_ytdlp", []).append(k)
        if v.get("created_unix") and not v.get("created_time"):
            from .extract.parse import iso
            v["created_time"] = iso(v["created_unix"])


def write_outputs(profile_dir: Path, store: Store, profile_key: str, profile_id: str | None, username: str | None) -> dict:
    records = load_records(profile_dir)
    data = build(records, profile_id, username)
    _attach_media(data, store.media_paths(profile_key))
    _merge_ytdlp(profile_dir, data)

    prof = data["profile"]
    prof["profile_key"] = profile_key
    (profile_dir / "profile.json").write_text(json.dumps(prof, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(profile_dir / "posts.jsonl", "w", encoding="utf-8") as f:
        for p in data["posts"]:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    (profile_dir / "reels.json").write_text(json.dumps(data["reels"], indent=2, ensure_ascii=False), encoding="utf-8")
    (profile_dir / "videos.json").write_text(json.dumps(data["videos"], indent=2, ensure_ascii=False), encoding="utf-8")
    write_report(profile_dir, store, profile_key, data)
    write_summary(profile_dir.parent, store)
    return data


def write_report(profile_dir: Path, store: Store, profile_key: str, data: dict | None = None) -> dict:
    cps = store.checkpoints(profile_key)
    prof = store.get_profile(profile_key) or {}
    tabs = {}
    for c in cps:
        tabs[c["tab"]] = {
            "status": c["status"],
            "end_reached": c["status"] == "complete",
            "items_seen": c["items_seen"],
            "stalls": c["stalls"],
            "reloads": c["reloads"],
            "reason": c["reason"],
            "pagination_query": c["friendly_name"],
            "doc_id": c["doc_id"],
            "last_cursor": (c["end_cursor"] or "")[:24] + ("..." if c["end_cursor"] else ""),
        }
    started, finished = prof.get("started_at"), prof.get("finished_at") or time.time()
    report = {
        "profile_key": profile_key,
        "input_url": prof.get("input_url"),
        "base_url": prof.get("base_url"),
        "status": prof.get("status"),
        "counts": {
            "posts": len(data["posts"]) if data else None,
            "reels": len(data["reels"]) if data else None,
            "videos": len(data["videos"]) if data else None,
            "videos_also_in_reels": sum(1 for v in data["videos"] if v.get("duplicate_of_reel")) if data else None,
            "unique_videos_and_reels": len({v["id"] for v in data["videos"] + data["reels"]}) if data else None,
        },
        "notes": (["Videos tab items that are also reels are kept in videos.json with "
                   "duplicate_of_reel=<reel id>; count each id once."]
                  if data and any(v.get("duplicate_of_reel") for v in data["videos"]) else []),
        "tabs": tabs,
        "media": store.media_stats(profile_key),
        "duration_s": round(finished - started, 1) if started else None,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    (profile_dir / "crawl_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def write_summary(data_dir: Path, store: Store) -> None:
    rows = []
    for p in store.profiles():
        rp = data_dir / p["profile_key"] / "crawl_report.json"
        try:
            r = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows.append({
            "profile_key": p["profile_key"],
            "input_url": p["input_url"],
            "status": p["status"],
            **(r.get("counts") or {}),
            "end_reached": {t: v["end_reached"] for t, v in r.get("tabs", {}).items()},
        })
    (data_dir / "summary.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
