"""Fetch posts from the Instructure Community (Vanilla Forums) public API."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

import config

log = logging.getLogger(__name__)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "canvas-release-notes-checker/1.0", "Accept": "application/json"})


def _get(url: str, params: dict | None = None, retries: int = 3):
    for attempt in range(1, retries + 1):
        try:
            r = SESSION.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == retries:
                raise
            log.warning("GET %s failed (%s); retrying", url, e)
            time.sleep(2 * attempt)


def list_posts(since_days: int | None = None, max_pages: int = 10, page_size: int = 30) -> list[dict]:
    """Newest-first list of posts in the release-notes category (includes `body`)."""
    cutoff = None
    if since_days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
    posts: list[dict] = []
    for page in range(1, max_pages + 1):
        batch = _get(
            f"{config.API_BASE}/discussions",
            {"categoryID": config.CATEGORY_ID, "limit": page_size, "page": page,
             "sort": "-dateInserted"},
        )
        if not batch:
            break
        stop = False
        for p in batch:
            inserted = datetime.fromisoformat(p["dateInserted"].replace("Z", "+00:00"))
            if cutoff and inserted < cutoff:
                stop = True
                break
            posts.append(p)
        if stop or len(batch) < page_size or not cutoff:
            break
    return posts


def get_post(discussion_id: int) -> dict:
    return _get(f"{config.API_BASE}/discussions/{discussion_id}")
