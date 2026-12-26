from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from anime_vault.devices import extract_link_snapshot, merge_device_links
from anime_vault.repository import create_anime, ensure_database, get_anime, load_catalog
from anime_vault.server import create_server


class DeviceSnapshotHelperTests(unittest.TestCase):
    def test_extract_and_merge_preserves_metadata(self) -> None:
        base = {
            "slug": "demo",
            "title": "原标题",
            "poster_path": "poster/a.png",
            "last_played_episode": 5,
            "playback_url": "https://a.example/watch",
            "resource_type": "playlist",
            "playlist_name": "a.m3u8",
            "playlist_episodes": [{"title": "第1集", "url": "https://a.example/1.mp4"}],
        }
        snap = extract_link_snapshot(
            {
                **base,
                "playback_url": "https://b.example/watch",
                "playlist_name": "b.m3u8",
                "playlist_episodes": [{"title": "第1集", "url": "https://b.example/1.mp4"}],
            }
        )
        merged = merge_device_links(base, snap)
        self.assertEqual(merged["title"], "原标题")
        self.assertEqual(merged["last_played_episode"], 5)
        self.assertEqual(merged["playlist_name"], "b.m3u8")
        self.assertEqual(merged["playlist_episodes"][0]["url"], "https://b.example/1.mp4")


class DeviceProfileRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "anime.db"
        self.db_patch = patch("anime_vault.repository.DB_PATH", self.db_path)
        self.db_patch.start()
        ensure_database()
        create_anime(
            {
                "slug": "multi-dev",
                "title": "多设备番剧",
                "subtitle": "",
                "release_info": "",
                "studio": "",
                "synopsis": "",
                "cast": [],
                "keywords": [],
                "poster_path": "",
                "still_path": "",
                "sources": [],
                "playback_url": "https://default.example/show",
                "playback_mode": "online",
                "local_media_dir": "",
                "episode_count": 1,
                "episode_root_domain": "https://default.example",
                "episode_route": "/ep",
                "episode_query_prefix": "?n=",
                "episode_start_number": 1,
                "playlist_episode_offset": 0,
                "episode_other": "",
                "resource_type": "playlist",
                "playlist_name": "default.m3u8",
                "playlist_episodes": [
                    {"title": "第1集", "url": "http://127.0.0.1:5244/d/default/01.mp4"}
                ],
                "last_played_episode": 0,
                "bangumi_subject_id": 0,
            }
        )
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

    def _req(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, resp_headers, data

    def test_add_by_name_sync_isolate_edit_switch_and_animeko(self) -> None:
        # Homepage shows device panel with sync button and NO Alist URL input.
        status, _, home_raw = self._req("GET", "/")
        self.assertEqual(status, 200)
        home_html = home_raw.decode("utf-8")
        self.assertIn("data-device-panel", home_html)
        self.assertIn("data-device-sync", home_html)
        self.assertNotIn("deviceAlistUrl", home_html)

        # Create Device A with name only (auto-snapshots current links/M3U8).
        status, hdr_a, raw_a = self._req(
            "POST",
            "/api/devices",
            body=json.dumps({"name": "家里电脑"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        dev_a = json.loads(raw_a.decode("utf-8"))["device"]
        cookie_a = {"Cookie": f"anime_vault_device={dev_a['id']}"}
        self.assertEqual(dev_a["link_count"], 1)

        # Create Device B with name only.
        status, _, raw_b = self._req(
            "POST",
            "/api/devices",
            body=json.dumps({"name": "手机"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        dev_b = json.loads(raw_b.decode("utf-8"))["device"]
        cookie_b = {"Cookie": f"anime_vault_device={dev_b['id']}"}

        # Edit playback URL and M3U8 while on Device B -> MUST NOT affect Device A or default!
        form_body = urlencode(
            {
                "slug": "multi-dev",
                "title": "多设备番剧（新标题）",
                "resource_type": "url_list",
                "url_list_text": "http://192.168.1.50:5244/d/phone/01.mp4",
                "playback_mode": "online",
            }
        ).encode("utf-8")
        status, _, _ = self._req(
            "POST",
            "/anime/multi-dev/edit",
            body=form_body,
            headers={**cookie_b, "Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 303)

        # Shared metadata updated on main record, while main M3U8 stayed untouched.
        self.assertEqual(get_anime("multi-dev")["title"], "多设备番剧（新标题）")
        self.assertEqual(
            get_anime("multi-dev")["playlist_episodes"][0]["url"],
            "http://127.0.0.1:5244/d/default/01.mp4",
        )

        # Device B plays its own URL; Device A still plays default snapshot URL.
        _, _, player_b = self._req("GET", "/anime/multi-dev/episode/1", headers=cookie_b)
        self.assertIn("http://192.168.1.50:5244/d/phone/01.mp4", player_b.decode("utf-8"))
        _, _, player_a = self._req("GET", "/anime/multi-dev/episode/1", headers=cookie_a)
        self.assertIn("http://127.0.0.1:5244/d/default/01.mp4", player_a.decode("utf-8"))

        # Animeko episode redirects according to ?device=<id>.
        status, ep_b_hdr, _ = self._req("GET", f"/animeko/episode/multi-dev/1?device={dev_b['id']}")
        self.assertEqual(status, 302)
        self.assertEqual(ep_b_hdr["location"], "http://192.168.1.50:5244/d/phone/01.mp4")

        status, ep_a_hdr, _ = self._req("GET", f"/animeko/episode/multi-dev/1?device={dev_a['id']}")
        self.assertEqual(status, 302)
        self.assertEqual(ep_a_hdr["location"], "http://127.0.0.1:5244/d/default/01.mp4")

        # Sync button snapshots all anime for Device B and updates synced_count & synced_at.
        status, _, sync_raw = self._req(
            "POST",
            "/api/devices/sync",
            body=json.dumps({"id": dev_b["id"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        sync_data = json.loads(sync_raw.decode("utf-8"))
        self.assertEqual(sync_data["synced_count"], 1)
        self.assertGreater(sync_data["device"]["synced_at"], 0)

        # Delete Device B removes its snapshot too.
        status, _, del_raw = self._req(
            "POST",
            "/api/devices/delete",
            body=json.dumps({"id": dev_b["id"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        remaining = json.loads(del_raw.decode("utf-8"))["devices"]
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["id"], dev_a["id"])


if __name__ == "__main__":
    unittest.main()
