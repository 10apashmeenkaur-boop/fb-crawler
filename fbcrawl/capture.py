"""Network capture: GraphQL responses and the embedded JSON in the first HTML load.

Nothing here knows about Facebook field names except the transport details
(the `for (;;);` guard, the form fields `fb_api_req_friendly_name` / `doc_id` /
`variables`, and `<script type="application/json">`). Content field names live
in extract/fields.py.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs

XSSI_PREFIX = "for (;;);"
_decoder = json.JSONDecoder()


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested)
# --------------------------------------------------------------------------- #

def split_json_stream(text: str) -> list[Any]:
    """Split a GraphQL body that may hold several JSON documents.

    Facebook streams @defer/@stream results as one JSON object per line and may
    prefix the body with the XSSI guard `for (;;);`. We don't rely on newlines:
    raw_decode walks the buffer object by object, so `{..}{..}` also works.
    """
    out: list[Any] = []
    if not text:
        return out
    s = text.lstrip()
    if s.startswith(XSSI_PREFIX):
        s = s[len(XSSI_PREFIX):]
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if s.startswith(XSSI_PREFIX, i):
            i += len(XSSI_PREFIX)
            continue
        try:
            obj, end = _decoder.raw_decode(s, i)
        except json.JSONDecodeError:
            # skip to next line and keep going; one bad chunk must not lose the rest
            nl = s.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        out.append(obj)
        i = end
    return out


def parse_form(post_data: str | None) -> dict[str, Any]:
    """Pull friendly_name, doc_id and decoded variables out of a GraphQL POST body."""
    if not post_data:
        return {"friendly_name": None, "doc_id": None, "variables": {}}
    qs = parse_qs(post_data, keep_blank_values=True)
    get = lambda k: (qs.get(k) or [None])[0]  # noqa: E731
    variables: Any = {}
    raw_vars = get("variables")
    if raw_vars:
        try:
            variables = json.loads(raw_vars)
        except json.JSONDecodeError:
            variables = {"_raw": raw_vars}
    return {
        "friendly_name": get("fb_api_req_friendly_name"),
        "doc_id": get("doc_id"),
        "variables": variables,
    }


_SCRIPT_JSON_RE = re.compile(
    r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', re.S | re.I
)


def extract_script_json(html: str) -> list[Any]:
    """Parse every <script type="application/json"> block in an HTML page."""
    out = []
    for m in _SCRIPT_JSON_RE.finditer(html):
        body = m.group(1).strip()
        if not body:
            continue
        try:
            out.append(json.loads(body))
        except json.JSONDecodeError:
            continue
    return out


def iter_bbox_results(obj: Any) -> Iterator[Any]:
    """Yield every `__bbox.result` payload nested anywhere inside obj.

    In SSR'd pages the Relay preloaded query results sit at
    ...["__bbox"]["result"] deep inside the `require` arrays.
    """
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            bbox = cur.get("__bbox")
            if isinstance(bbox, dict) and "result" in bbox:
                yield bbox["result"]
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def walk(obj: Any) -> Iterator[dict]:
    """Iterate every dict nested in obj (iterative, no recursion limit)."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def find_page_infos(obj: Any) -> list[dict]:
    """Every page_info dict (has_next_page / end_cursor) inside obj."""
    found = []
    for d in walk(obj):
        pi = d.get("page_info")
        if isinstance(pi, dict) and ("end_cursor" in pi or "has_next_page" in pi):
            found.append(pi)
    return found


def safe_name(s: str | None, maxlen: int = 80) -> str:
    s = s or "unknown"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)[:maxlen]


# --------------------------------------------------------------------------- #
# Live capture
# --------------------------------------------------------------------------- #

@dataclass
class Captured:
    seq: int
    url: str
    friendly_name: str | None
    doc_id: str | None
    variables: Any
    status: int
    size: int
    payloads: list[Any]
    raw_path: Path | None
    tag: str = ""
    ts: float = 0.0


@dataclass
class GraphQLCapture:
    """Attach to a page; record every POST /api/graphql/ response.

    `on_payload` (optional) is called for each Captured as it arrives.
    `tag` lets the caller label responses with the current tab.
    """
    raw_dir: Path | None = None
    on_payload: Callable[[Captured], Any] | None = None
    tag: str = ""
    seq: int = 0
    items: list[Captured] = field(default_factory=list)
    documents: list[tuple[str, str]] = field(default_factory=list)  # (url, html)
    last_response_ts: float = 0.0
    _tasks: set = field(default_factory=set)

    def attach(self, page) -> None:
        page.on("response", self._on_response)

    def _on_response(self, response) -> None:
        t = asyncio.ensure_future(self._handle(response))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _handle(self, response) -> None:
        req = response.request
        try:
            if req.resource_type == "document" and "facebook.com" in response.url:
                html = await response.text()
                self.documents.append((response.url, html))
                if self.raw_dir:
                    d = self.raw_dir / (self.tag or "misc")
                    d.mkdir(parents=True, exist_ok=True)
                    (d / f"document_{len(self.documents):02d}.html").write_text(html, encoding="utf-8")
                return
            if req.method != "POST" or "/api/graphql/" not in response.url:
                return
            text = await response.text()
        except Exception:
            return  # body gone (navigation, redirect); nothing to keep

        loop = asyncio.get_running_loop()
        self.last_response_ts = loop.time()
        form = parse_form(req.post_data)
        payloads = split_json_stream(text)
        self.seq += 1
        raw_path = None
        if self.raw_dir:
            d = self.raw_dir / (self.tag or "misc")
            d.mkdir(parents=True, exist_ok=True)
            raw_path = d / f"{self.seq:04d}_{safe_name(form['friendly_name'])}.json"
            raw_path.write_text(
                json.dumps(
                    {
                        "friendly_name": form["friendly_name"],
                        "doc_id": form["doc_id"],
                        "variables": form["variables"],
                        "status": response.status,
                        "url": response.url,
                        "payloads": payloads,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        cap = Captured(
            seq=self.seq,
            url=response.url,
            friendly_name=form["friendly_name"],
            doc_id=form["doc_id"],
            variables=form["variables"],
            status=response.status,
            size=len(text),
            payloads=payloads,
            raw_path=raw_path,
            tag=self.tag,
            ts=self.last_response_ts,
        )
        self.items.append(cap)
        if self.on_payload:
            r = self.on_payload(cap)
            if asyncio.iscoroutine(r):
                await r
