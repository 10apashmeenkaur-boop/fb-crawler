"""Feed crawl engine: human-paced scrolling, network capture, checkpoints, stall recovery, resume."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.console import Console

from .browser import is_logged_in, open_context
from .capture import (
    Captured,
    GraphQLCapture,
    extract_script_json,
    iter_bbox_results,
    parse_form,
    rewrite_cursor,
    shallowest_page_info,
)
from .config import resolve_path
from .danger import DangerError, assert_safe, check_page
from .extract.parse import tab_item_ids
from .output import max_seq, write_outputs, write_report
from .resolver import (
    base_url,
    owner_from_meta,
    parse_url,
    profile_id_from_html,
    tab_url,
    video_owner_from_payloads,
)
from .store import Checkpoint, Store

console = Console()

ABOUT_SECTIONS = ["about", "about_contact_and_basic_info", "about_details",
                  "about_work_and_education", "about_places", "about_profile_transparency"]
ERROR_BANNERS = ("something went wrong", "this content isn't available right now", "try again later")


class NotLoggedIn(RuntimeError):
    pass


class DailyCapReached(RuntimeError):
    pass


class ProfileCapped(RuntimeError):
    """The per-profile time budget of a breadth-first pass ran out; checkpoint saved, move on."""


class HardStop(RuntimeError):
    """The batch's --stop-at time was reached; checkpoint saved, stop crawling."""


class NetworkGiveUp(RuntimeError):
    """Network errors persisted through every backoff."""


NET_ERROR_MARKERS = ("net::err_", "timeout", "timed out", "connection reset", "connection closed",
                     "connection refused", "forcibly closed", "econnreset", "socket hang up")


def is_network_error(e: BaseException) -> bool:
    """Connection resets/closures and navigation timeouts: transient, treat like a stall."""
    if isinstance(e, (DangerError, ProfileCapped, HardStop)):
        return False
    msg = f"{type(e).__name__}: {e}".lower()
    return any(m in msg for m in NET_ERROR_MARKERS)


@dataclass
class TabRun:
    """Mutable per-tab loop state (not persisted; the Checkpoint is)."""
    idx: int = 0                      # next unprocessed item in capture.items
    cycles: int = 0
    idle_cycles: int = 0              # cycles without new items
    attempts: int = 0                 # recovery attempts since last progress
    since_reload: int = 0
    ssr_end: bool = False             # SSR first page already said has_next_page=false
    ended: bool = False
    route: Any = None
    route_state: dict = field(default_factory=dict)


def _rand(r: list | tuple, integer: bool = False):
    lo, hi = r
    return random.randint(int(lo), int(hi)) if integer else random.uniform(lo, hi)


class Crawler:
    def __init__(self, cfg: dict, store: Store, log=console.print):
        self.cfg = cfg
        self.p = cfg.get("pacing", {})
        self.store = store
        self.log = log
        self.data_dir = resolve_path(cfg["paths"]["data_dir"])
        self.session_start = time.time()
        self.viewer_id: str | None = store.get_secret("viewer_id")
        self.scrolls_until_pause = _rand(self.p.get("long_pause_every", [15, 30]), integer=True)
        # breadth-first pass / hard stop / network backoff state
        self.profile_cap_s: float | None = None   # time budget per profile on the first pass
        self.stop_at: float | None = None         # epoch seconds; stop everything after this
        self.profile_deadline: float | None = None
        self.net_errors = 0
        self.cooldown_mult = 1.0

    def check_time(self) -> None:
        now = time.time()
        if self.stop_at and now >= self.stop_at:
            raise HardStop(f"hard stop at {time.strftime('%H:%M', time.localtime(self.stop_at))}")
        if self.profile_deadline and now >= self.profile_deadline:
            raise ProfileCapped(f"{(self.profile_cap_s or 0) / 60:.0f}-min per-profile cap (breadth-first pass)")

    async def sleep(self, seconds: float) -> None:
        """asyncio.sleep that never runs past the hard stop."""
        if self.stop_at:
            seconds = min(seconds, max(0.0, self.stop_at - time.time()))
        await asyncio.sleep(seconds)
        if self.stop_at and time.time() >= self.stop_at:
            raise HardStop(f"hard stop at {time.strftime('%H:%M', time.localtime(self.stop_at))}")

    async def with_net_retry(self, what: str, fn):
        """Run fn(); on a network error (reset/closed/goto timeout) back off 2-5 min and retry.
        Retries resume from the saved cursor because every tab checkpoints after each batch.
        Gives up (NetworkGiveUp) only after 3 failed backoffs."""
        backoffs = self.p.get("net_backoff_s", [120, 300])
        max_backoffs = self.p.get("net_max_backoffs", 3)
        for attempt in range(max_backoffs + 1):
            try:
                return await fn()
            except Exception as e:
                if not is_network_error(e):
                    raise
                self.net_errors += 1
                short = str(e).splitlines()[0][:140]
                if attempt >= max_backoffs:
                    raise NetworkGiveUp(f"{what}: network errors after {max_backoffs} backoffs ({short})") from e
                if self.net_errors >= 2 and self.cooldown_mult < 2:
                    self.cooldown_mult = 2.0
                    self.log("[yellow]repeated network drops: Facebook may be rate-limiting this IP; doubling cool-downs[/]")
                wait = _rand(backoffs)
                self.log(f"[yellow]{what}: network error, treated as a stall ({short}); "
                         f"backoff {attempt + 1}/{max_backoffs}: {wait / 60:.1f} min, then resume from the saved cursor[/]")
                await self.sleep(wait)

    # ------------------------------------------------------------------ #
    # Top level
    # ------------------------------------------------------------------ #
    async def run(self, urls: list[str], tabs: list[str], max_posts: int | None = None,
                  download: bool = True, resume_keys: set[str] | None = None) -> list[str]:
        from .media import download_profile_media

        done: list[str] = []
        media_tasks: list[asyncio.Task] = []
        try:
            async with open_context(self.cfg) as ctx:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                if not await is_logged_in(ctx):
                    raise NotLoggedIn("No Facebook session in the browser profile. Run `fbcrawl login` first.")
                cookies = await ctx.cookies("https://www.facebook.com")
                self.viewer_id = next((c["value"] for c in cookies if c["name"] == "c_user"), None)
                if self.viewer_id:
                    self.store.set_secret("viewer_id", self.viewer_id)  # local DB only; used to verify scrubbing
                capped: list[str] = []      # urls to revisit on the second pass
                try:
                    if self.profile_cap_s:
                        self.log(f"[bold]pass 1 (breadth-first): at most {self.profile_cap_s / 60:.0f} min per profile[/]")
                    for i, url in enumerate(urls):
                        key = await self._one_profile(page, url, tabs, max_posts, download, media_tasks,
                                                      done, last=i == len(urls) - 1, count_daily=True)
                        if key and (self.store.get_profile(key) or {}).get("status") == "capped":
                            capped.append(self.store.get_profile(key)["base_url"])
                    if capped:
                        self.profile_cap_s = None
                        self.log(f"[bold]pass 2: resuming {len(capped)} capped profile(s) from their saved cursors[/]")
                        await self.sleep(_rand(self.p.get("between_profiles_s", [120, 240])) * self.cooldown_mult)
                        for i, url in enumerate(capped):
                            await self._one_profile(page, url, tabs, max_posts, download, media_tasks,
                                                    done, last=i == len(capped) - 1, count_daily=False)
                except HardStop as e:
                    self.log(f"[bold cyan]{e}: stopping the batch; checkpoints are saved, "
                             "`fbcrawl resume <key>` continues any unfinished tab[/]")
        finally:
            if media_tasks:
                self.log("waiting for media downloads to finish...")
                await asyncio.gather(*media_tasks, return_exceptions=True)
        return done

    async def _one_profile(self, page, url, tabs, max_posts, download, media_tasks, done,
                           last: bool, count_daily: bool) -> str | None:
        from .media import download_profile_media

        self.check_time()
        cap_day = self.p.get("max_profiles_per_day", 10)
        if count_daily and self.store.daily_count() >= cap_day:
            raise DailyCapReached(f"daily cap of {cap_day} profiles reached; continue tomorrow")
        between = self.p.get("between_profiles_s", [120, 240])
        try:
            key = await self.crawl_profile(page, url, tabs, max_posts)
        except (DangerError, NotLoggedIn, HardStop, asyncio.CancelledError, KeyboardInterrupt):
            raise  # security wall / Ctrl+C / hard stop: stop everything
        except Exception as e:  # one bad profile must not sink the batch
            self.log(f"[red]{url}: failed ({type(e).__name__}: {e}); continuing with the next profile[/]")
            if not last:
                await self.sleep(_rand(between) * self.cooldown_mult)
            return None
        if key not in done:
            done.append(key)
        if count_daily:
            self.store.bump_daily()
        capped = (self.store.get_profile(key) or {}).get("status") == "capped"
        if download and not capped:  # capped profiles download after their second pass
            # Media comes from Facebook's file servers over plain HTTP, outside the
            # browser, right after capture (signed URLs expire). It runs alongside
            # the cool-down / next profile.
            media_tasks.append(asyncio.create_task(
                download_profile_media(self.cfg, self.store, key, log=self.log)))
        if not last:
            gap = _rand(between) * self.cooldown_mult
            self.log(f"[cyan]cool-down {gap / 60:.1f} min before next profile"
                     + (" (doubled after network drops)" if self.cooldown_mult > 1 else "") + "[/]")
            await self.sleep(gap)
        return key

    # ------------------------------------------------------------------ #
    # Profile
    # ------------------------------------------------------------------ #
    async def resolve(self, page, url: str) -> tuple[str | None, str | None]:
        """Return (numeric_id, username) of the profile behind url."""
        parsed = parse_url(url)
        if parsed.kind == "profile":
            pid, uname = parsed.profile_id, parsed.username
            if pid:
                return pid, uname
            known = self.store.find_profile_by_username(uname)
            if known and known.get("numeric_id"):
                return known["numeric_id"], uname
            html = await self._goto_capture_html(page, base_url(None, uname))
            return profile_id_from_html(html or ""), uname

        # video / share / short link: open it and read the Video's owner from the JSON
        self.log(f"resolving owner of video link {url}")
        payloads: list = []

        def grab(resp):
            async def h():
                try:
                    if resp.request.method == "POST" and "/api/graphql/" in resp.url:
                        from .capture import split_json_stream
                        payloads.extend(split_json_stream(await resp.text()))
                except Exception:
                    pass
            asyncio.ensure_future(h())

        page.on("response", grab)
        try:
            html = await self._goto_capture_html(page, parsed.url)
            await asyncio.sleep(_rand([3, 5]))
        finally:
            page.remove_listener("response", grab)
        vid = parsed.video_id
        if not vid:
            try:
                vid = parse_url(page.url).video_id
            except ValueError:
                vid = None
        ssr = [r for b in extract_script_json(html or "") for r in iter_bbox_results(b)]
        owner = video_owner_from_payloads(ssr + payloads, vid) or owner_from_meta(html or "")
        if not owner:
            raise RuntimeError(f"could not find the owner of {url}")
        self.log(f"video owner: {owner}")
        uname = owner.get("username")
        if not uname and owner.get("url"):
            try:
                op = parse_url(owner["url"])
                uname = op.username
            except ValueError:
                pass
        return owner.get("id"), uname

    async def _goto_capture_html(self, page, url: str) -> str | None:
        html_box: dict = {}

        async def on_resp(resp):
            if resp.request.resource_type == "document" and "html" not in html_box:
                try:
                    html_box["html"] = await resp.text()
                except Exception:
                    pass

        handler = lambda r: asyncio.ensure_future(on_resp(r))  # noqa: E731
        page.on("response", handler)
        try:
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(_rand([2.5, 4.5]))
            await assert_safe(page)
        finally:
            page.remove_listener("response", handler)
        return html_box.get("html") or await page.content()

    async def crawl_profile(self, page, url: str, tabs: list[str], max_posts: int | None) -> str:
        self.profile_deadline = time.time() + self.profile_cap_s if self.profile_cap_s else None
        try:
            return await self._crawl_profile(page, url, tabs, max_posts)
        finally:
            self.profile_deadline = None

    async def _crawl_profile(self, page, url: str, tabs: list[str], max_posts: int | None) -> str:
        pid, uname = await self.with_net_retry(f"resolve {url}", lambda: self.resolve(page, url))
        key = pid or (uname or "").lower()
        if not key:
            raise RuntimeError(f"could not resolve a profile from {url}")
        base = base_url(pid, uname)
        self.store.upsert_profile(key, input_url=url, base_url=base, username=uname, numeric_id=pid, status="running")
        self.log(f"[bold]profile {key}[/] ({uname or ''}) base={base}")

        pdir = self.data_dir / key
        raw = pdir / "raw"
        cap = GraphQLCapture(raw_dir=raw)
        cap.seq = max_seq(raw)
        # the logged-in account is scrubbed from everything written to raw/
        cap.scrub.update(self.viewer_id, self.store.get_secret("viewer_names") or [])
        cap.on_viewer = lambda v: self.store.set_secret("viewer_names", sorted(set(v["names"]) | set(self.store.get_secret("viewer_names") or [])))
        cap.attach(page)
        try:
            await self.with_net_retry("about", lambda: self.crawl_about(page, cap, key, base))
            for tab in tabs:
                await self.with_net_retry(tab, lambda tab=tab: self.crawl_tab(page, cap, key, base, tab, max_posts))
                await self.maybe_session_cooldown()
            await cap.drain()
            statuses = {c["tab"]: c["status"] for c in self.store.checkpoints(key)}
            overall = "complete" if all(s == "complete" for t, s in statuses.items()) else "incomplete"
            self.store.upsert_profile(key, status=overall, finished_at=time.time())
        except ProfileCapped:
            # breadth-first: keep what we have, come back on the second pass
            await cap.drain()
            self.store.upsert_profile(key, status="capped")
        except HardStop:
            await cap.drain()
            self.store.upsert_profile(key, status="interrupted")
            self._safe_outputs(pdir, key, pid, uname)
            raise
        except NetworkGiveUp:
            await cap.drain()
            self.store.upsert_profile(key, status="failed")
            self._safe_outputs(pdir, key, pid, uname)
            raise
        except (asyncio.CancelledError, KeyboardInterrupt):
            await cap.drain()
            self.store.upsert_profile(key, status="interrupted")
            write_report(pdir, self.store, key)
            raise
        except DangerError:
            await cap.drain()
            self.store.upsert_profile(key, status="blocked")
            write_report(pdir, self.store, key)
            raise
        finally:
            page.remove_listener("response", cap._on_response)
        data = write_outputs(pdir, self.store, key, pid, uname)
        self.log(f"[green]{key}: {len(data['posts'])} posts, {len(data['reels'])} reels, {len(data['videos'])} videos[/]")
        return key

    def _safe_outputs(self, pdir: Path, key: str, pid, uname) -> None:
        """Write whatever was captured so far; never let this mask the original error."""
        try:
            write_outputs(pdir, self.store, key, pid, uname)
        except Exception as e:  # e.g. nothing captured yet
            self.log(f"[dim]{key}: outputs not written ({type(e).__name__}: {e})[/]")
            try:
                write_report(pdir, self.store, key)
            except Exception:
                pass

    async def crawl_about(self, page, cap: GraphQLCapture, key: str, base: str) -> None:
        cp = self.store.get_checkpoint(key, "about")
        if cp.status == "complete":
            return
        cap.tag = "about"

        # About pages also mount a reels "app section" (ProfileCometAppSectionFeed*),
        # ~8.5 MB per page that duplicates the Reels tab. Don't let it be requested.
        blocked = {"n": 0}

        async def block_sections(route, request):
            try:
                name = parse_form(request.post_data).get("friendly_name") or ""
                if "AppSectionFeed" in name:
                    blocked["n"] += 1
                    await route.abort()
                    return
                await route.continue_()
            except Exception:
                try:
                    await route.continue_()
                except Exception:
                    pass

        await page.route("**/api/graphql/**", block_sections)
        try:
            await self._about_pages(page, base)
        finally:
            await page.unroute("**/api/graphql/**", block_sections)
        await cap.drain()
        self.log(f"about: done ({blocked['n']} duplicate reels-section requests not sent)")
        cp.status, cp.items_seen = "complete", 1
        self.store.save_checkpoint(cp)

    async def _about_pages(self, page, base: str) -> None:
        for sec in ABOUT_SECTIONS:
            # About data is all embedded in the page HTML. No scrolling: scrolling
            # only triggers extra app-section feeds (e.g. a reels shelf) we get
            # from the Reels tab anyway, so it would just add requests.
            url = tab_url(base, sec)
            self.log(f"about: {sec} (embedded data only)")
            await page.goto(url, wait_until="domcontentloaded")
            await asyncio.sleep(_rand([3, 6]))  # still dwell like a reader
            await assert_safe(page)

    # ------------------------------------------------------------------ #
    # Tab loop
    # ------------------------------------------------------------------ #
    async def crawl_tab(self, page, cap: GraphQLCapture, key: str, base: str, tab: str, max_posts: int | None) -> None:
        cp = self.store.get_checkpoint(key, tab)
        if cp.status == "complete":
            self.log(f"[dim]{tab}: already complete ({cp.items_seen} items), skipping[/]")
            return
        if cp.end_cursor and "REDACTED_VIEWER" in cp.end_cursor:
            # saved by an older build that scrubbed cursors; Facebook can't page from it.
            # Start the tab from the top; seen ids keep the count and output de-duplicated.
            self.log(f"[yellow]{tab}: saved cursor was damaged by scrubbing; restarting this tab from the top "
                     f"({cp.items_seen} items already seen are skipped)[/]")
            cp.end_cursor, cp.has_next = None, None
        resuming = bool(cp.end_cursor)
        cp.status, cp.reason = "running", None
        self.store.save_checkpoint(cp)
        cap.tag = tab
        run = TabRun(idx=len(cap.items))

        def on_doc(url: str, results: list) -> None:
            ids = tab_item_ids(results, tab)
            new = self.store.add_seen(key, tab, ids)
            for r in results:
                if tab_item_ids([r], tab):
                    pi = shallowest_page_info([r])
                    if pi:
                        run.ssr_end = pi.get("has_next_page") is False
                        if not cp.end_cursor and pi.get("end_cursor"):
                            cp.end_cursor = pi["end_cursor"]
            if new:
                self.log(f"{tab}: +{new} from first HTML load")

        cap.on_document = on_doc
        url = tab_url(base, tab)
        self.log(f"[bold]{tab}[/] {url}" + (f"  [yellow]resume from cursor {cp.end_cursor[:20]}...[/]" if resuming else ""))
        try:
            await self.load(page, url, cp, run)
            await self.loop(page, cap, cp, run, key, tab, max_posts)
        except (asyncio.CancelledError, KeyboardInterrupt):
            await cap.drain()
            self.process(cap, cp, run, key, tab)
            cp.status, cp.reason = "interrupted", "Ctrl+C"
            self.store.save_checkpoint(cp)
            self.log(f"[yellow]{tab}: interrupted; checkpoint saved at cursor {(cp.end_cursor or '')[:20]}...[/]")
            raise
        except (ProfileCapped, HardStop) as e:
            await cap.drain()
            self.process(cap, cp, run, key, tab)
            cp.status = "capped" if isinstance(e, ProfileCapped) else "interrupted"
            cp.reason = str(e)
            self.store.save_checkpoint(cp)
            self.log(f"[cyan]{tab}: {e}; checkpoint saved at {cp.items_seen} items, cursor {(cp.end_cursor or '-')[:20]}...[/]")
            raise
        except DangerError as e:
            cp.status, cp.reason = "blocked", str(e)
            self.store.save_checkpoint(cp)
            self.log(f"[bold red]STOPPED: Facebook security wall ({e}). Checkpoint saved. Resolve it by hand in a normal browser; do not rerun until it is clear.[/]")
            raise
        finally:
            cap.on_document = None
            await self.clear_route(page, run)

    async def load(self, page, url: str, cp: Checkpoint, run: TabRun) -> None:
        """Navigate; if we have a saved cursor, rewrite the first pagination request to use it."""
        await self.clear_route(page, run)
        if cp.end_cursor and cp.friendly_name:
            target, cursor = cp.friendly_name, cp.end_cursor
            run.route_state = {"done": False}

            async def handler(route, request):
                try:
                    if not run.route_state["done"] and request.method == "POST":
                        form = parse_form(request.post_data)
                        if form["friendly_name"] == target:
                            new = rewrite_cursor(request.post_data or "", cursor)
                            if new:
                                run.route_state["done"] = True
                                self.log(f"[yellow]resume: {target} cursor rewritten to saved cursor {cursor[:20]}...[/]")
                                await route.continue_(post_data=new)
                                return
                    await route.continue_()
                except Exception:
                    try:
                        await route.continue_()
                    except Exception:
                        pass

            run.route = handler
            await page.route("**/api/graphql/**", handler)
        await page.goto(url, wait_until="domcontentloaded")
        await asyncio.sleep(_rand([3, 6]))
        await assert_safe(page)

    async def clear_route(self, page, run: TabRun) -> None:
        if run.route:
            try:
                await page.unroute("**/api/graphql/**", run.route)
            except Exception:
                pass
            run.route = None

    def process(self, cap: GraphQLCapture, cp: Checkpoint, run: TabRun, key: str, tab: str) -> int:
        """Consume newly captured responses: dedupe items, learn pagination query, track cursor."""
        new_total = 0
        items: list[Captured] = cap.items[run.idx:]
        run.idx = len(cap.items)
        for c in items:
            if c.tag != tab:
                continue
            ids = tab_item_ids(c.payloads, tab)
            new_total += self.store.add_seen(key, tab, ids) if ids else 0
            pi = c.page_info if c.page_info is not None else shallowest_page_info(c.payloads)
            if not pi or not c.friendly_name:
                continue
            has_cursor_var = isinstance(c.variables, dict) and "cursor" in c.variables
            if cp.friendly_name is None and ids and has_cursor_var:
                cp.friendly_name, cp.doc_id = c.friendly_name, c.doc_id
                self.log(f"{tab}: pagination query is [magenta]{c.friendly_name}[/] (doc_id {c.doc_id})")
            if c.friendly_name == cp.friendly_name:
                if c.doc_id:
                    cp.doc_id = c.doc_id
                if pi.get("end_cursor"):
                    cp.end_cursor = pi["end_cursor"]
                cp.has_next = None if pi.get("has_next_page") is None else int(bool(pi.get("has_next_page")))
                if pi.get("has_next_page") is False:
                    run.ended = True
        cp.items_seen = self.store.seen_count(key, tab)
        return new_total

    async def loop(self, page, cap: GraphQLCapture, cp: Checkpoint, run: TabRun, key: str, tab: str, max_posts: int | None) -> None:
        p = self.p
        stall_cycles = p.get("stall_scroll_cycles", 5)
        no_resp_s = p.get("stall_no_response_s", 30)
        max_attempts = p.get("stall_max_attempts", 3)
        reload_every = p.get("proactive_reload_every", 400)
        loop = asyncio.get_running_loop()
        last_progress_t = loop.time()

        while True:
            self.check_time()  # per-profile cap / hard stop
            await self.human_scroll(page)
            await asyncio.sleep(_rand(p.get("scroll_delay_s", [2, 7])))
            await cap.drain()
            new = self.process(cap, cp, run, key, tab)
            run.cycles += 1
            self.store.save_checkpoint(cp)  # checkpoint after every batch

            if new:
                run.idle_cycles, run.attempts = 0, 0
                run.since_reload += new
                last_progress_t = loop.time()
                self.log(f"{tab}: +{new} (total {cp.items_seen}) cursor={(cp.end_cursor or '-')[:16]}... has_next={cp.has_next}")
            else:
                run.idle_cycles += 1

            if run.ended:
                cp.status, cp.reason = "complete", "page_info.has_next_page=false"
                self.store.save_checkpoint(cp)
                self.log(f"[green]{tab}: reached the true end ({cp.items_seen} items)[/]")
                return
            if max_posts and cp.items_seen >= max_posts:
                cp.status, cp.reason = "partial", f"--max-posts {max_posts} reached"
                self.store.save_checkpoint(cp)
                self.log(f"[yellow]{tab}: stopped at --max-posts {max_posts}[/]")
                return

            if run.cycles % 5 == 0:
                await assert_safe(page)

            # proactive reload: the DOM grows until the tab slows down or crashes
            if run.since_reload >= reload_every and cp.end_cursor and cp.friendly_name:
                self.log(f"{tab}: proactive reload after {run.since_reload} items, continuing from saved cursor")
                cp.reloads += 1
                run.since_reload = 0
                await self.load(page, tab_url(self._base(key), tab), cp, run)
                continue

            # stall detection
            reason = None
            if run.idle_cycles >= stall_cycles:
                reason = f"no new items for {run.idle_cycles} scroll cycles"
            elif cap.last_response_ts and loop.time() - max(cap.last_response_ts, last_progress_t) > no_resp_s and run.idle_cycles >= 2:
                reason = f"no GraphQL response for {no_resp_s}s"
            else:
                banner = await self.error_banner(page)
                if banner:
                    reason = f"error banner: {banner!r}"
            if not reason:
                continue

            if run.ssr_end and cp.friendly_name is None:
                cp.status, cp.reason = "complete", "single page: first HTML load said has_next_page=false"
                self.store.save_checkpoint(cp)
                self.log(f"[green]{tab}: complete (one page only, {cp.items_seen} items)[/]")
                return

            run.attempts += 1
            cp.stalls += 1
            self.store.save_checkpoint(cp)
            if run.attempts > max_attempts:
                cp.status, cp.reason = "stalled", reason
                self.store.save_checkpoint(cp)
                self.log(f"[red]{tab}: stalled after {max_attempts} recovery attempts ({reason}); moving on. `fbcrawl resume {key}` continues from the saved cursor.[/]")
                return
            self.log(f"[yellow]{tab}: stall ({reason}); recovery attempt {run.attempts}/{max_attempts}[/]")
            await self.recover(page, cp, run, key, tab, run.attempts)
            run.idle_cycles = 0
            last_progress_t = loop.time()

    def _base(self, key: str) -> str:
        return (self.store.get_profile(key) or {}).get("base_url")

    async def recover(self, page, cp: Checkpoint, run: TabRun, key: str, tab: str, attempt: int) -> None:
        if attempt == 1:
            wait = 15 * random.uniform(1, 1.6)
            self.log(f"  wait {wait:.0f}s (backoff)")
            await asyncio.sleep(wait)
        elif attempt == 2:
            self.log("  scroll up a little and back down")
            for _ in range(random.randint(3, 5)):
                await page.mouse.wheel(0, -random.randint(300, 600))
                await asyncio.sleep(_rand([0.3, 0.8]))
            await asyncio.sleep(_rand([3, 6]))
            for _ in range(random.randint(6, 9)):
                await page.mouse.wheel(0, random.randint(400, 700))
                await asyncio.sleep(_rand([0.3, 0.8]))
            await asyncio.sleep(30 * random.uniform(1, 1.5))
        else:
            self.log("  reload the tab and resume from the saved cursor")
            cp.reloads += 1
            run.since_reload = 0
            await self.load(page, tab_url(self._base(key), tab), cp, run)

    # ------------------------------------------------------------------ #
    # Behaviour
    # ------------------------------------------------------------------ #
    async def human_scroll(self, page, steps: int | None = None) -> None:
        steps = steps or 1
        for _ in range(steps):
            if random.random() < 0.35:
                vp = page.viewport_size or {"width": 1366, "height": 768}
                await page.mouse.move(random.randint(200, vp["width"] - 200), random.randint(150, vp["height"] - 150),
                                      steps=random.randint(5, 15))
            for _ in range(random.randint(3, 7)):
                await page.mouse.wheel(0, random.randint(120, 380))
                await asyncio.sleep(_rand([0.08, 0.35]))
            if random.random() < 0.12:
                await page.mouse.wheel(0, -random.randint(80, 260))
                await asyncio.sleep(_rand([0.3, 0.9]))
            self.scrolls_until_pause -= 1
            if self.scrolls_until_pause <= 0:
                pause = _rand(self.p.get("long_pause_s", [20, 60]))
                self.log(f"[dim]reading pause {pause:.0f}s[/]")
                await asyncio.sleep(pause)
                self.scrolls_until_pause = _rand(self.p.get("long_pause_every", [15, 30]), integer=True)

    async def maybe_session_cooldown(self) -> None:
        cap = self.p.get("session_cap_min", 45) * 60
        if time.time() - self.session_start > cap:
            cool = _rand(self.p.get("session_cooldown_min", [8, 15])) * 60
            self.log(f"[cyan]session cap reached; cooling down {cool / 60:.0f} min[/]")
            await asyncio.sleep(cool)
            self.session_start = time.time()

    async def error_banner(self, page) -> str | None:
        try:
            txt = (await page.evaluate(
                "(() => { const h = window.innerHeight; let s = '';"
                " for (const el of document.querySelectorAll('[role=alert], [role=dialog], div[aria-live]')) s += ' ' + el.innerText;"
                " return s.slice(0, 3000); })()")).lower()
        except Exception:
            return None
        for b in ERROR_BANNERS:
            if b in txt:
                return b
        return None
