"""Detect Facebook security walls. We never try to get past them: we stop."""

from __future__ import annotations

DANGER_URL_PARTS = ("/checkpoint/", "/login", "login.php", "/two_step_verification/")
DANGER_TEXT = (
    "temporarily blocked",
    "you're temporarily blocked",
    "confirm it's you",
    "confirm it’s you",
    "your account has been suspended",
    "we suspended your account",
    "account suspended",
    "enter the characters you see",
    "complete a security check",
)
CAPTCHA_SELECTORS = (
    "iframe[src*='captcha']",
    "iframe[src*='recaptcha']",
    "iframe[title*='captcha' i]",
    "#captcha",
)


class DangerError(RuntimeError):
    """Raised when a block/checkpoint/CAPTCHA is seen. Callers checkpoint and exit."""


def url_is_dangerous(url: str) -> str | None:
    u = url.lower()
    for part in DANGER_URL_PARTS:
        if part in u:
            return f"url contains {part!r}"
    return None


async def check_page(page) -> str | None:
    """Return a reason string if the page shows a danger sign, else None."""
    reason = url_is_dangerous(page.url)
    if reason:
        return reason
    for sel in CAPTCHA_SELECTORS:
        try:
            if await page.locator(sel).count():
                return f"captcha element {sel!r}"
        except Exception:
            pass
    try:
        # innerText of body is cheap enough at the cadence we call this
        text = (await page.evaluate("document.body ? document.body.innerText.slice(0, 20000) : ''")).lower()
    except Exception:
        return None
    for phrase in DANGER_TEXT:
        if phrase in text:
            return f"page text contains {phrase!r}"
    return None


async def assert_safe(page) -> None:
    reason = await check_page(page)
    if reason:
        raise DangerError(reason)
