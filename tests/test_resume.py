import json
from urllib.parse import parse_qs

from fbcrawl.capture import rewrite_cursor, shallowest_page_info
from fbcrawl.crawler import Crawler, TabRun
from fbcrawl.capture import Captured, GraphQLCapture
from fbcrawl.store import Store

PD = ("av=1&__user=1&fb_api_req_friendly_name=ProfileCometTimelineFeedRefetchQuery&doc_id=99"
      "&variables=" + "%7B%22count%22%3A3%2C%22cursor%22%3A%22OLD%22%2C%22id%22%3A%2242%22%7D")


def test_rewrite_cursor_replaces_only_cursor():
    out = rewrite_cursor(PD, "SAVED_CURSOR")
    qs = parse_qs(out)
    v = json.loads(qs["variables"][0])
    assert v == {"count": 3, "cursor": "SAVED_CURSOR", "id": "42"}
    assert qs["doc_id"] == ["99"] and qs["fb_api_req_friendly_name"] == ["ProfileCometTimelineFeedRefetchQuery"]


def test_rewrite_cursor_ignores_requests_without_cursor():
    assert rewrite_cursor("doc_id=1&variables=%7B%22id%22%3A%221%22%7D", "X") is None
    assert rewrite_cursor("doc_id=1", "X") is None


def test_shallowest_page_info_ignores_nested_comment_pagination():
    payloads = [
        {"data": {"node": {"timeline_list_feed_units": {"edges": [
            {"node": {"__typename": "Story", "id": "s1", "feedback": {"comments": {"page_info": {"has_next_page": False, "end_cursor": "c"}}}}}]}}}},
        {"label": "x$page_info", "data": {"page_info": {"has_next_page": True, "end_cursor": "FEED2"}}},
    ]
    assert shallowest_page_info(payloads) == {"has_next_page": True, "end_cursor": "FEED2"}


def _cap(seq, cursor, has_next, ids):
    payloads = [
        {"data": {"node": {"timeline_list_feed_units": {"edges": [{"node": {"__typename": "Story", "id": i}} for i in ids]}}}},
        {"label": "p", "data": {"page_info": {"has_next_page": has_next, "end_cursor": cursor}}},
    ]
    return Captured(seq=seq, url="u", friendly_name="ProfileCometTimelineFeedRefetchQuery", doc_id="99",
                    variables={"cursor": "prev", "count": 3}, status=200, size=1, payloads=payloads,
                    raw_path=None, tag="timeline")


def test_checkpoint_survives_interruption_and_resumes_from_cursor(tmp_path):
    cfg = {"paths": {"data_dir": str(tmp_path / "data")}, "pacing": {}}
    store = Store(tmp_path / "s.sqlite")
    crawler = Crawler(cfg, store, log=lambda *a, **k: None)

    # first run: two pages captured, then "Ctrl+C"
    cap = GraphQLCapture()
    cp = store.get_checkpoint("42", "timeline")
    run = TabRun()
    cap.items += [_cap(1, "C1", True, ["a", "b", "c"]), _cap(2, "C2", True, ["c", "d", "e"])]
    assert crawler.process(cap, cp, run, "42", "timeline") == 5   # 'c' deduped
    cp.status = "interrupted"
    store.save_checkpoint(cp)
    store.close()

    # new process: state comes back from SQLite
    store2 = Store(tmp_path / "s.sqlite")
    cp2 = store2.get_checkpoint("42", "timeline")
    assert (cp2.status, cp2.end_cursor, cp2.friendly_name, cp2.items_seen) == ("interrupted", "C2", "ProfileCometTimelineFeedRefetchQuery", 5)

    # resume: the page's first pagination request is rewritten to the saved cursor
    first_request = PD
    resumed = json.loads(parse_qs(rewrite_cursor(first_request, cp2.end_cursor))["variables"][0])
    assert resumed["cursor"] == "C2"

    # the page after C2 arrives, and it is the last one
    crawler2 = Crawler(cfg, store2, log=lambda *a, **k: None)
    cap2, run2 = GraphQLCapture(), TabRun()
    cap2.items.append(_cap(3, "C3", False, ["e", "f"]))
    assert crawler2.process(cap2, cp2, run2, "42", "timeline") == 1
    assert run2.ended and cp2.items_seen == 6 and cp2.has_next == 0
    store2.close()
