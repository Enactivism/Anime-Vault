from __future__ import annotations

from typing import Any


LINK_SNAPSHOT_FIELDS = (
    "playback_url",
    "playback_mode",
    "local_media_dir",
    "episode_count",
    "episode_root_domain",
    "episode_route",
    "episode_query_prefix",
    "episode_start_number",
    "episode_other",
    "resource_type",
    "playlist_name",
    "playlist_episodes",
    "playlist_episode_offset",
)


def extract_link_snapshot(anime: dict[str, Any]) -> dict[str, Any]:
    """Extract only playback/M3U8 link fields from an anime record."""
    return {
        "playback_url": str(anime.get("playback_url", "") or ""),
        "playback_mode": str(anime.get("playback_mode", "online") or "online"),
        "local_media_dir": str(anime.get("local_media_dir", "") or ""),
        "episode_count": int(anime.get("episode_count", 0) or 0),
        "episode_root_domain": str(anime.get("episode_root_domain", "") or ""),
        "episode_route": str(anime.get("episode_route", "") or ""),
        "episode_query_prefix": str(anime.get("episode_query_prefix", "") or ""),
        "episode_start_number": int(anime.get("episode_start_number", 1) or 1),
        "episode_other": str(anime.get("episode_other", "") or ""),
        "resource_type": str(anime.get("resource_type", "link") or "link"),
        "playlist_name": str(anime.get("playlist_name", "") or ""),
        "playlist_episodes": list(anime.get("playlist_episodes", []) or []),
        "playlist_episode_offset": int(anime.get("playlist_episode_offset", 0) or 0),
    }


def merge_device_links(
    anime: dict[str, Any], snapshot: dict[str, Any] | None
) -> dict[str, Any]:
    """Return a copy of ``anime`` overlaid with a device's saved link/M3U8 snapshot."""
    if not snapshot:
        return anime
    merged = dict(anime)
    for field in LINK_SNAPSHOT_FIELDS:
        if field in snapshot:
            merged[field] = snapshot[field]
    return merged
