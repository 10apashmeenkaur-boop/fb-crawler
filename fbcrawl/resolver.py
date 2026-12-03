"""URL resolver: any supported Facebook URL -> what to crawl.

Pure parsing lives in `parse_url` (unit-tested). Video links and short/share
links need the browser to find the owner; see `resolve_in_browser`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

FB_HOSTS = {"facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com",
            "mbasic.facebook.com", "touch.facebook.com", "business.facebook.com"}
SHORT_HOSTS = {"fb.watch", "www.fb.watch"}
RESERVED = {
    "watch", "reel", "reels", "share", "profile.php", "videos", "groups", "pages",
    "story.php", "permalink.php", "photo", "photo.php", "events", "marketplace",
    "gaming", "login", "login.php", "checkpoint", "people", "hashtag", "search",
}
PROFILE_TABS = {"reels", "videos", "photos", "about", "friends", "followers", "following",
                "posts", "photos_by", "videos_by", "reels_tab", "mentions", "likes"}


@dataclass
class ParsedUrl:
    kind: str                     # "profile" | "video"
    username: str | None = None
    profile_id: str | None = None
    video_id: str | None = None
    needs_browser: bool = False   # redirects / owner lookup required
    url: str = ""

    @property
    def profile_key(self) -> str | None:
        return self.profile_id or (self.username.lower() if self.username else None)


def _norm(url: str) -> str:
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


def parse_url(url: str) -> ParsedUrl:
    url = _norm(url)
    u = urlparse(url)
    host = (u.hostname or "").lower()
    path = re.sub(r"/{2,}", "/", u.path or "/")
    parts = [p for p in path.split("/") if p]
    qs = parse_qs(u.query)

    if host in SHORT_HOSTS:
        return ParsedUrl("video", needs_browser=True, url=url)
    if host not in FB_HOSTS:
        raise ValueError(f"not a Facebook URL: {url}")
    if not parts:
        raise ValueError(f"no profile or video in URL: {url}")

    first = parts[0].lower()

    if first == "profile.php":
        pid = (qs.get("id") or [None])[0]
        if not pid:
            raise ValueError(f"profile.php without id: {url}")
        return ParsedUrl("profile", profile_id=pid, url=url)

    if first == "people" and len(parts) >= 3 and parts[2].isdigit():
        return ParsedUrl("profile", profile_id=parts[2], url=url)

    if first == "reel" and len(parts) >= 2:
        return ParsedUrl("video", video_id=parts[1], needs_browser=True, url=url)

    if first == "watch":
        vid = (qs.get("v") or [None])[0]
        if vid:
            return ParsedUrl("video", video_id=vid, needs_browser=True, url=url)
        raise ValueError(f"watch URL without v=: {url}")

    if first == "videos" and len(parts) >= 2:
        vid = next((p for p in parts[1:] if p.isdigit()), None)
        return ParsedUrl("video", video_id=vid, needs_browser=True, url=url)

    if first == "share" and len(parts) >= 3:
        # /share/r/<code>, /share/v/<code>, /share/<code>: all redirect
        return ParsedUrl("video", needs_browser=True, url=url)

    if first == "story.php" or first == "permalink.php":
        pid = (qs.get("id") or [None])[0]
        return ParsedUrl("video", profile_id=pid, needs_browser=True, url=url)

    if first in RESERVED:
        raise ValueError(f"unsupported Facebook URL: {url}")

    username = parts[0]
    # /<user>/videos/<id>  or /<user>/videos/<slug>/<id>
    if len(parts) >= 3 and parts[1].lower() == "videos":
        vid = next((p for p in parts[2:] if p.isdigit()), None)
        if vid:
            return ParsedUrl("video", username=username, video_id=vid, needs_browser=True, url=url)
    # /<user>/reels/<id> is not a real FB pattern; /<user>/reels/ is the tab
    return ParsedUrl("profile", username=username, url=url)


def base_url(profile_id: str | None, username: str | None) -> str:
    if username:
        return f"https://www.facebook.com/{username}"
    return f"https://www.facebook.com/profile.php?id={profile_id}"


def tab_url(base: str, tab: str) -> str:
    sk = {
        "timeline": None,
        "reels": "reels_tab",
        "videos": "videos",
        "photos": "photos",
        "about": "about",
    }.get(tab, tab)
    if "profile.php" in base:
        return base if sk is None else f"{base}&sk={sk}"
    if sk is None:
        return base
    path = {"reels_tab": "reels/"}.get(sk, sk)
    return f"{base}/{path}"


# --------------------------------------------------------------------------- #
# In-page id discovery (pure functions over HTML / payloads; unit-tested)
# --------------------------------------------------------------------------- #

_ID_PATTERNS = [
    re.compile(r'"userVanity":"[^"]*","userID":"(\d+)"'),
    re.compile(r'"userID":"(\d+)","userVanity"'),
    re.compile(r'"props":\{[^{}]*?"userID":"(\d+)"'),
    re.compile(r'"pageID":"(\d+)"'),
    re.compile(r'fb://profile/(\d+)'),
    re.compile(r'fb://page/\?id=(\d+)'),
    re.compile(r'"profile_owner":\{"id":"(\d+)"'),
]


def profile_id_from_html(html: str) -> str | None:
    for rx in _ID_PATTERNS:
        m = rx.search(html)
        if m:
            return m.group(1)
    return None


def meta_content(html: str, prop: str) -> str | None:
    m = re.search(
        rf'<meta[^>]+(?:property|name)="{re.escape(prop)}"[^>]+content="([^"]*)"', html
    ) or re.search(rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(prop)}"', html)
    return m.group(1).replace("&amp;", "&") if m else None


def canonical_link(html: str) -> str | None:
    m = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', html)
    return m.group(1).replace("&amp;", "&") if m else None


def video_owner_from_payloads(payloads: list, video_id: str | None) -> dict | None:
    """Find {id, name} of the owner of the Video (by id if known) in captured JSON."""
    from .capture import walk

    fallback = None
    for p in payloads:
        for d in walk(p):
            if d.get("__typename") != "Video":
                continue
            owner = d.get("owner") or d.get("video_owner")
            if not isinstance(owner, dict) or not owner.get("id"):
                continue
            o = {"id": str(owner["id"]), "name": owner.get("name"),
                 "url": owner.get("url") or owner.get("profile_url")}
            if video_id and str(d.get("id")) == str(video_id):
                return o
            fallback = fallback or o
    return fallback


def owner_from_meta(html: str) -> dict | None:
    """Fallback: og:url / canonical point at /<user>/videos/<id> or /reel/<id> pages."""
    for link in (meta_content(html, "og:url"), canonical_link(html)):
        if not link:
            continue
        try:
            p = parse_url(link)
        except ValueError:
            continue
        if p.username or p.profile_id:
            return {"id": p.profile_id, "username": p.username, "name": None}
    m = re.search(r'"owner":\{"__typename":"(?:User|Page)","id":"(\d+)"', html)
    if m:
        return {"id": m.group(1), "name": None}
    return None
