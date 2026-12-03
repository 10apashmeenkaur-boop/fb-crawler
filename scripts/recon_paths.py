"""Recon helper: for each GraphQL query (and the embedded SSR results), list the
JSON paths where interesting keys appear. Paths collapse list indices to [].

    python scripts/recon_paths.py [recon_dir]

Writes recon/paths.json. Only used to discover field names for extract/fields.py.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

KEYS = {
    "creation_time", "publish_time", "created_time",
    "message", "text", "story_text", "comet_sections",
    "playable_url", "playable_url_quality_hd", "browser_native_hd_url", "browser_native_sd_url",
    "progressive_url", "playback_video", "videoDeliveryLegacyFields", "dash_manifest",
    "length_in_second", "playable_duration_in_ms",
    "reaction_count", "i18n_reaction_count", "top_reactions", "reactors",
    "comment_count", "total_comment_count", "comments_count_summary_renderer",
    "share_count", "i18n_share_count", "play_count", "video_view_count", "post_view_count",
    "page_info", "end_cursor", "has_next_page",
    "profilePicLarge", "profilePic160", "profilePicture", "profile_picture", "cover_photo", "coverPhoto",
    "profile_social_context", "profile_header_renderer", "profile_intro_card",
    "is_verified", "is_verified_page", "category_name", "about_app_sections",
    "url", "permalink_url", "wwwURL", "shareable_url",
    "image", "photo_image", "viewer_image", "accessibility_caption",
    "owner", "video_owner", "actors", "hashtags", "music_attribution",
}
MAX_PATHS_PER_KEY = 6


def collect(obj, path, out):
    stack = [(obj, path)]
    while stack:
        cur, p = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                np = f"{p}.{k}"
                if k in KEYS:
                    out[k].add(np)
                stack.append((v, np))
        elif isinstance(cur, list):
            for v in cur:
                stack.append((v, p + "[]"))


def main(recon_dir: Path) -> None:
    per_query: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for f in sorted(recon_dir.glob("*/*.json")):
        if f.name == "embedded_results.json":
            data = json.loads(f.read_text(encoding="utf-8"))
            name = f"EMBEDDED:{f.parent.name}"
            collect(data, "$", per_query[name])
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        name = d.get("friendly_name") or "?"
        collect(d.get("payloads"), "$", per_query[name])
    result = {
        q: {k: sorted(v, key=len)[:MAX_PATHS_PER_KEY] for k, v in sorted(keys.items())}
        for q, keys in per_query.items()
    }
    (recon_dir / "paths.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    for q, keys in result.items():
        print(f"\n== {q}: {', '.join(keys)}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "recon"))
