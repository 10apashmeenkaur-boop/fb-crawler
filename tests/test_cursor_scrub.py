"""Cursors must survive scrubbing: they are read from the unscrubbed response."""

import asyncio
import json
from pathlib import Path

from fbcrawl.capture import GraphQLCapture
from fbcrawl.privacy import REDACTED

VID = "100012345678901"
# an opaque cursor that happens to contain the viewer id and name
CURSOR = f"Cg8Ob3Jn{VID}xyzTestabc"


class FakeRequest:
    resource_type = "fetch"
    method = "POST"
    post_data = "fb_api_req_friendly_name=ProfileCometTimelineFeedRefetchQuery&doc_id=1&variables=%7B%22cursor%22%3A%22A%22%7D"


class FakeResponse:
    url = "https://www.facebook.com/api/graphql/"
    status = 200
    request = FakeRequest()

    async def text(self):
        body = {"data": {"node": {"timeline_list_feed_units": {"edges": [{"node": {"__typename": "Story", "id": "S1"}}],
                                                               "page_info": {"has_next_page": True, "end_cursor": CURSOR}}}}}
        return json.dumps(body)


def test_cursor_kept_intact_but_dump_scrubbed(tmp_path: Path):
    cap = GraphQLCapture(raw_dir=tmp_path)
    cap.scrub.update(VID, ["Test"])
    cap.tag = "timeline"

    async def run():
        await cap._handle(FakeResponse())

    asyncio.run(run())
    c = cap.items[-1]
    assert c.page_info["end_cursor"] == CURSOR             # used for the checkpoint: untouched
    written = next((tmp_path / "timeline").glob("*.json")).read_text(encoding="utf-8")
    assert VID not in written and REDACTED in written       # the dump on disk is still scrubbed
