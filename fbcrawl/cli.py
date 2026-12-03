"""fbcrawl command line."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .browser import open_context, wait_for_login
from .config import load_config, resolve_path
from .store import Store

app = typer.Typer(add_completion=False, help="Facebook public-profile crawler")
console = Console()
ALL_TABS = ["timeline", "reels", "videos"]


@app.callback()
def main() -> None:
    """Facebook public-profile crawler."""


def _store(cfg) -> Store:
    return Store(resolve_path(cfg["paths"]["db"]))


def _tabs(tabs: str, cfg) -> list[str]:
    if tabs == "all":
        return list(cfg.get("crawl", {}).get("tabs") or ALL_TABS)
    return [t.strip() for t in tabs.split(",") if t.strip()]


def _run_crawl(urls: list[str], tabs: list[str], max_posts: int | None, download: bool) -> None:
    from .crawler import Crawler, DailyCapReached, NotLoggedIn
    from .danger import DangerError

    cfg = load_config()
    store = _store(cfg)
    crawler = Crawler(cfg, store, log=console.print)
    try:
        done = asyncio.run(crawler.run(urls, tabs, max_posts=max_posts, download=download))
        for key in done:
            rp = resolve_path(cfg["paths"]["data_dir"]) / key / "crawl_report.json"
            console.print_json(rp.read_text(encoding="utf-8"))
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted. Checkpoints are saved; run `fbcrawl resume <profile_key>` to continue.[/]")
        raise typer.Exit(130)
    except DangerError as e:
        console.print(f"[bold red]Stopped on a Facebook security wall: {e}[/]")
        raise typer.Exit(3)
    except (NotLoggedIn, DailyCapReached) as e:
        console.print(f"[red]{e}[/]")
        raise typer.Exit(2)
    finally:
        store.close()


@app.command()
def login(timeout: int = typer.Option(600, help="Seconds to wait for you to log in")) -> None:
    """Open the persistent browser profile and wait for YOU to log in. Never logs in automatically."""

    async def run() -> int:
        cfg = load_config()
        async with open_context(cfg) as ctx:  # exiting the block closes the browser cleanly
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            ok = await wait_for_login(ctx, page, log=console.print, poll_s=2.0, timeout_s=timeout)
            if ok:
                # give Chrome a moment to flush the cookie store to .browser-profile
                await asyncio.sleep(2)
        if ok:
            console.print("[green]Logged in, session saved[/]")
            return 0
        return 1

    raise typer.Exit(asyncio.run(run()))


@app.command()
def crawl(
    url: str,
    tabs: str = typer.Option("all", help="all, or comma list of timeline,reels,videos"),
    max_posts: int = typer.Option(None, help="Stop each tab after N items"),
    no_media: bool = typer.Option(False, "--no-media", help="Skip the media download step"),
) -> None:
    """Crawl the whole profile behind a profile or video/reel URL."""
    _run_crawl([url], _tabs(tabs, load_config()), max_posts, not no_media)


@app.command("crawl-file")
def crawl_file(
    path: Path,
    tabs: str = typer.Option("all"),
    max_posts: int = typer.Option(None),
    no_media: bool = typer.Option(False, "--no-media"),
) -> None:
    """Crawl every URL in a file (one per line), one at a time with a cool-down between."""
    urls = [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    _run_crawl(urls, _tabs(tabs, load_config()), max_posts, not no_media)


@app.command()
def resume(profile_key: str, no_media: bool = typer.Option(False, "--no-media")) -> None:
    """Continue a profile's unfinished tabs from their saved cursors."""
    cfg = load_config()
    store = _store(cfg)
    prof = store.get_profile(profile_key)
    if not prof:
        console.print(f"[red]unknown profile_key {profile_key}; see `fbcrawl status`[/]")
        raise typer.Exit(1)
    for cp in store.checkpoints(profile_key):
        if cp["status"] in ("stalled", "interrupted", "partial", "blocked", "running"):
            c = store.get_checkpoint(profile_key, cp["tab"])
            c.status = "pending"
            store.save_checkpoint(c)
    store.close()
    _run_crawl([prof["base_url"]], _tabs("all", cfg), None, not no_media)


@app.command("download-media")
def download_media(profile_key: str = typer.Argument(None)) -> None:
    """Download images (httpx) and videos (yt-dlp) for one or all crawled profiles."""
    from .media import download_profile_media

    cfg = load_config()
    store = _store(cfg)
    keys = [profile_key] if profile_key else [p["profile_key"] for p in store.profiles()]

    async def run():
        for k in keys:
            stats = await download_profile_media(cfg, store, k, log=console.print)
            console.print(f"{k}: {stats}")

    try:
        asyncio.run(run())
    finally:
        store.close()


@app.command()
def reparse(profile_key: str) -> None:
    """Rebuild all output JSON from the raw dumps, without crawling."""
    from .output import write_outputs

    cfg = load_config()
    store = _store(cfg)
    prof = store.get_profile(profile_key) or {}
    pdir = resolve_path(cfg["paths"]["data_dir"]) / profile_key
    if not (pdir / "raw").exists():
        console.print(f"[red]no raw dumps in {pdir}[/]")
        raise typer.Exit(1)
    data = write_outputs(pdir, store, profile_key, prof.get("numeric_id") or (profile_key if profile_key.isdigit() else None), prof.get("username"))
    store.close()
    console.print(f"[green]{profile_key}: {len(data['posts'])} posts, {len(data['reels'])} reels, {len(data['videos'])} videos; profile name={data['profile'].get('name')!r}[/]")


@app.command()
def status() -> None:
    """Checkpoint state per profile and per tab."""
    cfg = load_config()
    store = _store(cfg)
    t = Table(title="crawl status")
    for col in ("profile", "status", "tab", "tab status", "items", "stalls", "reloads", "cursor", "reason"):
        t.add_column(col, overflow="fold")
    for p in store.profiles():
        cps = store.checkpoints(p["profile_key"]) or [{}]
        for i, c in enumerate(cps):
            t.add_row(
                p["profile_key"] if i == 0 else "", (p["status"] or "") if i == 0 else "",
                c.get("tab", ""), c.get("status", ""), str(c.get("items_seen", "")), str(c.get("stalls", "")),
                str(c.get("reloads", "")), ((c.get("end_cursor") or "")[:14] + "...") if c.get("end_cursor") else "",
                c.get("reason") or "",
            )
    console.print(t)
    store.close()


if __name__ == "__main__":
    app()
