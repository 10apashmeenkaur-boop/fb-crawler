"""Phase 0 recon: map Facebook's GraphQL queries for one profile.

Uses the logged-in persistent profile, visits Timeline / About / Reels / Videos /
Photos, scrolls a little on each, and logs every GraphQL request:
friendly_name, doc_id, top-level variable keys, response size, and whether the
response carries page_info / end_cursor. Raw responses and the first HTML load
of each tab go to recon/<tab>/. A machine-readable index goes to
recon/index.json and a per-query signal report to recon/signals.json.

    python scripts/recon.py https://www.facebook.com/TinyTrouble3
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from fbcrawl.browser import open_context, wait_for_login  # noqa: E402
from fbcrawl.capture import (  # noqa: E402
    GraphQLCapture,
    extract_script_json,
    find_page_infos,
    iter_bbox_results,
    walk,
)
from fbcrawl.config import load_config, resolve_path  # noqa: E402
from fbcrawl.danger import check_page  # noqa: E402

console = Console()

# Keys whose presence tells us what a payload carries. Used only for this report.
SIGNAL_KEYS = [
    "profile_header_renderer", "profilePhoto", "cover_photo", "profile_social_context",
    "about_app_sections", "profile_field_sections", "field_section_type",
    "timeline_list_feed_units", "comet_sections", "creation_time", "message",
    "attachments", "playable_url", "browser_native_hd_url", "browser_native_sd_url",
    "playable_url_quality_hd", "videoDeliveryLegacyFields", "reaction_count",
    "i18n_reaction_count", "top_reactions", "comment_count", "total_comment_count",
    "share_count", "i18n_share_count", "play_count", "video_view_count",
    "unified_reels", "reels_tab", "aggregated_fb_shorts", "page_info", "end_cursor",
]


def tab_urls(profile_url: str) -> dict[str, str]:
    u = urlparse(profile_url)
    if u.path.rstrip("/") == "/profile.php":
        pid = parse_qs(u.query)["id"][0]
        base = f"https://www.facebook.com/profile.php?id={pid}"
        return {
            "timeline": base,
            "about": base + "&sk=about",
            "reels": base + "&sk=reels_tab",
            "videos": base + "&sk=videos",
        }
    user = u.path.strip("/").split("/")[0]
    base = f"https://www.facebook.com/{user}"
    return {
        "timeline": base,
        "about": base + "/about",
        "reels": base + "/reels/",
        "videos": base + "/videos",
    }


def summarize_payloads(payloads: list) -> dict:
    typenames: Counter = Counter()
    keys_present: set[str] = set()
    for p in payloads:
        for d in walk(p):
            tn = d.get("__typename")
            if isinstance(tn, str):
                typenames[tn] += 1
            for k in SIGNAL_KEYS:
                if k in d:
                    keys_present.add(k)
    pis = []
    for p in payloads:
        pis.extend(find_page_infos(p))
    return {
        "typenames": dict(typenames.most_common(15)),
        "signals": sorted(keys_present),
        "page_infos": [
            {"has_next_page": pi.get("has_next_page"), "end_cursor": (pi.get("end_cursor") or "")[:40]}
            for pi in pis[:3]
        ],
    }


async def human_scroll(page, steps: int) -> None:
    await page.mouse.move(random.randint(300, 900), random.randint(200, 600))
    for _ in range(steps):
        for _ in range(random.randint(3, 6)):
            await page.mouse.wheel(0, random.randint(180, 420))
            await asyncio.sleep(random.uniform(0.15, 0.45))
        if random.random() < 0.2:
            await page.mouse.wheel(0, -random.randint(100, 250))
        await asyncio.sleep(random.uniform(2.0, 5.0))


async def main(profile_url: str, scrolls: int = 6) -> int:
    cfg = load_config()
    recon_dir = resolve_path(cfg["paths"].get("recon_dir", "recon"))
    recon_dir.mkdir(parents=True, exist_ok=True)

    index: list[dict] = []
    embedded: dict[str, dict] = {}

    async with open_context(cfg) as ctx:
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        if not await wait_for_login(ctx, page, log=console.print):
            console.print("[red]Timed out waiting for login.[/]")
            return 2

        cap = GraphQLCapture(raw_dir=recon_dir)
        cap.attach(page)

        for tab, url in tab_urls(profile_url).items():
            cap.tag = tab
            console.rule(f"[bold]{tab}[/] {url}")
            start = len(cap.items)
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(random.uniform(4, 7))
            reason = await check_page(page)
            if reason:
                console.print(f"[bold red]STOP: danger sign on {tab}: {reason}. Not continuing.[/]")
                await cap.drain()
                break
            await human_scroll(page, scrolls)
            await asyncio.sleep(3)
            await cap.drain()
            reason = await check_page(page)
            if reason:
                console.print(f"[bold red]STOP: danger sign on {tab}: {reason}.[/]")
                break

            # Embedded JSON from the first HTML load of this tab
            docs = [h for (u, h) in cap.documents]
            if docs:
                html = docs[-1]
                blocks = extract_script_json(html)
                results = [r for b in blocks for r in iter_bbox_results(b)]
                (recon_dir / tab / "embedded_results.json").write_text(
                    json.dumps(results, ensure_ascii=False), encoding="utf-8"
                )
                embedded[tab] = {
                    "script_json_blocks": len(blocks),
                    "bbox_results": len(results),
                    **summarize_payloads(results),
                }

            t = Table(title=f"GraphQL on {tab}", show_lines=False)
            for col in ("seq", "friendly_name", "doc_id", "var keys", "size", "page_info/cursor"):
                t.add_column(col, overflow="fold")
            for c in cap.items[start:]:
                pis = [pi for p in c.payloads for pi in find_page_infos(p)]
                var_keys = sorted(c.variables.keys()) if isinstance(c.variables, dict) else []
                summ = summarize_payloads(c.payloads)
                row = {
                    "tab": tab,
                    "seq": c.seq,
                    "friendly_name": c.friendly_name,
                    "doc_id": c.doc_id,
                    "variable_keys": var_keys,
                    "size": c.size,
                    "n_payloads": len(c.payloads),
                    "has_page_info": bool(pis),
                    "has_end_cursor": any(pi.get("end_cursor") for pi in pis),
                    "raw": str(c.raw_path.relative_to(recon_dir)) if c.raw_path else None,
                    **summ,
                }
                index.append(row)
                t.add_row(
                    str(c.seq), c.friendly_name or "?", c.doc_id or "?",
                    ",".join(var_keys)[:70], f"{c.size:,}",
                    ("yes" if row["has_page_info"] else "-") + ("/cursor" if row["has_end_cursor"] else ""),
                )
            console.print(t)
            if tab in embedded:
                e = embedded[tab]
                console.print(
                    f"embedded: {e['script_json_blocks']} script-json blocks, "
                    f"{e['bbox_results']} __bbox.result payloads; typenames {list(e['typenames'])[:8]}"
                )
            await asyncio.sleep(random.uniform(3, 6))

    (recon_dir / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    (recon_dir / "embedded.json").write_text(json.dumps(embedded, indent=2, ensure_ascii=False), encoding="utf-8")

    # Per-query rollup: which friendly_names carry which signals
    roll: dict[str, dict] = defaultdict(lambda: {"tabs": set(), "doc_ids": set(), "signals": set(), "typenames": Counter(), "count": 0, "paginates": False})
    for r in index:
        k = r["friendly_name"] or "?"
        roll[k]["tabs"].add(r["tab"])
        roll[k]["doc_ids"].add(r["doc_id"])
        roll[k]["signals"].update(r["signals"])
        roll[k]["typenames"].update(r["typenames"])
        roll[k]["count"] += 1
        roll[k]["paginates"] |= r["has_end_cursor"]
    signals = {
        k: {
            "count": v["count"],
            "tabs": sorted(v["tabs"]),
            "doc_ids": sorted(x for x in v["doc_ids"] if x),
            "paginates": v["paginates"],
            "signals": sorted(v["signals"]),
            "typenames": dict(v["typenames"].most_common(12)),
        }
        for k, v in roll.items()
    }
    (recon_dir / "signals.json").write_text(json.dumps(signals, indent=2, ensure_ascii=False), encoding="utf-8")
    console.print(f"[green]Saved {len(index)} GraphQL responses to {recon_dir}[/]")
    return 0


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.facebook.com/TinyTrouble3"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    raise SystemExit(asyncio.run(main(url, n)))
