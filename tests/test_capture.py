from fbcrawl.capture import (
    extract_script_json,
    find_page_infos,
    iter_bbox_results,
    parse_form,
    split_json_stream,
)


def test_split_multiline_with_xssi_guard():
    body = 'for (;;);{"data":{"a":1}}\n{"label":"x","data":{"b":2}}\n{"extensions":{"is_final":true}}'
    out = split_json_stream(body)
    assert [list(o)[0] for o in out] == ["data", "label", "extensions"]


def test_split_concatenated_no_newlines():
    assert split_json_stream('{"a":1}{"b":2}') == [{"a": 1}, {"b": 2}]


def test_split_skips_bad_line_keeps_rest():
    assert split_json_stream('{"a":1}\n{broken\n{"c":3}') == [{"a": 1}, {"c": 3}]


def test_split_empty():
    assert split_json_stream("") == []
    assert split_json_stream("for (;;);") == []


def test_parse_form():
    pd = "av=1&fb_api_req_friendly_name=ProfileCometTimelineFeedRefetchQuery&doc_id=123&variables=%7B%22cursor%22%3A%22abc%22%2C%22count%22%3A3%7D"
    f = parse_form(pd)
    assert f["friendly_name"] == "ProfileCometTimelineFeedRefetchQuery"
    assert f["doc_id"] == "123"
    assert f["variables"] == {"cursor": "abc", "count": 3}


def test_parse_form_none():
    assert parse_form(None)["variables"] == {}


def test_script_json_and_bbox():
    html = (
        '<script type="application/json" data-sjs>{"require":[["x",[{"__bbox":{"result":{"data":{"user":{"id":"1"}}}}}]]]}</script>'
        '<script type="application/json"></script><script>var x=1</script>'
    )
    blocks = extract_script_json(html)
    assert len(blocks) == 1
    results = list(iter_bbox_results(blocks[0]))
    assert results == [{"data": {"user": {"id": "1"}}}]


def test_find_page_infos():
    obj = {"data": {"node": {"feed": {"edges": [], "page_info": {"has_next_page": True, "end_cursor": "C1"}}}}}
    assert find_page_infos(obj) == [{"has_next_page": True, "end_cursor": "C1"}]
