"""Browser session: one persistent Chromium profile, same fingerprint every run.

The engine is switchable between Playwright and patchright (an open-source
drop-in fork that patches common automation leaks). Both expose the same API.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from .config import resolve_path

LOGIN_COOKIE = "c_user"  # set by Facebook only for a logged-in session


def _engine(name: str):
    if name == "patchright":
        from patchright.async_api import async_playwright  # type: ignore
    else:
        from playwright.async_api import async_playwright
    return async_playwright


@asynccontextmanager
async def open_context(cfg: dict[str, Any]) -> AsyncIterator[Any]:
    b = cfg["browser"]
    engine = b.get("engine", "playwright")
    profile_dir = resolve_path(b.get("profile_dir", ".browser-profile"))
    profile_dir.mkdir(parents=True, exist_ok=True)

    kwargs: dict[str, Any] = dict(
        user_data_dir=str(profile_dir),
        headless=bool(b.get("headless", False)),
        locale=b.get("locale", "en-US"),
        timezone_id=b.get("timezone", "Asia/Kolkata"),
        viewport=b.get("viewport") or {"width": 1366, "height": 768},
    )
    if b.get("channel"):
        kwargs["channel"] = b["channel"]
    if b.get("user_agent"):
        kwargs["user_agent"] = b["user_agent"]
    if engine != "patchright":
        # patchright handles this itself and recommends no extra flags
        kwargs["args"] = ["--disable-blink-features=AutomationControlled"]

    async with _engine(engine)() as pw:
        ctx = await pw.chromium.launch_persistent_context(**kwargs)
        try:
            yield ctx
        finally:
            try:
                await ctx.close()
            except Exception:
                pass


async def is_logged_in(ctx) -> bool:
    cookies = await ctx.cookies("https://www.facebook.com")
    return any(c["name"] == LOGIN_COOKIE and c.get("value") for c in cookies)


async def wait_for_login(ctx, page, log=print, poll_s: float = 2.0, timeout_s: float = 600) -> bool:
    """Open facebook.com and wait for the USER to log in by hand.

    Login state is decided ONLY by the c_user cookie, never by the URL:
    facebook.com/ shows the login form without "/login" in the address.
    We never type credentials and never prompt on stdin.
    """
    if await is_logged_in(ctx):
        return True
    await page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
    log(f"[bold yellow]Not logged in.[/] Log in to Facebook in the browser window yourself. "
        f"Checking for the session cookie every {poll_s:g}s for up to {timeout_s / 60:g} min.")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        try:
            if await is_logged_in(ctx):
                return True
        except Exception:
            log("[red]The browser window was closed before login finished.[/]")
            return False
        await asyncio.sleep(poll_s)
    log("[red]Timed out waiting for login.[/]")
    return False
