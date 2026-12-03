"""fbcrawl command line."""

from __future__ import annotations

import asyncio

import typer
from rich.console import Console

from .browser import open_context, wait_for_login
from .config import load_config

app = typer.Typer(add_completion=False, help="Facebook public-profile crawler")
console = Console()


@app.callback()
def main() -> None:
    """Facebook public-profile crawler."""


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


if __name__ == "__main__":
    app()
