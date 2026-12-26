from __future__ import annotations

import http.client
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from anime_vault.repository import (
    create_anime,
    ensure_database,
    get_anime,
    load_catalog,
    load_playback_activity,
    save_access_password,
    save_media_library_paths,
)
from anime_vault.server import create_server


def _anime_record(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "slug": "test-anime",
        "title": "测试番剧",
        "subtitle": "",
        "release_info": "",
        "studio": "",
        "synopsis": "",
        "cast": [],
        "keywords": [],
        "poster_path": "",
        "still_path": "",
        "sources": [],
        "playback_url": "",
        "playback_mode": "online",
        "local_media_dir": "",
        "episode_count": 3,
        "episode_root_domain": "https://video.example.test",
        "episode_route": "/watch",
        "episode_query_prefix": "?ep=",
        "episode_start_number": 1,
        "playlist_episode_offset": 0,
        "episode_other": "",
        "resource_type": "link",
        "playlist_name": "",
        "playlist_episodes": [],
        "last_played_episode": 0,
    }
    record.update(overrides)
    return record


class AnimekoTrackingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "anime.db"
        self.db_patch = patch("anime_vault.repository.DB_PATH", self.db_path)
        self.db_patch.start()
        ensure_database()
        self.server = create_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        load_catalog.cache_clear()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=5
        )
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
        connection.close()
        return response.status, resp_headers, body

    def test_online_animeko_detail_routes_through_tracking_redirect_and_ignores_head(self) -> None:
        create_anime(_anime_record(slug="online-link-anime", title="在线番剧"))

        status, _, body = self._request("GET", "/animeko/anime/online-link-anime")
        self.assertEqual(status, 200)
        html_text = body.decode("utf-8")
        self.assertIn("/animeko/episode/online-link-anime/2", html_text)
        self.assertNotIn("https://video.example.test/watch?ep=2", html_text)

        # HEAD probes must redirect without recording playback.
        status, headers, head_body = self._request("HEAD", "/animeko/episode/online-link-anime/2")
        self.assertEqual(status, 302)
        self.assertEqual(headers["location"], "https://video.example.test/watch?ep=2")
        self.assertEqual(head_body, b"")
        self.assertEqual(get_anime("online-link-anime")["last_played_episode"], 0)
        self.assertNotIn("online-link-anime", load_playback_activity())

        # GET records both last_played_episode and playback_activity before redirecting.
        status, headers, _ = self._request("GET", "/animeko/episode/online-link-anime/2")
        self.assertEqual(status, 302)
        self.assertEqual(headers["location"], "https://video.example.test/watch?ep=2")
        self.assertEqual(get_anime("online-link-anime")["last_played_episode"], 2)
        self.assertIn("online-link-anime", load_playback_activity())

    def test_animeko_episode_respects_api_token_when_password_configured(self) -> None:
        save_access_password("secret-pass")
        create_anime(
            _anime_record(
                slug="protected-anime",
                title="受保护番剧",
                resource_type="playlist",
                episode_count=1,
                playlist_episodes=[
                    {"title": "第01集", "url": "https://cdn.example.test/01.m3u8"}
                ],
            )
        )

        with patch.dict(os.environ, {"ANIMEKO_API_TOKEN": "tok-abc"}):
            status, _, _ = self._request("GET", "/animeko/episode/protected-anime/1")
            self.assertEqual(status, 401)
            self.assertEqual(get_anime("protected-anime")["last_played_episode"], 0)

            status, _, body = self._request("GET", "/animeko/anime/protected-anime?token=tok-abc")
            self.assertEqual(status, 200)
            self.assertIn("/animeko/episode/protected-anime/1?token=tok-abc", body.decode("utf-8"))

            status, headers, _ = self._request(
                "GET", "/animeko/episode/protected-anime/1?token=tok-abc"
            )
            self.assertEqual(status, 302)
            self.assertEqual(headers["location"], "https://cdn.example.test/01.m3u8")
            self.assertEqual(get_anime("protected-anime")["last_played_episode"], 1)

    def test_local_streaming_ignores_head_and_tiny_range_probes_but_records_real_stream(self) -> None:
        media_root = Path(self.temp_dir.name) / "media"
        anime_dir = media_root / "local-show"
        anime_dir.mkdir(parents=True)
        ep1 = anime_dir / "01.mp4"
        ep2 = anime_dir / "02.mp4"
        ep1.write_bytes(b"A" * 120_000)
        ep2.write_bytes(b"B" * 120_000)
        save_media_library_paths([str(media_root)])

        create_anime(
            _anime_record(
                slug="local-show",
                title="本地番剧",
                playback_mode="local",
                local_media_dir=str(anime_dir),
                episode_count=2,
            )
        )

        status, _, body = self._request("GET", "/animeko/anime/local-show")
        self.assertEqual(status, 200)
        self.assertIn("/animeko/episode/local-show/1", body.decode("utf-8"))

        # HEAD must not record playback.
        status, _, _ = self._request("HEAD", "/animeko/episode/local-show/1")
        self.assertEqual(status, 200)
        self.assertEqual(get_anime("local-show")["last_played_episode"], 0)
        self.assertNotIn("local-show", load_playback_activity())

        # Tiny range probes (e.g. bytes=0-1 or tail moov checks <= 64 KiB) must not record.
        status, _, chunk = self._request(
            "GET",
            "/animeko/episode/local-show/1",
            headers={"Range": "bytes=0-1"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(chunk, b"AA")
        self.assertEqual(get_anime("local-show")["last_played_episode"], 0)

        status, _, tail_chunk = self._request(
            "GET",
            "/anime/local-show/local-episode/1",
            headers={"Range": "bytes=110000-119999"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(tail_chunk), 10_000)
        self.assertEqual(get_anime("local-show")["last_played_episode"], 0)

        # Open-ended stream beyond probe threshold records both episode and activity via /animeko/episode.
        status, _, streamed = self._request(
            "GET",
            "/animeko/episode/local-show/2",
            headers={"Range": "bytes=0-"},
        )
        self.assertEqual(status, 206)
        self.assertEqual(len(streamed), 120_000)
        self.assertEqual(get_anime("local-show")["last_played_episode"], 2)
        self.assertIn("local-show", load_playback_activity())

        # Direct /local-episode/ full GET also updates last_played_episode.
        status, _, ep1_streamed = self._request("GET", "/anime/local-show/local-episode/1")
        self.assertEqual(status, 200)
        self.assertEqual(len(ep1_streamed), 120_000)
        self.assertEqual(get_anime("local-show")["last_played_episode"], 1)


if __name__ == "__main__":
    unittest.main()
