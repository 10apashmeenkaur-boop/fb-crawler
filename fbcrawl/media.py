"""Media downloader: plain HTTP (httpx) for images, yt-dlp for videos/reels.

Runs outside the browser session. Every file is tracked in SQLite (status,
bytes, sha256, local path) so a rerun only fetches what is missing.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import shutil
from pathlib import Path

import httpx
from rich.console import Console

from .config import resolve_path
from .output import write_outputs
from .store import Store

console = Console()
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif",
       "video/mp4": ".mp4", "video/webm": ".webm"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


class Expired(Exception):
    pass


async def _fetch(client: httpx.AsyncClient, url: str, dest_stem: Path, retries: int = 4) -> tuple[Path, int, str]:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            async with client.stream("GET", url, timeout=120) as r:
                if r.status_code in (403, 410):
                    raise Expired(f"HTTP {r.status_code} (signed URL expired)")
                r.raise_for_status()
                ext = EXT.get(r.headers.get("content-type", "").split(";")[0].strip(), dest_stem.suffix or ".bin")
                dest = dest_stem.with_suffix(ext)
                dest.parent.mkdir(parents=True, exist_ok=True)
                h, n = hashlib.sha256(), 0
                tmp = dest.with_suffix(ext + ".part")
                with open(tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(1 << 16):
                        f.write(chunk)
                        h.update(chunk)
                        n += len(chunk)
                tmp.replace(dest)
                return dest, n, h.hexdigest()
        except Expired:
            raise
        except Exception as e:  # network error, 5xx, timeout
            last = e
            await asyncio.sleep(2 ** attempt + random.random())
    raise last or RuntimeError("download failed")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ytdlp(permalink: str, out_stem: Path) -> tuple[Path, Path | None]:
    import yt_dlp

    fmt = "bv*+ba/b" if shutil.which("ffmpeg") else "b"
    opts = {
        "outtmpl": str(out_stem) + ".%(ext)s",
        "format": fmt,
        "writeinfojson": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 3,
        "fragment_retries": 3,
        "overwrites": False,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(permalink, download=True)
        path = Path(ydl.prepare_filename(info))
        if not path.exists():
            # merged output may have a different extension
            cands = [p for p in out_stem.parent.glob(out_stem.name + ".*") if p.suffix not in (".json", ".part")]
            path = cands[0] if cands else path
    info_path = out_stem.with_suffix(".info.json")
    return path, (info_path if info_path.exists() else None)


async def download_profile_media(cfg: dict, store: Store, key: str, log=console.print) -> dict:
    data_dir = resolve_path(cfg["paths"]["data_dir"])
    pdir = data_dir / key
    prof = store.get_profile(key) or {}
    mcfg = cfg.get("media", {})
    data = write_outputs(pdir, store, key, prof.get("numeric_id"), prof.get("username"))

    images: list[tuple[str, str, str, Path]] = []   # (item_id, kind, url, dest_stem)
    p = data["profile"]
    for kind in ("profile_photo", "cover_photo"):
        if p.get(kind) and p[kind].get("url"):
            images.append((kind, "profile", p[kind]["url"], pdir / "media" / "profile" / kind))
    for post in data["posts"]:
        for src in [post] + ([post["shared_post"]] if post.get("shared_post") else []):
            for ph in src["photos"]:
                if ph.get("url"):
                    images.append((ph["id"], "image", ph["url"], pdir / "media" / "images" / ph["id"]))
    videos: dict[str, dict] = {}
    for v in data["reels"] + data["videos"]:
        videos[v["id"]] = v
        if v.get("thumbnail") and v["thumbnail"].get("url"):
            images.append((v["id"], "thumb", v["thumbnail"]["url"], pdir / "media" / "images" / f"thumb_{v['id']}"))
    for post in data["posts"]:
        for v in post["videos"]:
            videos.setdefault(v["id"], v)

    # ---------------- images: httpx, 4-6 parallel, retry, sha256 dedupe
    sem = asyncio.Semaphore(int(mcfg.get("image_concurrency", 5)))
    ok = failed = skipped = 0

    async def do_image(client, item_id, kind, url, stem):
        nonlocal ok, failed, skipped
        row = store.media_get(key, item_id, kind)
        same_file = row and (row.get("url") or "").split("?")[0] == url.split("?")[0]
        if row and row["status"] == "done" and same_file and row["local_path"] and (pdir / row["local_path"]).exists():
            skipped += 1
            return
        async with sem:
            store.media_set(key, item_id, kind, url=url, attempts=(row or {}).get("attempts", 0) + 1)
            try:
                dest, n, sha = await _fetch(client, url, stem)
                dup = store.media_by_sha(key, sha)
                if dup and dup["local_path"] and (pdir / dup["local_path"]).exists() and (pdir / dup["local_path"]) != dest:
                    dest.unlink(missing_ok=True)
                    rel = dup["local_path"]
                else:
                    rel = dest.relative_to(pdir).as_posix()
                store.media_set(key, item_id, kind, status="done", local_path=rel, bytes=n, sha256=sha, error=None)
                ok += 1
            except Exception as e:
                store.media_set(key, item_id, kind, status="failed", error=str(e)[:300])
                failed += 1
            await asyncio.sleep(random.uniform(0.2, 0.8))

    headers = {"User-Agent": UA, "Referer": "https://www.facebook.com/"}
    async with httpx.AsyncClient(headers=headers, follow_redirects=True, http2=False) as client:
        await asyncio.gather(*(do_image(client, *j) for j in images))
    log(f"{key}: images {ok} downloaded, {skipped} already had, {failed} failed")

    # ---------------- videos: yt-dlp on the permalink, fallback to the direct playable URL
    vsem = asyncio.Semaphore(int(mcfg.get("video_concurrency", 2)))
    vok = vfail = vskip = 0

    async def do_video(client, v):
        nonlocal vok, vfail, vskip
        vid = v["id"]
        row = store.media_get(key, vid, "video")
        if row and row["status"] == "done" and row["local_path"] and (pdir / row["local_path"]).exists():
            vskip += 1
            return
        stem = pdir / "media" / "videos" / vid
        stem.parent.mkdir(parents=True, exist_ok=True)
        async with vsem:
            store.media_set(key, vid, "video", url=v.get("permalink"), attempts=(row or {}).get("attempts", 0) + 1)
            err = None
            try:
                path, info = await asyncio.to_thread(_ytdlp, v["permalink"], stem)
                if info:
                    store.media_set(key, vid, "info", status="done", local_path=info.relative_to(pdir).as_posix(),
                                    bytes=info.stat().st_size)
                store.media_set(key, vid, "video", status="done", local_path=path.relative_to(pdir).as_posix(),
                                bytes=path.stat().st_size, sha256=_sha256(path), error=None)
                vok += 1
                return
            except Exception as e:
                err = f"yt-dlp: {e}"[:300]
            for url in (v.get("playable_url_hd"), v.get("playable_url_sd")):
                if not url:
                    continue
                try:
                    dest, n, sha = await _fetch(client, url, stem.with_suffix(".mp4"))
                    store.media_set(key, vid, "video", status="done", local_path=dest.relative_to(pdir).as_posix(),
                                    bytes=n, sha256=sha, error=err + " | used direct URL")
                    vok += 1
                    return
                except Exception as e:
                    err = f"{err} | direct: {e}"[:300]
            store.media_set(key, vid, "video", status="failed", error=err)
            vfail += 1
            await asyncio.sleep(random.uniform(1, 3))

    async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
        await asyncio.gather(*(do_video(client, v) for v in videos.values()))
    log(f"{key}: videos {vok} downloaded, {vskip} already had, {vfail} failed")

    write_outputs(pdir, store, key, prof.get("numeric_id"), prof.get("username"))
    return store.media_stats(key)
