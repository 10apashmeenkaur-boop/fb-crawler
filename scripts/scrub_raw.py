"""One-off migration for dumps written before fbcrawl/privacy.py existed.

For each data/<profile>/raw/ :
  * raw HTML  -> <seq>_SSR.json with only allowlisted, scrubbed embedded results; HTML deleted
  * GraphQL dumps of non-profile queries (Messenger, search, settings ...) deleted
  * remaining dumps scrubbed (tokens, viewer_* objects, the account's id and name)

The account's id/name are read from the old HTML (CurrentUserInitialData) and
from data/crawl.sqlite. Prints counts only, never the values.

    python scripts/scrub_raw.py [profile_key ...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fbcrawl.capture import extract_script_json  # noqa: E402
from fbcrawl.config import load_config, resolve_path  # noqa: E402
from fbcrawl.privacy import Scrubber, is_profile_query, profile_ssr_results, viewer_from_html  # noqa: E402
from fbcrawl.store import Store  # noqa: E402


def main(keys: list[str]) -> int:
    cfg = load_config()
    data = resolve_path(cfg["paths"]["data_dir"])
    store = Store(resolve_path(cfg["paths"]["db"]))
    scrub = Scrubber(store.get_secret("viewer_id"), store.get_secret("viewer_names") or [])

    dirs = [data / k for k in keys] if keys else [p for p in data.iterdir() if (p / "raw").is_dir()]
    # learn the viewer from any old HTML first
    for pdir in dirs:
        for f in (pdir / "raw").glob("*/*.html"):
            v = viewer_from_html(f.read_text(encoding="utf-8"))
            if v:
                scrub.update(v["id"], v["names"])
                store.set_secret("viewer_id", v["id"])
                store.set_secret("viewer_names", sorted(set(v["names"]) | set(store.get_secret("viewer_names") or [])))
    if not scrub.ids:
        print("warning: logged-in account id unknown; only tokens and viewer_* objects will be scrubbed")

    for pdir in dirs:
        html_n = dropped = scrubbed = 0
        for f in sorted((pdir / "raw").glob("*/*")):
            if f.suffix == ".html":
                ssr = scrub(profile_ssr_results(extract_script_json(f.read_text(encoding="utf-8"))))
                seq = f.name.split("_")[0]
                (f.parent / f"{seq}_SSR.json").write_text(
                    json.dumps({"friendly_name": "SSR", "results": ssr}, ensure_ascii=False), encoding="utf-8")
                f.unlink()
                html_n += 1
            elif f.suffix == ".json":
                d = json.loads(f.read_text(encoding="utf-8"))
                name = d.get("friendly_name")
                if name != "SSR" and not is_profile_query(name):
                    f.unlink()
                    dropped += 1
                    continue
                d.pop("url", None)
                f.write_text(json.dumps(scrub(d), ensure_ascii=False), encoding="utf-8")
                scrubbed += 1
        print(f"{pdir.name}: {html_n} HTML -> SSR json, {dropped} non-profile dumps deleted, {scrubbed} dumps scrubbed")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
