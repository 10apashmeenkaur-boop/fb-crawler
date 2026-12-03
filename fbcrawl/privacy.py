"""Keep only profile data on disk; never the crawling account's own data or tokens.

Three rules, applied before anything is written to raw/:
1. Allowlist: only GraphQL queries / embedded preloaded queries about the crawled
   profile (timeline, reels, videos, about, header, hovercard) are saved. The
   account's own traffic (Messenger, chat, backups, notifications, search
   history, settings, time limits, call settings) is dropped unseen.
2. Raw HTML is never saved. From each page load we keep only the allowlisted
   embedded results, as JSON.
3. Scrub: token-like keys are removed, `viewer_*` objects are blanked, and the
   logged-in account's id and name are replaced everywhere.
"""

from __future__ import annotations

import re
from typing import Any, Iterator

REDACTED = "REDACTED_VIEWER"

_ALLOW = re.compile(r"Profile|Timeline|Reel|Video|About|Hovercard|ChannelTab|AppSection|Tiles", re.I)
_DENY = re.compile(
    r"MW|MAW|Messenger|Mailbox|Chat|Backup|RTWeb|Ohai|FBYRP|Search|PseudoBlocked|Notification|Badge|"
    r"Settings|Logout|Lightspeed|LSPlatform|QuickPromotion|ActorGateway|Navigation|Presence|Inbox|"
    r"Typeahead|Bootstrap|Call|ScreenTime|TimeLimit|Encrypted|Mercury|Contact",
    re.I,
)

SECRET_KEYS = {
    "token", "fb_dtsg", "dtsg", "lsd", "jazoest", "async_get_token", "__user", "av",
    "__spin_r", "__spin_b", "__spin_t", "__hsi", "__hs", "__rev", "__csr", "__dyn", "__s",
    "client_mutation_id", "encrypted_tracking", "tracking", "logging_token",
}
BLANK_KEYS = {"actor_provider", "current_actor", "default_actor"}

VIEWER_RE = re.compile(r'"CurrentUserInitialData",\[\],\{"ACCOUNT_ID":"(\d+)","USER_ID":"(\d+)","NAME":"([^"]*)"(?:,"SHORT_NAME":"([^"]*)")?')


def is_profile_query(name: str | None) -> bool:
    return bool(name) and bool(_ALLOW.search(name)) and not _DENY.search(name)


def viewer_from_html(html: str) -> dict | None:
    m = VIEWER_RE.search(html or "")
    if not m:
        return None
    names = [n for n in (m.group(3), m.group(4)) if n and len(n) >= 3]
    return {"id": m.group(2), "account_id": m.group(1), "names": names}


class Scrubber:
    def __init__(self, viewer_id: str | None = None, names: list[str] | None = None):
        self.ids: set[str] = set()
        self.names: list[str] = []
        self.update(viewer_id, names)

    def update(self, viewer_id: str | None = None, names: list[str] | None = None) -> None:
        if viewer_id:
            self.ids.add(str(viewer_id))
        for n in names or []:
            if n and len(n) >= 3 and n not in self.names:
                self.names.append(n)
        self._id_re = re.compile(r"(?<!\d)(" + "|".join(map(re.escape, self.ids)) + r")(?!\d)") if self.ids else None
        self.names.sort(key=len, reverse=True)

    def text(self, s: str) -> str:
        if self._id_re:
            s = self._id_re.sub(REDACTED, s)
        for n in self.names:
            if n in s:
                s = s.replace(n, REDACTED)
        return s

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            if self.ids and str(obj.get("id")) in self.ids:
                return {"id": REDACTED, "__typename": obj.get("__typename")}
            out = {}
            for k, v in obj.items():
                if k in SECRET_KEYS:
                    continue
                if (k.startswith("viewer") and "image" not in k) or k in BLANK_KEYS:
                    out[k] = None
                    continue
                out[k] = self(v)
            return out
        if isinstance(obj, list):
            return [self(v) for v in obj]
        if isinstance(obj, str):
            return self.text(obj)
        return obj


def iter_named_bbox(obj: Any) -> Iterator[tuple[str | None, Any]]:
    """Yield (preloader_name, result) for every embedded __bbox.result.

    Preloaded queries appear as [..., "adp_<QueryName>RelayPreloader_<hash>", {"__bbox": {...}}].
    """
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, list):
            for i, x in enumerate(cur):
                if isinstance(x, dict) and isinstance(x.get("__bbox"), dict) and "result" in x["__bbox"]:
                    prev = cur[i - 1] if i > 0 and isinstance(cur[i - 1], str) else None
                    yield _preloader_name(prev), x["__bbox"]["result"]
                elif isinstance(x, (list, dict)):
                    stack.append(x)
        elif isinstance(cur, dict):
            stack.extend(v for v in cur.values() if isinstance(v, (list, dict)))


def _preloader_name(s: str | None) -> str | None:
    if not s:
        return None
    s = s[4:] if s.startswith("adp_") else s
    return s.split("_")[0]


def profile_ssr_results(script_blocks: list) -> list[dict]:
    """Allowlisted embedded results as [{"query": name, "result": ...}]."""
    out = []
    for b in script_blocks:
        for name, res in iter_named_bbox(b):
            if is_profile_query(name):
                out.append({"query": name, "result": res})
    return out
