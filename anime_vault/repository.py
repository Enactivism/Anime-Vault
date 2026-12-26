from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import sqlite3
import stat
import time
import zipfile
import zlib
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from .config import (
    ALLOWED_IMAGE_SUFFIXES,
    BASE_DIR,
    DB_PATH,
    DEFAULT_MEDIA_LIBRARY_DIRS,
)
from .seed import CATALOG_SEED


PASSWORD_HASH_ITERATIONS = 600_000
CATALOG_BACKUP_VERSION = 2
CATALOG_ARCHIVE_MANIFEST = "catalog.json"
DISALLOWED_ARCHIVE_TOP_DIRS = {
    ".git",
    "data",
    "anime_vault",
    "templates",
    "static",
    "tests",
    "docs",
    "__pycache__",
}
MAX_ARCHIVE_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_IMAGE_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 256 * 1024 * 1024
_EXTERNAL_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.\-]*:|//)", re.IGNORECASE)


def ensure_database() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as connection:
        media_library_table_exists = connection.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table' AND name = 'media_library_directory'
            """
        ).fetchone() is not None
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS anime (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                subtitle TEXT NOT NULL,
                release_info TEXT NOT NULL,
                studio TEXT NOT NULL,
                synopsis TEXT NOT NULL,
                cast_json TEXT NOT NULL,
                keywords_json TEXT NOT NULL,
                poster_path TEXT NOT NULL,
                still_path TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                playback_url TEXT NOT NULL DEFAULT '',
                playback_mode TEXT NOT NULL DEFAULT 'online',
                local_media_dir TEXT NOT NULL DEFAULT '',
                episode_count INTEGER NOT NULL DEFAULT 0,
                episode_root_domain TEXT NOT NULL DEFAULT '',
                episode_route TEXT NOT NULL DEFAULT '',
                episode_query_prefix TEXT NOT NULL DEFAULT '',
                episode_start_number INTEGER NOT NULL DEFAULT 1,
                episode_other TEXT NOT NULL DEFAULT '',
                resource_type TEXT NOT NULL DEFAULT 'link',
                playlist_name TEXT NOT NULL DEFAULT '',
                playlist_episodes_json TEXT NOT NULL DEFAULT '[]',
                playlist_episode_offset INTEGER NOT NULL DEFAULT 0,
                last_played_episode INTEGER NOT NULL DEFAULT 0,
                bangumi_subject_id INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        ensure_column(connection, "anime", "playback_url", "TEXT NOT NULL DEFAULT ''")
        ensure_column(connection, "anime", "playback_mode", "TEXT NOT NULL DEFAULT 'online'")
        ensure_column(connection, "anime", "local_media_dir", "TEXT NOT NULL DEFAULT ''")
        ensure_column(connection, "anime", "episode_count", "INTEGER NOT NULL DEFAULT 0")
        ensure_column(
            connection, "anime", "episode_root_domain", "TEXT NOT NULL DEFAULT ''"
        )
        ensure_column(connection, "anime", "episode_route", "TEXT NOT NULL DEFAULT ''")
        ensure_column(
            connection, "anime", "episode_query_prefix", "TEXT NOT NULL DEFAULT ''"
        )
        ensure_column(
            connection, "anime", "episode_start_number", "INTEGER NOT NULL DEFAULT 1"
        )
        ensure_column(connection, "anime", "episode_other", "TEXT NOT NULL DEFAULT ''")
        ensure_column(connection, "anime", "resource_type", "TEXT NOT NULL DEFAULT 'link'")
        ensure_column(connection, "anime", "playlist_name", "TEXT NOT NULL DEFAULT ''")
        ensure_column(
            connection, "anime", "playlist_episodes_json", "TEXT NOT NULL DEFAULT '[]'"
        )
        ensure_column(
            connection, "anime", "playlist_episode_offset", "INTEGER NOT NULL DEFAULT 0"
        )
        ensure_column(
            connection, "anime", "last_played_episode", "INTEGER NOT NULL DEFAULT 0"
        )
        ensure_column(
            connection, "anime", "bangumi_subject_id", "INTEGER NOT NULL DEFAULT 0"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS bangumi_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                access_token TEXT NOT NULL DEFAULT '',
                username TEXT NOT NULL DEFAULT '',
                nickname TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT '',
                auto_sync INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS bangumi_subject_state (
                slug TEXT PRIMARY KEY,
                subject_id INTEGER NOT NULL,
                collection_type INTEGER NOT NULL DEFAULT 0,
                ep_status INTEGER NOT NULL DEFAULT 0,
                total_episodes INTEGER NOT NULL DEFAULT 0,
                subject_name TEXT NOT NULL DEFAULT '',
                episodes_json TEXT NOT NULL DEFAULT '[]',
                synced_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS device_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                alist_base_url TEXT NOT NULL DEFAULT '',
                match_prefixes TEXT NOT NULL DEFAULT '',
                synced_at REAL NOT NULL DEFAULT 0,
                created_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        ensure_column(connection, "device_profiles", "synced_at", "REAL NOT NULL DEFAULT 0")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS device_anime_links (
                device_id INTEGER NOT NULL,
                slug TEXT NOT NULL,
                playback_url TEXT NOT NULL DEFAULT '',
                playback_mode TEXT NOT NULL DEFAULT 'online',
                local_media_dir TEXT NOT NULL DEFAULT '',
                episode_count INTEGER NOT NULL DEFAULT 0,
                episode_root_domain TEXT NOT NULL DEFAULT '',
                episode_route TEXT NOT NULL DEFAULT '',
                episode_query_prefix TEXT NOT NULL DEFAULT '',
                episode_start_number INTEGER NOT NULL DEFAULT 1,
                episode_other TEXT NOT NULL DEFAULT '',
                resource_type TEXT NOT NULL DEFAULT 'link',
                playlist_name TEXT NOT NULL DEFAULT '',
                playlist_episodes_json TEXT NOT NULL DEFAULT '[]',
                playlist_episode_offset INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (device_id, slug)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS episode_playback_progress (
                slug TEXT NOT NULL,
                episode_number INTEGER NOT NULL,
                position_seconds REAL NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL,
                PRIMARY KEY (slug, episode_number)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS anime_playback_activity (
                slug TEXT PRIMARY KEY,
                qualified_played_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS media_library_directory (
                path TEXT PRIMARY KEY,
                position INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS privacy_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                password_iterations INTEGER NOT NULL,
                session_secret BLOB NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        if not media_library_table_exists:
            connection.executemany(
                "INSERT INTO media_library_directory (path, position) VALUES (?, ?)",
                [
                    (path.as_posix(), position)
                    for position, path in enumerate(DEFAULT_MEDIA_LIBRARY_DIRS)
                ],
            )
        connection.executemany(
            """
            INSERT INTO anime (
                slug,
                title,
                subtitle,
                release_info,
                studio,
                synopsis,
                cast_json,
                keywords_json,
                poster_path,
                still_path,
                sources_json,
                playback_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                title = excluded.title,
                subtitle = excluded.subtitle,
                release_info = excluded.release_info,
                studio = excluded.studio,
                synopsis = excluded.synopsis,
                cast_json = excluded.cast_json,
                keywords_json = excluded.keywords_json,
                poster_path = excluded.poster_path,
                still_path = excluded.still_path,
                sources_json = excluded.sources_json
            """,
            [
                (
                    anime["slug"],
                    anime["title"],
                    anime["subtitle"],
                    anime["release_info"],
                    anime["studio"],
                    anime["synopsis"],
                    json.dumps(anime["cast"], ensure_ascii=False),
                    json.dumps(anime["keywords"], ensure_ascii=False),
                    anime["poster_path"],
                    anime["still_path"],
                    json.dumps(anime["sources"], ensure_ascii=False),
                    "",
                )
                for anime in CATALOG_SEED
            ],
        )
        connection.commit()
    load_catalog.cache_clear()


def load_privacy_settings() -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM privacy_settings WHERE id = 1"
        ).fetchone()
    return dict(row) if row is not None else None


def save_access_password(password: str) -> None:
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO privacy_settings (
                id,
                password_salt,
                password_hash,
                password_iterations,
                session_secret,
                updated_at
            ) VALUES (1, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                password_salt = excluded.password_salt,
                password_hash = excluded.password_hash,
                password_iterations = excluded.password_iterations,
                session_secret = excluded.session_secret,
                updated_at = excluded.updated_at
            """,
            (
                salt,
                password_hash,
                PASSWORD_HASH_ITERATIONS,
                secrets.token_bytes(32),
                time.time(),
            ),
        )
        connection.commit()


def verify_access_password(password: str) -> bool:
    settings = load_privacy_settings()
    if settings is None:
        return False
    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes(settings["password_salt"]),
        int(settings["password_iterations"]),
    )
    return secrets.compare_digest(password_hash, bytes(settings["password_hash"]))


def ensure_column(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def load_media_library_paths() -> list[str]:
    with sqlite3.connect(DB_PATH) as connection:
        rows = connection.execute(
            "SELECT path FROM media_library_directory ORDER BY position, path"
        ).fetchall()
    return [str(row[0]) for row in rows]


def save_media_library_paths(paths: list[str]) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("DELETE FROM media_library_directory")
        connection.executemany(
            "INSERT INTO media_library_directory (path, position) VALUES (?, ?)",
            [(path, position) for position, path in enumerate(paths)],
        )
        connection.commit()


@lru_cache(maxsize=1)
def load_catalog() -> list[dict[str, Any]]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM anime ORDER BY title COLLATE NOCASE"
        ).fetchall()

    catalog: list[dict[str, Any]] = []
    for row in rows:
        catalog.append(
            {
                **dict(row),
                "cast": json.loads(row["cast_json"]),
                "keywords": json.loads(row["keywords_json"]),
                "sources": json.loads(row["sources_json"]),
                "playlist_episodes": json.loads(row["playlist_episodes_json"] or "[]"),
            }
        )
    return catalog


def get_anime(slug: str) -> dict[str, Any] | None:
    for anime in load_catalog():
        if anime["slug"] == slug:
            return anime
    return None


def anime_exists(slug: str) -> bool:
    return get_anime(slug) is not None


def create_anime(record: dict[str, Any]) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO anime (
                slug,
                title,
                subtitle,
                release_info,
                studio,
                synopsis,
                cast_json,
                keywords_json,
                poster_path,
                still_path,
                sources_json,
                playback_url,
                playback_mode,
                local_media_dir,
                episode_count,
                episode_root_domain,
                episode_route,
                episode_query_prefix,
                episode_start_number,
                episode_other,
                resource_type,
                playlist_name,
                playlist_episodes_json,
                playlist_episode_offset,
                last_played_episode,
                bangumi_subject_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["slug"],
                record["title"],
                record["subtitle"],
                record["release_info"],
                record["studio"],
                record["synopsis"],
                json.dumps(record["cast"], ensure_ascii=False),
                json.dumps(record["keywords"], ensure_ascii=False),
                record["poster_path"],
                record["still_path"],
                json.dumps(record["sources"], ensure_ascii=False),
                record["playback_url"],
                record["playback_mode"],
                record["local_media_dir"],
                record["episode_count"],
                record["episode_root_domain"],
                record["episode_route"],
                record["episode_query_prefix"],
                record["episode_start_number"],
                record["episode_other"],
                record["resource_type"],
                record["playlist_name"],
                json.dumps(record["playlist_episodes"], ensure_ascii=False),
                record["playlist_episode_offset"],
                record["last_played_episode"],
                max(0, int(record.get("bangumi_subject_id", 0) or 0)),
            ),
        )
        connection.commit()
    load_catalog.cache_clear()


def update_anime(slug: str, record: dict[str, Any]) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        current_row = connection.execute(
            "SELECT last_played_episode, bangumi_subject_id FROM anime WHERE slug = ?",
            (slug,),
        ).fetchone()
        last_played = int(current_row[0]) if current_row else 0
        current_subject_id = int(current_row[1] or 0) if current_row else 0
        episode_count = int(record["episode_count"])
        if episode_count == 0 or last_played > episode_count:
            last_played = 0
        if "bangumi_subject_id" in record:
            bangumi_subject_id = max(0, int(record.get("bangumi_subject_id", 0) or 0))
        else:
            bangumi_subject_id = current_subject_id

        connection.execute(
            """
            UPDATE anime
            SET title = ?,
                subtitle = ?,
                release_info = ?,
                studio = ?,
                synopsis = ?,
                cast_json = ?,
                keywords_json = ?,
                poster_path = ?,
                still_path = ?,
                sources_json = ?,
                playback_url = ?,
                playback_mode = ?,
                local_media_dir = ?,
                episode_count = ?,
                episode_root_domain = ?,
                episode_route = ?,
                episode_query_prefix = ?,
                episode_start_number = ?,
                episode_other = ?,
                resource_type = ?,
                playlist_name = ?,
                playlist_episodes_json = ?,
                playlist_episode_offset = ?,
                last_played_episode = ?,
                bangumi_subject_id = ?
            WHERE slug = ?
            """,
            (
                record["title"],
                record["subtitle"],
                record["release_info"],
                record["studio"],
                record["synopsis"],
                json.dumps(record["cast"], ensure_ascii=False),
                json.dumps(record["keywords"], ensure_ascii=False),
                record["poster_path"],
                record["still_path"],
                json.dumps(record["sources"], ensure_ascii=False),
                record["playback_url"],
                record["playback_mode"],
                record["local_media_dir"],
                episode_count,
                record["episode_root_domain"],
                record["episode_route"],
                record["episode_query_prefix"],
                record["episode_start_number"],
                record["episode_other"],
                record["resource_type"],
                record["playlist_name"],
                json.dumps(record["playlist_episodes"], ensure_ascii=False),
                record["playlist_episode_offset"],
                last_played,
                bangumi_subject_id,
                slug,
            ),
        )
        if bangumi_subject_id != current_subject_id:
            connection.execute(
                "DELETE FROM bangumi_subject_state WHERE slug = ?",
                (slug,),
            )
        connection.commit()
    load_catalog.cache_clear()


def delete_anime(slug: str) -> bool:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "DELETE FROM episode_playback_progress WHERE slug = ?",
            (slug,),
        )
        connection.execute(
            "DELETE FROM anime_playback_activity WHERE slug = ?",
            (slug,),
        )
        connection.execute(
            "DELETE FROM bangumi_subject_state WHERE slug = ?",
            (slug,),
        )
        connection.execute(
            "DELETE FROM device_anime_links WHERE slug = ?",
            (slug,),
        )
        cursor = connection.execute("DELETE FROM anime WHERE slug = ?", (slug,))
        deleted = cursor.rowcount > 0
        connection.commit()
    load_catalog.cache_clear()
    return deleted


def save_playback_url(slug: str, playback_url: str) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "UPDATE anime SET playback_url = ? WHERE slug = ?",
            (playback_url, slug),
        )
        connection.commit()
    load_catalog.cache_clear()


def save_episode_config(
    slug: str,
    episode_count: int,
    episode_root_domain: str,
    episode_route: str,
    episode_query_prefix: str,
    episode_start_number: int,
    episode_other: str,
    playback_mode: str,
    local_media_dir: str,
) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        current_last_played = connection.execute(
            "SELECT last_played_episode FROM anime WHERE slug = ?",
            (slug,),
        ).fetchone()
        last_played = int(current_last_played[0]) if current_last_played else 0
        if episode_count == 0 or last_played > episode_count:
            last_played = 0

        connection.execute(
            """
            UPDATE anime
            SET episode_count = ?,
                episode_root_domain = ?,
                episode_route = ?,
                episode_query_prefix = ?,
                episode_start_number = ?,
                episode_other = ?,
                playback_mode = ?,
                local_media_dir = ?,
                last_played_episode = ?
            WHERE slug = ?
            """,
            (
                episode_count,
                episode_root_domain,
                episode_route,
                episode_query_prefix,
                episode_start_number,
                episode_other,
                playback_mode,
                local_media_dir,
                last_played,
                slug,
            ),
        )
        connection.commit()
    load_catalog.cache_clear()


def record_last_played_episode(slug: str, episode_number: int) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "UPDATE anime SET last_played_episode = ? WHERE slug = ?",
            (episode_number, slug),
        )
        connection.commit()
    load_catalog.cache_clear()


def load_episode_progress(slug: str) -> dict[int, dict[str, float | bool]]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT episode_number, position_seconds, duration_seconds, completed
            FROM episode_playback_progress
            WHERE slug = ?
            """,
            (slug,),
        ).fetchall()

    return {
        int(row["episode_number"]): {
            "position_seconds": float(row["position_seconds"]),
            "duration_seconds": float(row["duration_seconds"]),
            "completed": bool(row["completed"]),
        }
        for row in rows
    }


def latest_progress_episode(slug: str) -> int:
    with sqlite3.connect(DB_PATH) as connection:
        row = connection.execute(
            """
            SELECT episode_number
            FROM episode_playback_progress
            WHERE slug = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (slug,),
        ).fetchone()
    return int(row[0]) if row else 0


def load_playback_activity() -> dict[str, float]:
    with sqlite3.connect(DB_PATH) as connection:
        rows = connection.execute(
            "SELECT slug, qualified_played_at FROM anime_playback_activity"
        ).fetchall()
    return {str(row[0]): float(row[1]) for row in rows}


def record_playback_activity(slug: str) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO anime_playback_activity (slug, qualified_played_at)
            VALUES (?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                qualified_played_at = excluded.qualified_played_at
            """,
            (slug, time.time()),
        )
        connection.commit()


def save_episode_progress(
    slug: str,
    episode_number: int,
    position_seconds: float,
    duration_seconds: float,
    completed: bool,
) -> None:
    position_seconds = max(0.0, position_seconds)
    duration_seconds = max(0.0, duration_seconds)
    if duration_seconds > 0:
        position_seconds = min(position_seconds, duration_seconds)

    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO episode_playback_progress (
                slug,
                episode_number,
                position_seconds,
                duration_seconds,
                completed,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug, episode_number) DO UPDATE SET
                position_seconds = excluded.position_seconds,
                duration_seconds = excluded.duration_seconds,
                completed = excluded.completed,
                updated_at = excluded.updated_at
            """,
            (
                slug,
                episode_number,
                position_seconds,
                duration_seconds,
                1 if completed else 0,
                time.time(),
            ),
        )
        connection.execute(
            "UPDATE anime SET last_played_episode = ? WHERE slug = ?",
            (episode_number, slug),
        )
        connection.commit()
    load_catalog.cache_clear()


def batch_set_episode_completed(
    slug: str,
    episode_numbers: list[int],
    completed: bool,
) -> None:
    """Batch mark local episode numbers as completed or uncompleted."""
    clean_numbers = sorted({int(num) for num in episode_numbers if int(num) > 0})
    if not clean_numbers:
        return
    now = time.time()
    with sqlite3.connect(DB_PATH) as connection:
        if completed:
            connection.executemany(
                """
                INSERT INTO episode_playback_progress (
                    slug, episode_number, position_seconds, duration_seconds, completed, updated_at
                ) VALUES (?, ?, 0, 0, 1, ?)
                ON CONFLICT(slug, episode_number) DO UPDATE SET
                    completed = 1,
                    position_seconds = CASE
                        WHEN episode_playback_progress.duration_seconds > 0
                        THEN episode_playback_progress.duration_seconds
                        ELSE episode_playback_progress.position_seconds
                    END,
                    updated_at = excluded.updated_at
                """,
                [(slug, ep_num, now) for ep_num in clean_numbers],
            )
            connection.execute(
                "UPDATE anime SET last_played_episode = ? WHERE slug = ?",
                (clean_numbers[-1], slug),
            )
        else:
            connection.executemany(
                """
                UPDATE episode_playback_progress
                SET completed = 0, position_seconds = 0, updated_at = ?
                WHERE slug = ? AND episode_number = ?
                """,
                [(now, slug, ep_num) for ep_num in clean_numbers],
            )
        connection.commit()
    load_catalog.cache_clear()


def load_bangumi_settings() -> dict[str, Any]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM bangumi_settings WHERE id = 1"
        ).fetchone()
    if row is None:
        return {
            "access_token": "",
            "username": "",
            "nickname": "",
            "user_agent": "",
            "auto_sync": True,
            "updated_at": 0.0,
        }
    return {
        "access_token": str(row["access_token"] or ""),
        "username": str(row["username"] or ""),
        "nickname": str(row["nickname"] or ""),
        "user_agent": str(row["user_agent"] or ""),
        "auto_sync": bool(row["auto_sync"]),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def save_bangumi_settings(
    *,
    access_token: str,
    username: str,
    nickname: str,
    user_agent: str,
    auto_sync: bool,
) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO bangumi_settings (
                id, access_token, username, nickname, user_agent, auto_sync, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                access_token = excluded.access_token,
                username = excluded.username,
                nickname = excluded.nickname,
                user_agent = excluded.user_agent,
                auto_sync = excluded.auto_sync,
                updated_at = excluded.updated_at
            """,
            (
                access_token.strip(),
                username.strip(),
                nickname.strip(),
                user_agent.strip(),
                1 if auto_sync else 0,
                time.time(),
            ),
        )
        connection.commit()


def clear_bangumi_settings() -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("DELETE FROM bangumi_settings WHERE id = 1")
        connection.commit()


def set_anime_bangumi_subject_id(slug: str, subject_id: int) -> None:
    normalized_id = max(0, int(subject_id))
    with sqlite3.connect(DB_PATH) as connection:
        current = connection.execute(
            "SELECT bangumi_subject_id FROM anime WHERE slug = ?",
            (slug,),
        ).fetchone()
        previous_id = int(current[0] or 0) if current else 0
        connection.execute(
            "UPDATE anime SET bangumi_subject_id = ? WHERE slug = ?",
            (normalized_id, slug),
        )
        if normalized_id != previous_id:
            connection.execute(
                "DELETE FROM bangumi_subject_state WHERE slug = ?",
                (slug,),
            )
        connection.commit()
    load_catalog.cache_clear()


def _row_to_bangumi_state(row: sqlite3.Row) -> dict[str, Any]:
    try:
        episodes = json.loads(row["episodes_json"] or "[]")
        if not isinstance(episodes, list):
            episodes = []
    except json.JSONDecodeError:
        episodes = []
    return {
        "slug": str(row["slug"]),
        "subject_id": int(row["subject_id"] or 0),
        "collection_type": int(row["collection_type"] or 0),
        "ep_status": int(row["ep_status"] or 0),
        "total_episodes": int(row["total_episodes"] or 0),
        "subject_name": str(row["subject_name"] or ""),
        "episodes": episodes,
        "synced_at": float(row["synced_at"] or 0.0),
    }


def load_bangumi_subject_state(slug: str) -> dict[str, Any] | None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM bangumi_subject_state WHERE slug = ?",
            (slug,),
        ).fetchone()
    return _row_to_bangumi_state(row) if row is not None else None


def load_all_bangumi_states() -> dict[str, dict[str, Any]]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT * FROM bangumi_subject_state").fetchall()
    return {str(row["slug"]): _row_to_bangumi_state(row) for row in rows}


def save_bangumi_subject_state(slug: str, state: dict[str, Any]) -> None:
    episodes = state.get("episodes", [])
    if not isinstance(episodes, list):
        episodes = []
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO bangumi_subject_state (
                slug,
                subject_id,
                collection_type,
                ep_status,
                total_episodes,
                subject_name,
                episodes_json,
                synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                subject_id = excluded.subject_id,
                collection_type = excluded.collection_type,
                ep_status = excluded.ep_status,
                total_episodes = excluded.total_episodes,
                subject_name = excluded.subject_name,
                episodes_json = excluded.episodes_json,
                synced_at = excluded.synced_at
            """,
            (
                slug,
                max(0, int(state.get("subject_id", 0) or 0)),
                int(state.get("collection_type", 0) or 0),
                max(0, int(state.get("ep_status", 0) or 0)),
                max(0, int(state.get("total_episodes", 0) or 0)),
                str(state.get("subject_name", "") or ""),
                json.dumps(episodes, ensure_ascii=False),
                float(state.get("synced_at", time.time()) or time.time()),
            ),
        )
        connection.commit()


def delete_bangumi_subject_state(slug: str) -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "DELETE FROM bangumi_subject_state WHERE slug = ?",
            (slug,),
        )
        connection.commit()


def _row_to_device_profile(row: sqlite3.Row, link_count: int = 0) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "synced_at": float(row["synced_at"] or 0.0),
        "created_at": float(row["created_at"] or 0.0),
        "link_count": int(link_count),
    }


def load_device_profiles() -> list[dict[str, Any]]:
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        counts = {
            int(row[0]): int(row[1])
            for row in connection.execute(
                "SELECT device_id, COUNT(*) FROM device_anime_links GROUP BY device_id"
            ).fetchall()
        }
        rows = connection.execute(
            "SELECT id, name, synced_at, created_at FROM device_profiles ORDER BY id ASC"
        ).fetchall()
    return [_row_to_device_profile(row, counts.get(int(row["id"]), 0)) for row in rows]


def get_device_profile(device_id: int) -> dict[str, Any] | None:
    if device_id <= 0:
        return None
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT id, name, synced_at, created_at FROM device_profiles WHERE id = ?",
            (int(device_id),),
        ).fetchone()
        if row is None:
            return None
        count_row = connection.execute(
            "SELECT COUNT(*) FROM device_anime_links WHERE device_id = ?",
            (int(device_id),),
        ).fetchone()
        link_count = int(count_row[0]) if count_row else 0
    return _row_to_device_profile(row, link_count)


def save_device_profile(
    *,
    name: str,
    device_id: int | None = None,
) -> dict[str, Any]:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise ValueError("设备名称不能为空。")
    with sqlite3.connect(DB_PATH) as connection:
        if device_id and int(device_id) > 0:
            cursor = connection.execute(
                "UPDATE device_profiles SET name = ? WHERE id = ?",
                (cleaned_name, int(device_id)),
            )
            if cursor.rowcount == 0:
                raise ValueError("未找到要更新的设备。")
            saved_id = int(device_id)
        else:
            cursor = connection.execute(
                """
                INSERT INTO device_profiles (name, alist_base_url, match_prefixes, synced_at, created_at)
                VALUES (?, '', '', 0, ?)
                ON CONFLICT(name) DO UPDATE SET name = excluded.name
                """,
                (cleaned_name, time.time()),
            )
            row = connection.execute(
                "SELECT id FROM device_profiles WHERE name = ?",
                (cleaned_name,),
            ).fetchone()
            saved_id = int(row[0]) if row else int(cursor.lastrowid or 0)
        connection.commit()
    profile = get_device_profile(saved_id)
    assert profile is not None
    return profile


def delete_device_profile(device_id: int) -> bool:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "DELETE FROM device_anime_links WHERE device_id = ?",
            (int(device_id),),
        )
        cursor = connection.execute(
            "DELETE FROM device_profiles WHERE id = ?",
            (int(device_id),),
        )
        deleted = cursor.rowcount > 0
        connection.commit()
    return deleted


def _row_to_device_link(row: sqlite3.Row) -> dict[str, Any]:
    try:
        episodes = json.loads(row["playlist_episodes_json"] or "[]")
        if not isinstance(episodes, list):
            episodes = []
    except json.JSONDecodeError:
        episodes = []
    return {
        "device_id": int(row["device_id"]),
        "slug": str(row["slug"]),
        "playback_url": str(row["playback_url"] or ""),
        "playback_mode": str(row["playback_mode"] or "online"),
        "local_media_dir": str(row["local_media_dir"] or ""),
        "episode_count": int(row["episode_count"] or 0),
        "episode_root_domain": str(row["episode_root_domain"] or ""),
        "episode_route": str(row["episode_route"] or ""),
        "episode_query_prefix": str(row["episode_query_prefix"] or ""),
        "episode_start_number": int(row["episode_start_number"] or 1),
        "episode_other": str(row["episode_other"] or ""),
        "resource_type": str(row["resource_type"] or "link"),
        "playlist_name": str(row["playlist_name"] or ""),
        "playlist_episodes": episodes,
        "playlist_episode_offset": int(row["playlist_episode_offset"] or 0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def load_device_anime_link(device_id: int, slug: str) -> dict[str, Any] | None:
    if device_id <= 0:
        return None
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM device_anime_links WHERE device_id = ? AND slug = ?",
            (int(device_id), slug),
        ).fetchone()
    return _row_to_device_link(row) if row is not None else None


def load_all_device_anime_links(device_id: int) -> dict[str, dict[str, Any]]:
    if device_id <= 0:
        return {}
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM device_anime_links WHERE device_id = ?",
            (int(device_id),),
        ).fetchall()
    return {str(row["slug"]): _row_to_device_link(row) for row in rows}


def save_device_anime_link(device_id: int, slug: str, record: dict[str, Any]) -> None:
    if device_id <= 0:
        return
    now = time.time()
    episodes = record.get("playlist_episodes", [])
    if not isinstance(episodes, list):
        episodes = []
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO device_anime_links (
                device_id, slug, playback_url, playback_mode, local_media_dir,
                episode_count, episode_root_domain, episode_route, episode_query_prefix,
                episode_start_number, episode_other, resource_type, playlist_name,
                playlist_episodes_json, playlist_episode_offset, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, slug) DO UPDATE SET
                playback_url = excluded.playback_url,
                playback_mode = excluded.playback_mode,
                local_media_dir = excluded.local_media_dir,
                episode_count = excluded.episode_count,
                episode_root_domain = excluded.episode_root_domain,
                episode_route = excluded.episode_route,
                episode_query_prefix = excluded.episode_query_prefix,
                episode_start_number = excluded.episode_start_number,
                episode_other = excluded.episode_other,
                resource_type = excluded.resource_type,
                playlist_name = excluded.playlist_name,
                playlist_episodes_json = excluded.playlist_episodes_json,
                playlist_episode_offset = excluded.playlist_episode_offset,
                updated_at = excluded.updated_at
            """,
            (
                int(device_id),
                slug,
                str(record.get("playback_url", "") or ""),
                str(record.get("playback_mode", "online") or "online"),
                str(record.get("local_media_dir", "") or ""),
                max(0, int(record.get("episode_count", 0) or 0)),
                str(record.get("episode_root_domain", "") or ""),
                str(record.get("episode_route", "") or ""),
                str(record.get("episode_query_prefix", "") or ""),
                int(record.get("episode_start_number", 1) or 1),
                str(record.get("episode_other", "") or ""),
                str(record.get("resource_type", "link") or "link"),
                str(record.get("playlist_name", "") or ""),
                json.dumps(episodes, ensure_ascii=False),
                max(0, int(record.get("playlist_episode_offset", 0) or 0)),
                now,
            ),
        )
        connection.execute(
            "UPDATE device_profiles SET synced_at = ? WHERE id = ?",
            (now, int(device_id)),
        )
        connection.commit()


def sync_all_device_anime_links(device_id: int, records: list[dict[str, Any]]) -> int:
    """Save a full snapshot of all anime links & M3U8 playlists for a device."""
    if device_id <= 0:
        return 0
    now = time.time()
    rows = []
    for record in records:
        slug = str(record.get("slug", "") or "").strip()
        if not slug:
            continue
        episodes = record.get("playlist_episodes", [])
        if not isinstance(episodes, list):
            episodes = []
        rows.append(
            (
                int(device_id),
                slug,
                str(record.get("playback_url", "") or ""),
                str(record.get("playback_mode", "online") or "online"),
                str(record.get("local_media_dir", "") or ""),
                max(0, int(record.get("episode_count", 0) or 0)),
                str(record.get("episode_root_domain", "") or ""),
                str(record.get("episode_route", "") or ""),
                str(record.get("episode_query_prefix", "") or ""),
                int(record.get("episode_start_number", 1) or 1),
                str(record.get("episode_other", "") or ""),
                str(record.get("resource_type", "link") or "link"),
                str(record.get("playlist_name", "") or ""),
                json.dumps(episodes, ensure_ascii=False),
                max(0, int(record.get("playlist_episode_offset", 0) or 0)),
                now,
            )
        )
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            "DELETE FROM device_anime_links WHERE device_id = ?",
            (int(device_id),),
        )
        if rows:
            connection.executemany(
                """
                INSERT INTO device_anime_links (
                    device_id, slug, playback_url, playback_mode, local_media_dir,
                    episode_count, episode_root_domain, episode_route, episode_query_prefix,
                    episode_start_number, episode_other, resource_type, playlist_name,
                    playlist_episodes_json, playlist_episode_offset, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        connection.execute(
            "UPDATE device_profiles SET synced_at = ? WHERE id = ?",
            (now, int(device_id)),
        )
        connection.commit()
    return len(rows)


def export_user_data() -> dict[str, Any]:
    """Export only the catalog metadata for cloud backup."""
    with sqlite3.connect(DB_PATH) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT slug, title, subtitle, release_info, studio, synopsis,
                   cast_json, keywords_json, poster_path, still_path, sources_json
            FROM anime
            ORDER BY title COLLATE NOCASE
            """
        ).fetchall()

    catalog = []
    for row in rows:
        record = dict(row)
        record["cast"] = json.loads(record.pop("cast_json"))
        record["keywords"] = json.loads(record.pop("keywords_json"))
        record["sources"] = json.loads(record.pop("sources_json"))
        catalog.append(record)

    return {
        "format": "anime-vault-backup",
        "version": CATALOG_BACKUP_VERSION,
        "exported_at": time.time(),
        # Older importers ignore the version and reject a non-list anime value.
        "anime": {"metadata": catalog},
    }


def _backup_text(record: dict[str, Any], key: str, default: str = "") -> str:
    value = record.get(key, default)
    return str(value) if value is not None else default


def _validate_catalog_metadata(record: dict[str, Any], position: int) -> None:
    for field in ("slug", "title", "subtitle", "release_info", "studio", "synopsis", "poster_path", "still_path"):
        if not isinstance(record.get(field, ""), str):
            raise ValueError(f"第 {position} 条番剧资料的 {field} 应为文本")
    for field, label in (("cast", "演员"), ("keywords", "关键词")):
        items = record.get(field, [])
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError(f"第 {position} 条番剧资料的{label}格式无效")
    sources = record.get("sources", [])
    if not isinstance(sources, list) or not all(
        isinstance(source, dict)
        and isinstance(source.get("label"), str)
        and isinstance(source.get("url"), str)
        for source in sources
    ):
        raise ValueError(f"第 {position} 条番剧资料的资料来源格式无效")


def import_user_data(payload: dict[str, Any]) -> int:
    """Restore catalog metadata or import a legacy full backup."""
    if not isinstance(payload, dict) or payload.get("format") != "anime-vault-backup":
        raise ValueError("备份文件格式不正确")
    version = payload.get("version", 1)
    if type(version) is not int or version not in (1, CATALOG_BACKUP_VERSION):
        raise ValueError("不支持此备份版本")
    anime_records = payload.get("anime")
    if version == CATALOG_BACKUP_VERSION:
        anime_records = anime_records.get("metadata") if isinstance(anime_records, dict) else None
    if not isinstance(anime_records, list):
        raise ValueError("备份文件缺少有效的番剧资料")

    normalized = []
    seen_slugs: set[str] = set()
    for position, record in enumerate(anime_records, start=1):
        if not isinstance(record, dict):
            raise ValueError("备份中的番剧记录无效")
        if version == CATALOG_BACKUP_VERSION:
            _validate_catalog_metadata(record, position)
        slug = _backup_text(record, "slug").strip()
        title = _backup_text(record, "title").strip()
        if not slug or not title or slug in seen_slugs:
            raise ValueError("备份中的番剧标识无效或重复")
        seen_slugs.add(slug)
        normalized.append(
            (
                slug,
                title,
                _backup_text(record, "subtitle"),
                _backup_text(record, "release_info"),
                _backup_text(record, "studio"),
                _backup_text(record, "synopsis"),
                json.dumps(record.get("cast", []), ensure_ascii=False),
                json.dumps(record.get("keywords", []), ensure_ascii=False),
                _backup_text(record, "poster_path"),
                _backup_text(record, "still_path"),
                json.dumps(record.get("sources", []), ensure_ascii=False),
            )
        )

    with sqlite3.connect(DB_PATH) as connection:
        if version == CATALOG_BACKUP_VERSION:
            connection.executemany(
                """
                INSERT INTO anime (
                    slug, title, subtitle, release_info, studio, synopsis,
                    cast_json, keywords_json, poster_path, still_path, sources_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    title = excluded.title,
                    subtitle = excluded.subtitle,
                    release_info = excluded.release_info,
                    studio = excluded.studio,
                    synopsis = excluded.synopsis,
                    cast_json = excluded.cast_json,
                    keywords_json = excluded.keywords_json,
                    poster_path = excluded.poster_path,
                    still_path = excluded.still_path,
                    sources_json = excluded.sources_json
                """,
                normalized,
            )
        else:
            _restore_legacy_backup(connection, payload, normalized, seen_slugs)
    load_catalog.cache_clear()
    return len(normalized)


def _restore_legacy_backup(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    metadata_rows: list[tuple[Any, ...]],
    seen_slugs: set[str],
) -> None:
    progress_records = payload.get("episode_progress", [])
    activity_records = payload.get("playback_activity", [])
    media_paths = payload.get("media_library_paths", [])
    if not isinstance(progress_records, list):
        raise ValueError("备份文件缺少有效的播放数据")
    if not isinstance(activity_records, list) or not isinstance(media_paths, list):
        raise ValueError("备份文件缺少有效的播放活动或媒体库数据")

    normalized = [
        (
            *metadata,
            _backup_text(record, "playback_url"),
            _backup_text(record, "playback_mode", "online"),
            _backup_text(record, "local_media_dir"),
            max(0, int(record.get("episode_count", 0) or 0)),
            _backup_text(record, "episode_root_domain"),
            _backup_text(record, "episode_route"),
            _backup_text(record, "episode_query_prefix"),
            int(record.get("episode_start_number", 1) or 1),
            _backup_text(record, "episode_other"),
            _backup_text(record, "resource_type", "link"),
            _backup_text(record, "playlist_name"),
            json.dumps(record.get("playlist_episodes", []), ensure_ascii=False),
            max(0, int(record.get("playlist_episode_offset", 0) or 0)),
            max(0, int(record.get("last_played_episode", 0) or 0)),
        )
        for record, metadata in zip(payload["anime"], metadata_rows)
    ]

    connection.execute("DELETE FROM episode_playback_progress")
    connection.execute("DELETE FROM anime_playback_activity")
    connection.execute("DELETE FROM anime")
    connection.executemany(
        """
        INSERT INTO anime (
            slug, title, subtitle, release_info, studio, synopsis,
            cast_json, keywords_json, poster_path, still_path, sources_json,
            playback_url, playback_mode, local_media_dir, episode_count,
            episode_root_domain, episode_route, episode_query_prefix,
            episode_start_number, episode_other, resource_type, playlist_name,
            playlist_episodes_json, playlist_episode_offset, last_played_episode
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        normalized,
    )
    connection.executemany(
        """
        INSERT INTO episode_playback_progress
          (slug, episode_number, position_seconds, duration_seconds, completed, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                _backup_text(record, "slug"),
                int(record.get("episode_number", 0) or 0),
                max(0.0, float(record.get("position_seconds", 0) or 0)),
                max(0.0, float(record.get("duration_seconds", 0) or 0)),
                1 if record.get("completed") else 0,
                float(record.get("updated_at", time.time()) or time.time()),
            )
            for record in progress_records
            if isinstance(record, dict) and int(record.get("episode_number", 0) or 0) > 0
        ],
    )
    connection.executemany(
        "INSERT INTO anime_playback_activity (slug, qualified_played_at) VALUES (?, ?)",
        [
            (_backup_text(record, "slug"), float(record.get("qualified_played_at", 0) or 0))
            for record in activity_records
            if isinstance(record, dict) and _backup_text(record, "slug") in seen_slugs
        ],
    )
    connection.execute("DELETE FROM media_library_directory")
    connection.executemany(
        "INSERT INTO media_library_directory (path, position) VALUES (?, ?)",
        [(str(path), position) for position, path in enumerate(media_paths) if str(path).strip()],
    )


def _normalize_archive_image_path(raw_path: str, strict: bool = False) -> str | None:
    cleaned = raw_path.strip()
    if not cleaned or _EXTERNAL_URL_RE.match(cleaned):
        return None
    normalized = cleaned.replace("\\", "/").lstrip("/")
    if not normalized or "\x00" in normalized:
        if strict:
            raise ValueError(f"图片路径无效：{raw_path}")
        return None
    posix = PurePosixPath(normalized)
    if (
        posix.is_absolute()
        or not posix.parts
        or any(part in {"", ".", ".."} for part in posix.parts)
        or posix.parts[0] in DISALLOWED_ARCHIVE_TOP_DIRS
        or posix.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES
    ):
        if strict:
            raise ValueError(f"图片路径不安全或格式不受支持：{raw_path}")
        return None
    return posix.as_posix()


def _resolve_archive_disk_path(arcname: str, root_dir: Path) -> Path:
    resolved_root = root_dir.resolve()
    target = (resolved_root / arcname).resolve()
    if not target.is_relative_to(resolved_root):
        raise ValueError(f"图片路径超出允许目录：{arcname}")
    return target


def _find_archive_manifest(zf: zipfile.ZipFile) -> tuple[zipfile.ZipInfo, str]:
    entries = {
        info.filename.replace("\\", "/"): info
        for info in zf.infolist()
        if not info.is_dir() and not info.filename.replace("\\", "/").startswith("__MACOSX/")
    }
    if CATALOG_ARCHIVE_MANIFEST in entries:
        return entries[CATALOG_ARCHIVE_MANIFEST], ""

    top_dirs = {
        name.split("/", 1)[0]
        for name in entries
        if "/" in name
    }
    if len(top_dirs) == 1 and all("/" in name for name in entries):
        prefix = f"{next(iter(top_dirs))}/"
        candidate = f"{prefix}{CATALOG_ARCHIVE_MANIFEST}"
        if candidate in entries:
            return entries[candidate], prefix

    raise ValueError("压缩包中缺少 catalog.json，请确认这是通过“导出资料”生成的压缩包。")


def _read_zip_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    max_bytes: int,
    label: str,
) -> bytes:
    if stat.S_ISLNK(info.external_attr >> 16):
        raise ValueError(f"压缩包中包含不支持的符号链接：{info.filename}")
    if info.file_size > max_bytes:
        raise ValueError(f"{label}体积过大（超过 {max_bytes // (1024 * 1024)} MiB 限制）")
    try:
        with zf.open(info, "r") as stream:
            data = stream.read(max_bytes + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError(f"读取压缩包内容失败（{info.filename}）：{exc}") from exc
    if len(data) > max_bytes:
        raise ValueError(f"{label}体积过大（超过 {max_bytes // (1024 * 1024)} MiB 限制）")
    return data


def export_catalog_archive(base_dir: Path | None = None) -> tuple[bytes, int, int]:
    """Export catalog metadata and referenced local images as a ZIP archive."""
    root_dir = (base_dir or BASE_DIR).resolve()
    payload = export_user_data()
    catalog = payload["anime"]["metadata"]
    manifest_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    buffer = io.BytesIO()
    seen_arcnames: set[str] = set()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(CATALOG_ARCHIVE_MANIFEST, manifest_bytes)
        for record in catalog:
            for field in ("poster_path", "still_path"):
                arcname = _normalize_archive_image_path(str(record.get(field, "") or ""))
                if not arcname or arcname in seen_arcnames:
                    continue
                disk_path = _resolve_archive_disk_path(arcname, root_dir)
                if not disk_path.is_file():
                    continue
                zf.write(disk_path, arcname=arcname)
                seen_arcnames.add(arcname)

    return buffer.getvalue(), len(catalog), len(seen_arcnames)


def import_catalog_archive(
    archive_bytes: bytes,
    base_dir: Path | None = None,
) -> tuple[int, int]:
    """Import catalog metadata and referenced images from a ZIP archive."""
    if not archive_bytes:
        raise ValueError("压缩包为空，请选择有效的 .zip 番剧资料压缩包")
    root_dir = (base_dir or BASE_DIR).resolve()

    try:
        zf_context = zipfile.ZipFile(io.BytesIO(archive_bytes), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("压缩包格式无效，请选择通过“导出资料”生成的 .zip 文件") from exc

    with zf_context as zf:
        manifest_info, prefix = _find_archive_manifest(zf)
        manifest_raw = _read_zip_member(
            zf, manifest_info, MAX_ARCHIVE_MANIFEST_BYTES, "catalog.json"
        )
        try:
            payload = json.loads(manifest_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("压缩包中的 catalog.json 无法解析，请检查文件是否损坏") from exc

        if (
            not isinstance(payload, dict)
            or payload.get("format") != "anime-vault-backup"
            or type(payload.get("version")) is not int
            or payload.get("version") != CATALOG_BACKUP_VERSION
            or not isinstance(payload.get("anime"), dict)
            or not isinstance(payload["anime"].get("metadata"), list)
        ):
            raise ValueError("请选择通过首页“导出资料”下载的番剧资料压缩包")

        records = payload["anime"]["metadata"]
        seen_slugs: set[str] = set()
        for position, record in enumerate(records, start=1):
            if not isinstance(record, dict):
                raise ValueError("压缩包中的番剧记录无效")
            _validate_catalog_metadata(record, position)
            slug = _backup_text(record, "slug").strip()
            title = _backup_text(record, "title").strip()
            if not slug or not title or slug in seen_slugs:
                raise ValueError("压缩包中的番剧标识无效或重复")
            seen_slugs.add(slug)

        entries_by_relpath: dict[str, zipfile.ZipInfo] = {}
        for info in zf.infolist():
            if info.is_dir():
                continue
            member_name = info.filename.replace("\\", "/")
            if member_name.startswith("__MACOSX/"):
                continue
            if prefix and member_name.startswith(prefix):
                member_name = member_name[len(prefix):]
            entries_by_relpath[member_name] = info

        images_to_write: list[tuple[Path, bytes]] = []
        seen_arcnames: set[str] = set()
        total_bytes = len(manifest_raw)

        for record in records:
            for field in ("poster_path", "still_path"):
                raw_path = _backup_text(record, field)
                if not raw_path.strip() or _EXTERNAL_URL_RE.match(raw_path.strip()):
                    continue
                candidate_key = raw_path.strip().replace("\\", "/").lstrip("/")
                info = entries_by_relpath.get(candidate_key)
                if info is None:
                    # Only reject path traversal if the path itself tries to escape;
                    # missing image files are allowed when metadata references an unbundled path.
                    if ".." in PurePosixPath(candidate_key).parts or "\x00" in candidate_key:
                        raise ValueError(f"图片路径不安全：{raw_path}")
                    continue

                arcname = _normalize_archive_image_path(raw_path, strict=True)
                assert arcname is not None
                if arcname in seen_arcnames:
                    continue
                disk_path = _resolve_archive_disk_path(arcname, root_dir)
                image_bytes = _read_zip_member(
                    zf, info, MAX_ARCHIVE_IMAGE_BYTES, f"图片 {arcname}"
                )
                total_bytes += len(image_bytes)
                if total_bytes > MAX_ARCHIVE_TOTAL_BYTES:
                    raise ValueError(
                        f"压缩包解压总大小超过 {MAX_ARCHIVE_TOTAL_BYTES // (1024 * 1024)} MiB 限制"
                    )
                images_to_write.append((disk_path, image_bytes))
                seen_arcnames.add(arcname)

    anime_count = import_user_data(payload)
    for disk_path, image_bytes in images_to_write:
        disk_path.parent.mkdir(parents=True, exist_ok=True)
        disk_path.write_bytes(image_bytes)

    return anime_count, len(images_to_write)
