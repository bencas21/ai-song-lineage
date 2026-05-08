"""YouTube Data API v3 integration for auto-populating media_url on new song nodes.

Uses the `search.list` endpoint with the existing GOOGLE_API_KEY. Free tier
allows 10,000 units/day; each search.list call costs 100 units = 100 calls/day.

On any failure (API error, quota exhaustion, zero results), falls back to a
YouTube search URL. Never raises — always returns a usable URL.
"""

from __future__ import annotations

import logging
from urllib.parse import quote_plus

import requests

from src.config import settings

log = logging.getLogger(__name__)


def fetch_youtube_url(
    title: str,
    artist: str | None = None,
    year: int | None = None,
    timeout: int = 5,
) -> str:
    """Search YouTube for a song and return the top video URL.

    Falls back to a YouTube search URL on any failure.
    """
    parts = []
    if artist:
        parts.append(artist)
    parts.append(title)
    query = " ".join(parts)
    fallback = f"https://www.youtube.com/results?search_query={quote_plus(query)}"

    api_key = settings.youtube_api_key or settings.google_api_key
    if not api_key:
        return fallback

    try:
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet",
                "q": query,
                "type": "video",
                "videoCategoryId": "10",  # Music
                "maxResults": 1,
                "key": api_key,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        items = resp.json().get("items", [])
        if items:
            video_id = items[0]["id"]["videoId"]
            return f"https://www.youtube.com/watch?v={video_id}"
    except Exception as e:
        log.warning("YouTube API lookup failed for '%s': %s", query, e)

    return fallback
