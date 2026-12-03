"""Type-driven extractors: walk captured JSON, pick objects by __typename.

Facebook spreads one logical object over many partial copies (the same Story id
appears under comet_sections.content, .context_layout, .feedback ...). We group
every copy by id and search the union breadth-first, so the shallowest value
wins and no path is hard-coded. Field names come from fields.py only.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Iterator

from . import fields as F

# --------------------------------------------------------------------------- #
# Generic helpers
# --------------------------------------------------------------------------- #

_COUNT_RE = re.compile(r"^\s*([\d.,]+)\s*([KMB])?\s*$", re.I)


def parse_count(text: Any) -> int | None:
    """'1.2K' -> 1200, '12,345' -> 12345, 17 -> 17."""
    if text is None:
        return None
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        return int(text)
    m = _COUNT_RE.match(str(text))
    if not m:
        return None
    num, suf = m.group(1), (m.group(2) or "").upper()
    if suf:
        try:
            val = float(num.replace(",", ""))
        except ValueError:
            return None
        return int(round(val * {"K": 1e3, "M": 1e6, "B": 1e9}[suf]))
    try:
        return int(num.replace(",", "").replace(".", ""))
    except ValueError:
        return None


def iso(ts: int | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()


def walk_with_parent(obj: Any) -> Iterator[tuple[dict, str | None]]:
    stack: list[tuple[Any, str | None]] = [(obj, None)]
    while stack:
        cur, pk = stack.pop()
        if isinstance(cur, dict):
            yield cur, pk
            for k, v in cur.items():
                if isinstance(v, (dict, list)):
                    stack.append((v, k))
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append((v, pk))


def typename(d: Any) -> str | None:
    return d.get("__typename") if isinstance(d, dict) else None


def bfs(roots: Iterable[dict], stop: Callable[[dict], bool], skip_keys: set[str] = frozenset()) -> Iterator[dict]:
    """Breadth-first over the union of `roots`; don't descend into dicts where stop() is true."""
    q = deque(roots)
    seen: set[int] = set()
    while q:
        d = q.popleft()
        if id(d) in seen:
            continue
        seen.add(id(d))
        yield d
        for k, v in d.items():
            if k in skip_keys:
                continue
            if isinstance(v, dict):
                if not stop(v):
                    q.append(v)
            elif isinstance(v, list):
                for x in v:
                    if isinstance(x, dict) and not stop(x):
                        q.append(x)
                    elif isinstance(x, list):
                        for y in x:
                            if isinstance(y, dict) and not stop(y):
                                q.append(y)


def first(dicts: Iterable[dict], keys: Iterable[str], cond: Callable[[Any], bool] = lambda v: v not in (None, "", [], {})) -> Any:
    keys = tuple(keys)
    for d in dicts:
        for k in keys:
            if k in d and cond(d[k]):
                return d[k]
    return None


def text_of(v: Any) -> str | None:
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        t = v.get("text")
        if isinstance(t, str):
            return t
    return None


def image_of(v: Any) -> dict | None:
    """Normalize an image-ish value to {url, width, height}."""
    if isinstance(v, str) and v.startswith("http"):
        return {"url": v, "width": None, "height": None}
    if not isinstance(v, dict):
        return None
    u = v.get("uri")
    if isinstance(u, str) and u.startswith("http"):
        return {"url": u, "width": v.get("width"), "height": v.get("height")}
    # nested image variants: take the largest (viewer_image is usually full size)
    best = None
    for k in ("photo", *F.PHOTO_IMAGE):
        if isinstance(v.get(k), dict):
            r = image_of(v[k])
            if r and (best is None or (r.get("width") or 0) > (best.get("width") or 0)):
                best = r
    if best:
        return best
    u = v.get("url")  # only a direct CDN file, never a facebook.com/photo page
    if isinstance(u, str) and u.startswith("http") and "fbcdn" in u:
        return {"url": u, "width": v.get("width"), "height": v.get("height")}
    return None


def count_of(v: Any) -> int | None:
    if isinstance(v, dict):
        for k in ("count", "total_count"):
            if k in v:
                return parse_count(v[k])
        return None
    return parse_count(v)


def strings(obj: Any) -> Iterator[str]:
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            yield cur
        elif isinstance(cur, dict):
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


HASHTAG_RE = re.compile(r"(?<!\w)#(\w+)", re.U)
MENTION_TEXT_RE = re.compile(r"(?<!\w)@(\w[\w.]+)")
URL_RE = re.compile(r"https?://[^\s<>\"']+")


# --------------------------------------------------------------------------- #
# Records from raw dumps
# --------------------------------------------------------------------------- #

@dataclass
class Record:
    """One captured response (or embedded SSR result) with where it came from."""
    raw_ref: str
    tab: str
    friendly_name: str | None
    payloads: list


@dataclass
class Group:
    id: str
    occ: list[dict] = field(default_factory=list)
    raw_ref: str | None = None
    tabs: set[str] = field(default_factory=set)
    parent_keys: set[str] = field(default_factory=set)


def group_by_type(records: list[Record], types: set[str]) -> dict[str, Group]:
    groups: dict[str, Group] = {}
    for r in records:
        for p in r.payloads:
            for d, pk in walk_with_parent(p):
                if typename(d) in types and d.get("id"):
                    gid = str(d["id"])
                    g = groups.get(gid)
                    if g is None:
                        g = groups[gid] = Group(gid, raw_ref=r.raw_ref)
                    g.occ.append(d)
                    g.tabs.add(r.tab)
                    if pk:
                        g.parent_keys.add(pk)
    return groups


# --------------------------------------------------------------------------- #
# Video
# --------------------------------------------------------------------------- #

def _video_stop(root_id: str) -> Callable[[dict], bool]:
    def stop(d: dict) -> bool:
        t = typename(d)
        if t in F.COMMENT_TYPES:
            return True
        if t in F.VIDEO_TYPES and str(d.get("id")) != root_id:
            return True
        return False
    return stop


def engagement(dicts: list[dict]) -> dict:
    reaction = None
    reaction_holder: dict | None = None
    for d in dicts:
        for k in F.REACTION_COUNT:
            if k in d:
                reaction = count_of(d[k])
                if reaction is not None:
                    reaction_holder = d
                    break
        if reaction is not None:
            break
    # Total-reactions display text only from the object that holds the total.
    # (i18n_reaction_count also exists on each top_reactions edge, e.g. "22K"
    # for Like; that is the per-type text, not the total.)
    reaction_text = None
    if reaction_holder is not None:
        t = reaction_holder.get(F.I18N_REACTION_COUNT)
        reaction_text = t if isinstance(t, str) else None
        if reaction_text is None and isinstance(reaction_holder.get("reaction_count"), dict):
            t = reaction_holder["reaction_count"].get("count_reduced") or reaction_holder["reaction_count"].get("i18n_count")
            reaction_text = t if isinstance(t, str) else None

    comments = None
    for d in dicts:
        if isinstance(d.get(F.COMMENT_TOTAL[0]), int):
            comments = d[F.COMMENT_TOTAL[0]]
            break
        for k in F.COMMENT_CONTAINERS:
            v = d.get(k)
            if isinstance(v, dict):
                inner = v.get("comments") if isinstance(v.get("comments"), dict) else v
                for ik in F.COMMENT_TOTAL_INNER:
                    if isinstance(inner.get(ik), int):
                        comments = inner[ik]
                        break
            elif k == "comment_count" and isinstance(v, int):
                comments = v
            if comments is not None:
                break
        if comments is not None:
            break

    share = None
    for d in dicts:
        for k in F.SHARE_COUNT:
            if k in d:
                share = count_of(d[k])
                if share is not None:
                    break
        if share is not None:
            break
    share_text = first(dicts, [F.I18N_SHARE_COUNT], lambda v: isinstance(v, str))

    views = None
    for d in dicts:
        for k in F.VIEW_COUNT:
            if k in d and not isinstance(d[k], bool):
                views = count_of(d[k])
                if views is not None:
                    break
        if views is not None:
            break
    views_text = None
    v = first(dicts, F.VIEW_COUNT_TEXT)
    if v is not None:
        views_text = text_of(v) or (v if isinstance(v, str) else None)
        if views is None:
            views = parse_count((views_text or "").split(" ")[0])

    breakdown = []
    tr = first(dicts, F.TOP_REACTIONS, lambda v: isinstance(v, dict) and isinstance(v.get("edges"), list))
    if tr:
        for e in tr["edges"]:
            if not isinstance(e, dict):
                continue
            node = e.get("node") or {}
            name = first([node], F.REACTION_NAME, lambda v: isinstance(v, str))
            txt = e.get(F.I18N_REACTION_COUNT)
            breakdown.append({"type": name, "count": count_of(e.get("reaction_count")),
                              "text": txt if isinstance(txt, str) else None})

    return {
        "reaction_count": reaction,
        "reaction_count_text": reaction_text,
        "reactions_breakdown": breakdown or None,
        "comment_count": comments,
        "share_count": share,
        "share_count_text": share_text,
        "view_count": views,
        "view_count_text": views_text,
    }


def extract_video(g: Group) -> dict:
    stop = _video_stop(g.id)
    dicts = list(bfs(g.occ, stop))
    hd = first(dicts, F.VIDEO_HD, lambda v: isinstance(v, str) and v.startswith("http"))
    sd = first(dicts, F.VIDEO_SD, lambda v: isinstance(v, str) and v.startswith("http"))
    dur = first(dicts, F.DURATION_S, lambda v: isinstance(v, (int, float)))
    if dur is None:
        ms = first(dicts, F.DURATION_MS, lambda v: isinstance(v, (int, float)))
        dur = round(ms / 1000, 3) if ms else None
    ts = first(dicts, F.CREATION_TIME, lambda v: isinstance(v, int) and v > 10**9)
    caption = None
    for k in F.VIDEO_CAPTION:
        caption = first(dicts, [k], lambda v: text_of(v) is not None)
        if caption is not None:
            caption = text_of(caption)
            break
    thumb = None
    for k in F.THUMBNAIL:
        v = first(dicts, [k])
        thumb = image_of(v)
        if thumb:
            break
    owner_raw = first(dicts, F.OWNER, lambda v: isinstance(v, (dict, list)) and v)
    if isinstance(owner_raw, list):
        owner_raw = owner_raw[0] if owner_raw and isinstance(owner_raw[0], dict) else None
    owner = {"id": str(owner_raw.get("id")) if owner_raw.get("id") else None, "name": owner_raw.get("name")} if isinstance(owner_raw, dict) else None
    permalink = first(dicts, F.PERMALINK, lambda v: isinstance(v, str) and "facebook.com" in v)
    is_reel = bool(first(dicts, F.REEL_HINTS)) or (permalink and "/reel/" in permalink) or "reels" in g.tabs
    if not permalink:
        permalink = f"https://www.facebook.com/reel/{g.id}" if is_reel else f"https://www.facebook.com/watch/?v={g.id}"
    music = first(dicts, F.MUSIC)
    if isinstance(music, dict):
        music = {k: music.get(k) for k in ("title", "track_title", "artist_name", "display_artist", "audio_type") if music.get(k)} or text_of(music)
    hashtags = sorted(set(HASHTAG_RE.findall(caption or "")))
    return {
        "id": g.id,
        "type": "reel" if is_reel else "video",
        "permalink": permalink,
        "caption": caption,
        "created_time": iso(ts),
        "created_unix": ts,
        "duration_s": dur,
        **engagement(dicts),
        "thumbnail": thumb,
        "playable_url_hd": hd,
        "playable_url_sd": sd,
        "owner": owner,
        "music": music,
        "hashtags": hashtags or None,
        "raw_ref": g.raw_ref,
    }


# --------------------------------------------------------------------------- #
# Story (post)
# --------------------------------------------------------------------------- #

def _story_scalar_stop(root_id: str) -> Callable[[dict], bool]:
    def stop(d: dict) -> bool:
        t = typename(d)
        if t in F.COMMENT_TYPES or t in F.VIDEO_TYPES or t in F.PHOTO_TYPES:
            return True
        if t in F.STORY_TYPES and str(d.get("id")) != root_id:
            return True
        return False
    return stop


def _story_media_stop(root_id: str) -> Callable[[dict], bool]:
    def stop(d: dict) -> bool:
        t = typename(d)
        if t in F.COMMENT_TYPES:
            return True
        if t in F.STORY_TYPES and str(d.get("id")) != root_id:
            return True
        return False
    return stop


def extract_photo(d: dict) -> dict:
    best = None
    for k in F.PHOTO_IMAGE:
        im = image_of(d.get(k)) if d.get(k) is not None else None
        if im and (best is None or (im.get("width") or 0) > (best.get("width") or 0)):
            best = im
    alt = first([d], F.ALT_TEXT, lambda v: isinstance(v, str))
    url = d.get("url") if isinstance(d.get("url"), str) else None
    return {"id": str(d.get("id")), "url": best["url"] if best else None,
            "width": best.get("width") if best else None, "height": best.get("height") if best else None,
            "alt_text": alt, "permalink": url}


def extract_story(g: Group, videos_by_id: dict[str, dict], all_stories: dict[str, Group] | None = None, depth: int = 0) -> dict:
    sdicts = list(bfs(g.occ, _story_scalar_stop(g.id), skip_keys={F.ATTACHED_STORY}))
    mdicts = list(bfs(g.occ, _story_media_stop(g.id), skip_keys={F.ATTACHED_STORY}))

    post_id = first(sdicts, F.STORY_NUMERIC_ID, lambda v: isinstance(v, (str, int)))
    ts = first(sdicts, F.CREATION_TIME, lambda v: isinstance(v, int) and v > 10**9)
    msg = first(sdicts, F.MESSAGE, lambda v: isinstance(v, dict) and isinstance(v.get(F.MESSAGE_TEXT), str))
    text = msg.get(F.MESSAGE_TEXT) if msg else None
    permalink = first(
        sdicts, F.PERMALINK,
        lambda v: isinstance(v, str) and "facebook.com" in v and any(s in v for s in ("/posts/", "/videos/", "/reel/", "/photo", "permalink", "story_fbid", "/permalink/")),
    ) or first(sdicts, F.PERMALINK, lambda v: isinstance(v, str) and "facebook.com" in v)

    mentions = []
    if msg:
        for r in msg.get(F.MESSAGE_RANGES) or []:
            ent = r.get("entity") if isinstance(r, dict) else None
            if isinstance(ent, dict) and typename(ent) in F.MENTION_ENTITY_TYPES:
                mentions.append({"id": ent.get("id"), "name": ent.get("name") or (text or "")[r.get("offset", 0): r.get("offset", 0) + r.get("length", 0)] or None,
                                 "url": ent.get("url") or ent.get("profile_url")})

    photos, vids, seen = [], [], set()
    for d in mdicts:
        t = typename(d)
        if not d.get("id") or str(d.get("id")) in seen:
            continue
        if t in F.PHOTO_TYPES:
            ph = extract_photo(d)
            if ph["url"]:
                photos.append(ph)
                seen.add(ph["id"])
        elif t in F.VIDEO_TYPES:
            vid = str(d["id"])
            v = videos_by_id.get(vid)
            if v:
                vids.append({k: v.get(k) for k in ("id", "type", "permalink", "playable_url_hd", "playable_url_sd", "thumbnail", "duration_s", "view_count")})
                seen.add(vid)

    links = set(URL_RE.findall(text or ""))
    ext = first(mdicts, F.EXTERNAL_URL, lambda v: isinstance(v, str) and v.startswith("http"))
    if ext:
        links.add(ext)
    place = first(sdicts, F.LOCATION, lambda v: isinstance(v, dict) and v.get("name"))
    location = {"id": place.get("id"), "name": place.get("name")} if place else None

    actors = first(sdicts, ("actors",), lambda v: isinstance(v, list) and v and isinstance(v[0], dict))
    author = {"id": actors[0].get("id"), "name": actors[0].get("name")} if actors else None

    shared = None
    att = first(g.occ, [F.ATTACHED_STORY], lambda v: isinstance(v, dict))
    if att and depth == 0:
        aid = str(att.get("id")) if att.get("id") else None
        ag = (all_stories or {}).get(aid) if aid else None
        if ag is None:
            ag = Group(aid or "attached", occ=[att], raw_ref=g.raw_ref)
        shared = extract_story(ag, videos_by_id, all_stories, depth=1)

    if shared:
        ptype = "shared"
    elif any(v.get("type") == "reel" for v in vids):
        ptype = "reel"
    elif vids:
        ptype = "video"
    elif photos:
        ptype = "photo"
    elif ext:
        ptype = "link"
    else:
        ptype = "status"

    out = {
        "id": str(post_id) if post_id else g.id,
        "story_id": g.id,
        "permalink": permalink,
        "created_time": iso(ts),
        "created_unix": ts,
        "type": ptype,
        "author": author,
        "text": text,
        "photos": photos,
        "videos": vids,
        **engagement(sdicts),
        "hashtags": sorted(set(HASHTAG_RE.findall(text or ""))) or None,
        "mentions": mentions or None,
        "links": sorted(links) or None,
        "location": location,
        "shared_post": shared,
        "raw_ref": g.raw_ref,
    }
    return out


# --------------------------------------------------------------------------- #
# Profile
# --------------------------------------------------------------------------- #

_COUNT_TEXT_RE = re.compile(
    r"([\d][\d.,]*\s*[KMB]?)\s+(followers?|following|friends?|likes?)\b", re.I
)


def _counts_from_strings(it: Iterable[str]) -> dict:
    out: dict[str, dict] = {}
    for s in it:
        if len(s) > 200:
            continue
        for m in _COUNT_TEXT_RE.finditer(s):
            word = F.COUNT_WORDS.get(m.group(2).lower())
            if word and word not in out:
                out[word] = {"count": parse_count(m.group(1).replace(" ", "")), "text": m.group(0).strip()}
    return out


def extract_profile(records: list[Record], profile_id: str | None, username: str | None) -> dict:
    groups = group_by_type(records, F.PROFILE_TYPES)
    g = groups.get(str(profile_id)) if profile_id else None
    if g is None and username:
        for cand in groups.values():
            if any(str(o.get("username") or o.get("vanity") or "").lower() == username.lower() for o in cand.occ):
                g = cand
                break
    occ = list(g.occ) if g else []
    # Header sub-objects (e.g. header_top_row.profile_user, which holds the full-size
    # profilePhoto) carry the profile's id but no __typename.
    pid_s = g.id if g else (str(profile_id) if profile_id else None)
    if pid_s:
        for r in records:
            if r.tab not in ("timeline", "about"):
                continue
            for p in r.payloads:
                for d, _ in walk_with_parent(p):
                    if d.get("__typename") is None and str(d.get("id")) == pid_s and d.get("name"):
                        occ.append(d)

    def stop(d: dict) -> bool:
        t = typename(d)
        return (t in F.PROFILE_TYPES and str(d.get("id")) != pid_s) or t in F.STORY_TYPES or t in F.COMMENT_TYPES

    dicts = list(bfs(occ, stop)) if occ else []
    name = first(occ, ("name",), lambda v: isinstance(v, str))
    pic = None
    # profilePhoto = {"id": <photo id>, "viewer_image": {width, height}} (no URL); the
    # full-size file is on the Photo object with that id, often in another payload.
    pp = first(dicts, ["profilePhoto"], lambda v: isinstance(v, dict) and v.get("id"))
    if pp:
        photos = group_by_type(records, F.PHOTO_TYPES)
        if str(pp["id"]) in photos:
            ph = extract_photo({"__typename": "Photo", "id": pp["id"],
                                **{k: v for o in photos[str(pp["id"])].occ for k, v in o.items() if k in F.PHOTO_IMAGE}})
            if ph["url"]:
                pic = {"url": ph["url"], "width": ph["width"], "height": ph["height"], "photo_id": str(pp["id"])}
    if not pic:
        for k in F.PROFILE_PIC:
            pic = image_of(first(dicts, [k], lambda v: image_of(v) is not None))
            if pic:
                break
    cover = None
    cv = first(dicts, F.COVER, lambda v: isinstance(v, dict))
    if cv:
        imgs = [image_of(d.get(k)) for d in bfs([cv], lambda d: False) for k in F.PHOTO_IMAGE if isinstance(d.get(k), dict)]
        imgs = [i for i in imgs if i]
        cover = max(imgs, key=lambda i: i.get("width") or 0) if imgs else image_of(cv)

    bio = None
    for d in (x for r in records for p in r.payloads for x in bfs([p] if isinstance(p, dict) else [], lambda d: typename(d) in F.STORY_TYPES)):
        for k in F.BIO:
            if k in d and text_of(d[k]):
                bio = text_of(d[k])
                break
        if bio:
            break
    category = first(dicts, F.CATEGORY, lambda v: isinstance(v, str)) or text_of(first(dicts, F.CATEGORY, lambda v: text_of(v) is not None))
    verified = bool(first(dicts, F.VERIFIED, lambda v: v is True))
    uname = username or first(occ, F.USERNAME, lambda v: isinstance(v, str))
    is_page = any(first(dicts, [k], lambda v: v not in (None, False)) is not None for k in F.PAGE_MARKERS) or (g is not None and any(typename(o) == "Page" for o in occ)) or bool(category)

    # Header counts: look in profile-ish payloads first (header/about/intro queries + SSR).
    prof_strings: list[str] = []
    for r in records:
        if r.tab in ("timeline", "about") or (r.friendly_name and re.search(r"Header|About|Intro|Tiles|Social", r.friendly_name)):
            for p in r.payloads:
                for d, pk in walk_with_parent(p):
                    if typename(d) in F.STORY_TYPES:
                        continue
                    t = d.get("text")
                    if isinstance(t, str):
                        prof_strings.append(t)
    counts = _counts_from_strings(prof_strings)

    about: list[dict] = []
    seen_about = set()
    for r in records:
        if r.tab != "about" and not (r.friendly_name and "About" in r.friendly_name):
            continue
        for p in r.payloads:
            for d, _ in walk_with_parent(p):
                if F.ABOUT_FIELD in d:
                    title = None
                    for k in F.ABOUT_TITLE:
                        title = text_of(d.get(k))
                        if title:
                            break
                    if title and (d[F.ABOUT_FIELD], title) not in seen_about:
                        seen_about.add((d[F.ABOUT_FIELD], title))
                        about.append({"field_type": d[F.ABOUT_FIELD], "text": title})
    links = sorted({u for a in about for u in URL_RE.findall(a["text"])} | {a["text"] for a in about if a["field_type"] in ("website", "websites", "external_link") })

    # header intro items ("Digital creator", website, location ...), any tab's SSR
    intro: dict[str, str] = {}
    for r in records:
        if r.friendly_name != "SSR" and r.tab != "about":
            continue
        for p in r.payloads:
            for d, _ in walk_with_parent(p):
                ft = d.get(F.INTRO_FIELD)
                if isinstance(ft, str) and ft not in intro:
                    for k in F.INTRO_TITLE:
                        t = text_of(d.get(k))
                        if t:
                            intro[ft] = t
                            break
    if not bio:
        bio = next((a["text"] for a in about if a["field_type"] == "bio"), None) or intro.get("bio") or intro.get("intro_bio")
    if not category:
        category = intro.get("category")
        is_page = is_page or bool(category)

    def c(word):
        v = counts.get(word)
        return (v or {}).get("count"), (v or {}).get("text")

    followers, followers_t = c("followers")
    following, following_t = c("following")
    friends, friends_t = c("friends")
    likes, likes_t = c("likes")
    return {
        "id": g.id if g else profile_id,
        "username": uname,
        "name": name,
        "type": "page" if is_page else "profile",
        "bio": bio,
        "category": category,
        "verified": verified,
        "followers": followers, "followers_text": followers_t,
        "following": following, "following_text": following_t,
        "likes": likes, "likes_text": likes_t,
        "friends": None if is_page else friends, "friends_text": None if is_page else friends_t,
        "profile_photo": pic,
        "cover_photo": cover,
        "intro_items": intro or None,
        "about": about or None,
        "links": links or None,
    }


# --------------------------------------------------------------------------- #
# Whole-profile build
# --------------------------------------------------------------------------- #

def build(records: list[Record], profile_id: str | None, username: str | None) -> dict:
    vgroups = group_by_type(records, F.VIDEO_TYPES)
    videos = {vid: extract_video(g) for vid, g in vgroups.items()}

    sgroups = group_by_type(records, F.STORY_TYPES)
    posts = []
    for sid, g in sgroups.items():
        if "timeline" not in g.tabs:
            continue
        if g.parent_keys and g.parent_keys <= {F.ATTACHED_STORY}:
            continue  # only ever seen as the inner part of a share
        p = extract_story(g, videos, sgroups)
        if not (p["created_unix"] or p["text"] or p["photos"] or p["videos"]):
            continue  # a stub copy with no content (e.g. a tracking-only node)
        posts.append(p)
    posts.sort(key=lambda p: p["created_unix"] or 0, reverse=True)

    def owned(v: dict) -> bool:
        o = (v.get("owner") or {}).get("id")
        return o is None or profile_id is None or str(o) == str(profile_id)

    reels, vids = [], []
    for vid, v in videos.items():
        g = vgroups[vid]
        if not owned(v):
            continue
        if v["type"] == "reel":
            reels.append(v)
        if "videos" in g.tabs or (v["type"] != "reel" and "timeline" in g.tabs):
            vids.append(v)
    # A reel/video and the feed post wrapping it carry complementary fields
    # (post: caption + reactions/comments/shares; video: views, duration). Cross-fill.
    by_video = {}
    for p in posts:
        for pv in p["videos"]:
            by_video.setdefault(pv["id"], p)
    for v in reels + vids:
        p = by_video.get(v["id"])
        if not p:
            continue
        v["post_id"] = p["id"]
        if not v.get("caption") and p.get("text"):
            v["caption"] = p["text"]
            v["hashtags"] = p.get("hashtags")
        for k in ("reaction_count", "reaction_count_text", "reactions_breakdown", "comment_count",
                  "share_count", "share_count_text", "created_unix", "created_time"):
            if v.get(k) is None and p.get(k) is not None:
                v[k] = p[k]
        if p.get("view_count") is None and v.get("view_count") is not None:
            p["view_count"] = v["view_count"]
            p["view_count_text"] = v.get("view_count_text")
    reels.sort(key=lambda v: v["created_unix"] or 0, reverse=True)
    vids.sort(key=lambda v: v["created_unix"] or 0, reverse=True)
    # The Videos tab can list the same items as the Reels tab. Keep them in
    # videos.json (it reflects that tab) but mark them, so nobody double-counts.
    reel_ids = {r["id"] for r in reels}
    vids = [dict(v, duplicate_of_reel=v["id"] if v["id"] in reel_ids else None) for v in vids]

    return {
        "profile": extract_profile(records, profile_id, username),
        "posts": posts,
        "reels": reels,
        "videos": vids,
    }


def tab_item_ids(payloads: list, tab: str) -> set[str]:
    """Ids of the items a tab is made of, for live progress/stall counting."""
    types = F.STORY_TYPES if tab == "timeline" else F.VIDEO_TYPES
    out = set()
    for p in payloads:
        for d, pk in walk_with_parent(p):
            if typename(d) in types and d.get("id") and pk != F.ATTACHED_STORY:
                out.add(str(d["id"]))
    return out
