"""Network-error backoff, per-profile cap, hard stop and crawl-file parsing (no browser)."""

import asyncio
import time

import pytest

from fbcrawl.cli import _stop_epoch
from fbcrawl.crawler import (
    Crawler,
    HardStop,
    NetworkGiveUp,
    ProfileCapped,
    is_network_error,
)
from fbcrawl.danger import DangerError
from fbcrawl.store import Store


class FakeTimeout(Exception):
    pass


FakeTimeout.__name__ = "TimeoutError"


def make_crawler(tmp_path, **pacing):
    cfg = {"pacing": {"net_backoff_s": [0, 0], **pacing}, "paths": {"data_dir": str(tmp_path)}}
    logs: list[str] = []
    c = Crawler(cfg, Store(tmp_path / "t.sqlite"), log=logs.append)
    return c, logs


def test_is_network_error():
    assert is_network_error(Exception("Page.goto: net::ERR_CONNECTION_RESET at https://x"))
    assert is_network_error(Exception("Page.goto: net::ERR_INTERNET_DISCONNECTED"))
    assert is_network_error(FakeTimeout("Page.goto: Timeout 30000ms exceeded."))
    assert is_network_error(Exception("An existing connection was forcibly closed by the remote host"))
    assert not is_network_error(ValueError("not a Facebook URL"))
    assert not is_network_error(DangerError("checkpoint"))
    assert not is_network_error(ProfileCapped("30-min cap"))


def test_net_retry_recovers(tmp_path):
    c, logs = make_crawler(tmp_path)
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise Exception("net::ERR_CONNECTION_CLOSED")
        return "ok"

    assert asyncio.run(c.with_net_retry("timeline", flaky)) == "ok"
    assert calls["n"] == 3
    assert sum("backoff" in l for l in logs) == 2
    assert c.cooldown_mult == 2.0  # repeated drops double the cool-downs


def test_net_retry_gives_up_after_three_backoffs(tmp_path):
    c, logs = make_crawler(tmp_path)
    calls = {"n": 0}

    async def down():
        calls["n"] += 1
        raise Exception("net::ERR_CONNECTION_RESET")

    with pytest.raises(NetworkGiveUp):
        asyncio.run(c.with_net_retry("reels", down))
    assert calls["n"] == 4  # first try + 3 retries after 3 backoffs


def test_net_retry_passes_other_errors_through(tmp_path):
    c, _ = make_crawler(tmp_path)

    async def bug():
        raise KeyError("x")

    with pytest.raises(KeyError):
        asyncio.run(c.with_net_retry("about", bug))


def test_check_time(tmp_path):
    c, _ = make_crawler(tmp_path)
    c.check_time()  # nothing set: no-op
    c.profile_cap_s, c.profile_deadline = 1800, time.time() - 1
    with pytest.raises(ProfileCapped):
        c.check_time()
    c.stop_at = time.time() - 1
    with pytest.raises(HardStop):  # hard stop wins over the cap
        c.check_time()


def test_sleep_stops_at_hard_stop(tmp_path):
    c, _ = make_crawler(tmp_path)
    c.stop_at = time.time() + 0.05
    t0 = time.time()
    with pytest.raises(HardStop):
        asyncio.run(c.sleep(60))
    assert time.time() - t0 < 2


def test_fbcrawl_data_env_redirects_output(monkeypatch):
    from fbcrawl.config import load_config

    monkeypatch.setenv("FBCRAWL_DATA", "demo_data")
    cfg = load_config()
    assert cfg["paths"]["data_dir"] == "demo_data"
    assert cfg["paths"]["db"].replace("\\", "/") == "demo_data/crawl.sqlite"
    monkeypatch.delenv("FBCRAWL_DATA")
    assert load_config()["paths"]["data_dir"] == "data"


def test_crawl_file_skips_bom_and_comments(tmp_path):
    p = tmp_path / "u.txt"
    p.write_text("# comment\nhttps://www.facebook.com/a\n\n", encoding="utf-8-sig")
    lines = [l.strip().lstrip("﻿") for l in p.read_text(encoding="utf-8-sig").splitlines()]
    assert [l for l in lines if l and not l.startswith("#")] == ["https://www.facebook.com/a"]


def test_stop_epoch_is_in_the_future():
    t = _stop_epoch("00:00")
    assert t > time.time() and t - time.time() <= 86400
    assert _stop_epoch(None) is None
