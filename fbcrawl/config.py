"""Load config.yaml into a plain nested dict with attribute-free access helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    p = Path(path) if path else DEFAULT_CONFIG
    with open(p, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    # FBCRAWL_DATA=demo_data sends all output and the state DB to another folder
    # (e.g. a demo run that must not touch the real data/). The browser session is shared.
    alt = os.environ.get("FBCRAWL_DATA")
    if alt:
        paths = cfg.setdefault("paths", {})
        paths["data_dir"] = alt
        paths["db"] = str(Path(alt) / "crawl.sqlite")
    return cfg


def resolve_path(p: str | Path) -> Path:
    """Paths in config are relative to the repo root."""
    p = Path(p)
    return p if p.is_absolute() else ROOT / p
