from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from anime_vault.bangumi import (
    BANGUMI_TOKEN_URL,
    BangumiClient,
    BangumiError,
    find_episode_by_number,
    find_episodes_up_to,
    parse_subject_id,
    pull_subject_state,
    watched_episode_numbers,
)
from anime_vault.repository import (
    create_anime,
    ensure_database,
    get_anime,
    load_bangumi_settings,
    load_bangumi_subject_state,
    load_catalog,
    save_access_password,
    save_bangumi_settings,
    save_media_library_paths,
)
from anime_vault.server import create_server


def _anime_record(**overrides: object) -> dict[str, object]:
    record: dict[str, object] = {
        "slug": "bgm-test",
        "title": "芙莉莲测试",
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
        "bangumi_subject_id": 0,
    }
    record.update(overrides)
    return record


class FakeBangumiClient:
    def __init__(self) -> None:
        self.collection_type = 0
        self.subject_name = "葬送的芙莉莲"
        self.episodes = [
            {"id": 1001, "sort": 1.0, "ep": 1.0, "name": "Ep 1", "name_cn": "冒险的结束", "status": 2},
            {"id": 1002, "sort": 2.0, "ep": 2.0, "name": "Ep 2", "name_cn": "没必要是魔法", "status": 0},
            {"id": 1003, "sort": 3.0, "ep": 3.0, "name": "Ep 3", "name_cn": "杀人魔法", "status": 0},
        ]
        self.calls: list[tuple] = []

    def get_me(self) -> dict[str, object]:
        self.calls.append(("get_me",))
        return {"id": 42, "username": "demo_user", "nickname": "演示用户"}

    def search_anime(self, keyword: str, limit: int = 8) -> list[dict[str, object]]:
        self.calls.append(("search_anime", keyword, limit))
        return [
            {
                "id": 400602,
                "name": "葬送のフリーレン",
                "name_cn": "葬送的芙莉莲",
                "date": "2023-09-29",
                "eps": 28,
                "image": "",
                "url": "https://bgm.tv/subject/400602",
            }
        ]

    def get_subject(self, subject_id: int) -> dict[str, object]:
        self.calls.append(("get_subject", subject_id))
        return {"id": subject_id, "name": "Frieren", "name_cn": self.subject_name, "eps": 3}

    def get_user_collection(self, username: str, subject_id: int) -> dict[str, object] | None:
        self.calls.append(("get_user_collection", username, subject_id))
        if self.collection_type == 0:
            return None
        return {
            "subject_id": subject_id,
            "type": self.collection_type,
            "ep_status": sum(1 for ep in self.episodes if ep["status"] == 2),
            "subject": {"name": "Frieren", "name_cn": self.subject_name, "eps": 3},
        }

    def set_collection_status(self, subject_id: int, collection_type: int) -> None:
        self.calls.append(("set_collection_status", subject_id, collection_type))
        self.collection_type = collection_type

    def get_user_episodes(self, subject_id: int, limit: int = 100) -> tuple[list[dict[str, object]], int]:
        self.calls.append(("get_user_episodes", subject_id))
        return [dict(ep) for ep in self.episodes], len(self.episodes)

    def set_episode_status(self, episode_id: int, status: int) -> None:
        self.calls.append(("set_episode_status", episode_id, status))
        for ep in self.episodes:
            if ep["id"] == episode_id:
                ep["status"] = status

    def batch_set_episode_status(self, subject_id: int, episode_ids: list[int], status: int) -> None:
        self.calls.append(("batch_set_episode_status", subject_id, list(episode_ids), status))
        target_set = set(episode_ids)
        for ep in self.episodes:
            if ep["id"] in target_set:
                ep["status"] = status


class BangumiHelperTests(unittest.TestCase):
    def test_parse_subject_id(self) -> None:
        self.assertEqual(parse_subject_id(""), 0)
        self.assertEqual(parse_subject_id(None), 0)
        self.assertEqual(parse_subject_id("400602"), 400602)
        self.assertEqual(parse_subject_id("https://bgm.tv/subject/400602"), 400602)
        self.assertEqual(parse_subject_id("https://bangumi.tv/subject/12345/ep"), 12345)
        self.assertEqual(parse_subject_id("https://chii.in/subject/987"), 987)
        with self.assertRaises(ValueError):
            parse_subject_id("not-an-id")
        with self.assertRaises(ValueError):
            parse_subject_id(-5)

    def test_episode_matching_helpers(self) -> None:
        episodes = [
            {"id": 1, "sort": 1.0, "ep": 1.0, "status": 2},
            {"id": 2, "sort": 2.0, "ep": 2.0, "status": 2},
            {"id": 3, "sort": 3.0, "ep": 3.0, "status": 0},
        ]
        self.assertEqual(find_episode_by_number(episodes, 2)["id"], 2)
        self.assertIsNone(find_episode_by_number(episodes, 9))
        self.assertEqual([ep["id"] for ep in find_episodes_up_to(episodes, 2)], [1, 2])
        self.assertEqual(watched_episode_numbers(episodes), {1, 2})

    def test_client_sends_custom_user_agent_and_bearer_token(self) -> None:
        client = BangumiClient("secret-token-123", user_agent="tester/Anime-Vault/1.0")
        captured: dict[str, object] = {}

        class DummyResp:
            def __enter__(self) -> "DummyResp":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def read(self) -> bytes:
                return json.dumps({"username": "u1", "nickname": "n1"}).encode("utf-8")

        def fake_urlopen(req, timeout=12.0):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["ua"] = req.get_header("User-agent")
            return DummyResp()

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            me = client.get_me()

        self.assertEqual(me["username"], "u1")
        self.assertEqual(captured["url"], "https://api.bgm.tv/v0/me")
        self.assertEqual(captured["auth"], "Bearer secret-token-123")
        self.assertEqual(captured["ua"], "tester/Anime-Vault/1.0")

    def test_pull_subject_state_handles_uncollected_subject(self) -> None:
        fake = FakeBangumiClient()
        state = pull_subject_state(fake, "demo_user", 400602)
        self.assertEqual(state["collection_type"], 0)
        self.assertEqual(state["subject_name"], "葬送的芙莉莲")
        self.assertEqual(state["ep_status"], 1)
        self.assertEqual(state["total_episodes"], 3)


class BangumiRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "anime.db"
        self.db_patch = patch("anime_vault.repository.DB_PATH", self.db_path)
        self.db_patch.start()
        ensure_database()
        self.fake_client = FakeBangumiClient()
        self.client_patch = patch(
            "anime_vault.server.BangumiClient",
            side_effect=lambda *args, **kwargs: self.fake_client,
        )
        self.client_patch.start()
        self.server = create_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        load_catalog.cache_clear()
        self.client_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def _post_json(self, path: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
        status, data = self._request(
            "POST",
            path,
            body=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return status, json.loads(data.decode("utf-8"))

    def test_settings_bind_sync_status_episode_and_render(self) -> None:
        create_anime(_anime_record(slug="frieren", title="葬送的芙莉莲"))

        # Homepage exposes Bangumi settings panel & official token page link.
        status, html_bytes = self._request("GET", "/")
        self.assertEqual(status, 200)
        home_html = html_bytes.decode("utf-8")
        self.assertIn("data-bangumi-settings-panel", home_html)
        self.assertIn(BANGUMI_TOKEN_URL, home_html)

        # Save & verify token; GET never returns raw token.
        status, saved = self._post_json(
            "/api/bangumi/settings",
            {"access_token": "tok_super_secret_9999", "auto_sync": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(saved["username"], "demo_user")
        status, raw_settings = self._request("GET", "/api/bangumi/settings")
        self.assertEqual(status, 200)
        settings_json = json.loads(raw_settings.decode("utf-8"))
        self.assertTrue(settings_json["configured"])
        self.assertNotIn("tok_super_secret_9999", raw_settings.decode("utf-8"))

        # Search endpoint returns anime results.
        from urllib.parse import quote

        status, search_raw = self._request("GET", f"/api/bangumi/search?q={quote('芙莉莲')}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(search_raw.decode("utf-8"))["results"][0]["id"], 400602)

        # Bind by full Bangumi URL.
        status, bind_res = self._post_json(
            "/anime/frieren/bangumi/bind",
            {"subject_id": "https://bgm.tv/subject/400602"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(bind_res["subject_id"], 400602)
        self.assertEqual(bind_res["state"]["watched_episodes"], [1])
        self.assertEqual(get_anime("frieren")["bangumi_subject_id"], 400602)

        # Detail page renders Bangumi panel and watched badge for ep 1.
        status, detail_bytes = self._request("GET", "/anime/frieren")
        self.assertEqual(status, 200)
        detail_html = detail_bytes.decode("utf-8")
        self.assertIn("葬送的芙莉莲", detail_html)
        self.assertIn("data-bgm-watched-badge", detail_html)

        # Marking episode 2 on an uncollected subject auto-sets collection_type=3 (在看).
        status, ep_res = self._post_json(
            "/anime/frieren/bangumi/episode",
            {"episode_number": 2, "status": 2, "mode": "single"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(ep_res["state"]["collection_type"], 3)
        self.assertEqual(ep_res["state"]["watched_episodes"], [1, 2])
        self.assertEqual(get_anime("frieren")["last_played_episode"], 2)

        # Homepage card shows progress pill.
        status, home_after = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("在看 2/3", home_after.decode("utf-8"))

        # Batch mark up to episode 3.
        status, batch_res = self._post_json(
            "/anime/frieren/bangumi/episode",
            {"episode_number": 3, "status": 2, "mode": "upto"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(batch_res["state"]["watched_episodes"], [1, 2, 3])

        # Change status to 看过 (2).
        status, status_res = self._post_json("/anime/frieren/bangumi/status", {"type": 2})
        self.assertEqual(status, 200)
        self.assertEqual(status_res["state"]["collection_type"], 2)

        # Sync-all updates cached state.
        status, sync_all = self._post_json("/api/bangumi/sync-all", {})
        self.assertEqual(status, 200)
        self.assertEqual(sync_all["synced"], 1)
        self.assertEqual(sync_all["failed"], 0)
        self.assertEqual(load_bangumi_subject_state("frieren")["ep_status"], 3)

        # Clear removes token while keeping binding.
        status, cleared = self._post_json("/api/bangumi/settings/clear", {})
        self.assertEqual(status, 200)
        self.assertFalse(cleared["configured"])
        self.assertEqual(load_bangumi_settings()["access_token"], "")
        self.assertEqual(get_anime("frieren")["bangumi_subject_id"], 400602)

    def test_local_playback_completion_triggers_bangumi_auto_push(self) -> None:
        media_root = Path(self.temp_dir.name) / "media"
        anime_dir = media_root / "auto-push"
        anime_dir.mkdir(parents=True)
        (anime_dir / "01.mp4").write_bytes(b"0" * 100)
        (anime_dir / "02.mp4").write_bytes(b"0" * 100)
        save_media_library_paths([str(media_root)])
        save_bangumi_settings(
            access_token="tok-auto",
            username="demo_user",
            nickname="演示用户",
            user_agent="",
            auto_sync=True,
        )
        create_anime(
            _anime_record(
                slug="auto-push",
                title="自动同步测试",
                playback_mode="local",
                local_media_dir=str(anime_dir),
                episode_count=2,
                bangumi_subject_id=400602,
            )
        )

        pushed = threading.Event()
        from anime_vault import repository as repo_module

        real_save_state = repo_module.save_bangumi_subject_state

        def tracked_save(slug: str, state: dict[str, object]) -> None:
            real_save_state(slug, state)
            if slug == "auto-push":
                pushed.set()

        with patch("anime_vault.server.save_bangumi_subject_state", side_effect=tracked_save):
            status, _ = self._request(
                "POST",
                "/anime/auto-push/episodes/progress",
                body=b"episode_number=2&position_seconds=1400&duration_seconds=1400&watched_seconds=700&completed=1",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual(status, 204)
            self.assertTrue(pushed.wait(timeout=3), "Bangumi auto-push worker did not finish")
        self.assertEqual(load_bangumi_subject_state("auto-push")["ep_status"], 2)
        self.assertIn(("set_episode_status", 1002, 2), self.fake_client.calls)

    def test_batch_mark_selected_range_all_and_local(self) -> None:
        media_root = Path(self.temp_dir.name) / "media-batch"
        anime_dir = media_root / "batch-show"
        anime_dir.mkdir(parents=True)
        for idx in range(1, 4):
            (anime_dir / f"0{idx}.mp4").write_bytes(b"0" * 64)
        save_media_library_paths([str(media_root)])
        save_bangumi_settings(
            access_token="tok-batch",
            username="demo_user",
            nickname="演示用户",
            user_agent="",
            auto_sync=True,
        )
        create_anime(
            _anime_record(
                slug="batch-show",
                title="批量测试番剧",
                playback_mode="local",
                local_media_dir=str(anime_dir),
                episode_count=3,
                bangumi_subject_id=400602,
            )
        )

        # Detail page renders batch mode toggle and toolbar.
        status, detail_bytes = self._request("GET", "/anime/batch-show")
        self.assertEqual(status, 200)
        detail_html = detail_bytes.decode("utf-8")
        self.assertIn("data-batch-mode-toggle", detail_html)
        self.assertIn("data-batch-toolbar", detail_html)
        self.assertIn("data-bangumi-mark-all", detail_html)
        self.assertIn("data-bangumi-mark-range", detail_html)

        # Selected mode marks arbitrary episodes [2, 3].
        status, sel_res = self._post_json(
            "/anime/batch-show/bangumi/episode",
            {"mode": "selected", "episode_numbers": [2, 3], "status": 2},
        )
        self.assertEqual(status, 200)
        self.assertEqual(sel_res["updated_count"], 2)
        self.assertEqual(sel_res["state"]["watched_episodes"], [1, 2, 3])
        # All main episodes watched promotes collection status to 看过 (2).
        self.assertEqual(sel_res["state"]["collection_type"], 2)

        # Range mode unmarks episodes 2~3 back to unwatched (status=0).
        status, range_unmark = self._post_json(
            "/anime/batch-show/bangumi/episode",
            {"mode": "range", "start_episode": 3, "end_episode": 2, "status": 0},
        )
        self.assertEqual(status, 200)
        self.assertEqual(range_unmark["updated_count"], 2)
        self.assertEqual(range_unmark["state"]["watched_episodes"], [1])

        # All mode marks every episode watched.
        status, all_res = self._post_json(
            "/anime/batch-show/bangumi/episode",
            {"mode": "all", "status": 2},
        )
        self.assertEqual(status, 200)
        self.assertEqual(all_res["updated_count"], 3)
        self.assertEqual(all_res["state"]["watched_episodes"], [1, 2, 3])

        # Local batch-watched endpoint marks completed and uncompleted cleanly.
        status, local_res = self._post_json(
            "/anime/batch-show/episodes/batch-watched",
            {"episode_numbers": [1, 3], "completed": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(local_res["episode_numbers"], [1, 3])
        self.assertEqual(get_anime("batch-show")["last_played_episode"], 3)

        status, local_unmark = self._post_json(
            "/anime/batch-show/episodes/batch-watched",
            {"episode_numbers": [1], "completed": False},
        )
        self.assertEqual(status, 200)
        from anime_vault.repository import load_episode_progress

        prog = load_episode_progress("batch-show")
        self.assertFalse(prog[1]["completed"])
        self.assertTrue(prog[3]["completed"])

    def test_episode_card_progress_bar_states(self) -> None:
        create_anime(
            _anime_record(
                slug="online-bar",
                title="进度条测试",
                episode_count=4,
                last_played_episode=3,
            )
        )
        status, html_bytes = self._request("GET", "/anime/online-bar")
        self.assertEqual(status, 200)
        page = html_bytes.decode("utf-8")
        # Episodes 1 and 2 are before last_played (3) -> fully dark watched.
        self.assertIn('episode-card episode-card--watched" style="--ep-progress: 100%;"', page)
        self.assertIn('episode-card episode-card--active episode-card--unwatched" style="--ep-progress: 0%;"', page)
        self.assertEqual(page.count("--ep-progress: 100%;"), 2)

        # Local partial playback renders left-dim / right-bright in-progress state.
        media_root = Path(self.temp_dir.name) / "media-bar"
        anime_dir = media_root / "bar-local"
        anime_dir.mkdir(parents=True)
        (anime_dir / "01.mp4").write_bytes(b"0" * 64)
        (anime_dir / "02.mp4").write_bytes(b"0" * 64)
        save_media_library_paths([str(media_root)])
        create_anime(
            _anime_record(
                slug="bar-local",
                title="本地进度条测试",
                playback_mode="local",
                local_media_dir=str(anime_dir),
                episode_count=2,
            )
        )
        from anime_vault.repository import save_episode_progress

        save_episode_progress("bar-local", 1, position_seconds=300, duration_seconds=600, completed=False)
        status, local_bytes = self._request("GET", "/anime/bar-local")
        self.assertEqual(status, 200)
        local_html = local_bytes.decode("utf-8")
        self.assertIn('episode-card--in-progress" style="--ep-progress: 50%;"', local_html)

        # Playlist (M3U8) mode also saves/renders per-episode progress bar in SQLite.
        create_anime(
            _anime_record(
                slug="bar-playlist",
                title="播放列表进度测试",
                resource_type="playlist",
                episode_count=2,
                playlist_episodes=[
                    {"title": "第1集", "url": "https://cdn.example.test/01.mp4"},
                    {"title": "第2集", "url": "https://cdn.example.test/02.mp4"},
                ],
            )
        )
        status, _ = self._request(
            "POST",
            "/anime/bar-playlist/episodes/progress",
            body=b"episode_number=2&position_seconds=480&duration_seconds=1200&watched_seconds=120&completed=0",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 204)
        status, pl_detail = self._request("GET", "/anime/bar-playlist")
        self.assertEqual(status, 200)
        pl_html = pl_detail.decode("utf-8")
        self.assertIn('episode-card--in-progress" style="--ep-progress: 40%;"', pl_html)
        self.assertIn("看到 08:00", pl_html)
        self.assertIn("data-local-batch-url=", pl_html)
        status, pl_player = self._request("GET", "/anime/bar-playlist/episode/2")
        self.assertEqual(status, 200)
        player_html = pl_player.decode("utf-8")
        self.assertIn('data-progress-url="/anime/bar-playlist/episodes/progress"', player_html)
        self.assertIn('data-resume-position="480.000"', player_html)
        self.assertIn('data-resume-duration="1200.000"', player_html)

    def test_progress_at_85_percent_auto_completes_and_pushes_once(self) -> None:
        save_bangumi_settings(
            access_token="tok-85",
            username="demo_user",
            nickname="演示用户",
            user_agent="",
            auto_sync=True,
        )
        create_anime(
            _anime_record(
                slug="auto-85",
                title="85自动标记测试",
                resource_type="playlist",
                episode_count=2,
                playlist_episodes=[
                    {"title": "第1集", "url": "https://cdn.example.test/01.mp4"},
                    {"title": "第2集", "url": "https://cdn.example.test/02.mp4"},
                ],
                bangumi_subject_id=400602,
            )
        )

        # Below 85%: not completed, no Bangumi push.
        status, _ = self._request(
            "POST",
            "/anime/auto-85/episodes/progress",
            body=b"episode_number=2&position_seconds=840&duration_seconds=1000&watched_seconds=10&completed=0",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 204)
        from anime_vault.repository import load_episode_progress

        self.assertFalse(load_episode_progress("auto-85")[2]["completed"])
        self.assertIsNone(load_bangumi_subject_state("auto-85"))

        # Seeking/playing to 85%: auto-completed and pushed to Bangumi even with completed=0.
        pushed = threading.Event()
        from anime_vault import repository as repo_module

        real_save_state = repo_module.save_bangumi_subject_state

        def tracked_save(slug: str, state: dict[str, object]) -> None:
            real_save_state(slug, state)
            if slug == "auto-85":
                pushed.set()

        with patch("anime_vault.server.save_bangumi_subject_state", side_effect=tracked_save):
            status, _ = self._request(
                "POST",
                "/anime/auto-85/episodes/progress",
                body=b"episode_number=2&position_seconds=850&duration_seconds=1000&watched_seconds=10&completed=0",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual(status, 204)
            self.assertTrue(pushed.wait(timeout=3), "Bangumi 85% auto-push did not finish")

        prog = load_episode_progress("auto-85")[2]
        self.assertTrue(prog["completed"])
        self.assertEqual(prog["position_seconds"], 850.0)
        self.assertIn(("set_episode_status", 1002, 2), self.fake_client.calls)

        # Repeated 90% update skips duplicate Bangumi API call because cached state says watched.
        calls_before = len([c for c in self.fake_client.calls if c[0] == "set_episode_status"])
        status, _ = self._request(
            "POST",
            "/anime/auto-85/episodes/progress",
            body=b"episode_number=2&position_seconds=900&duration_seconds=1000&watched_seconds=20&completed=1",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 204)
        calls_after = len([c for c in self.fake_client.calls if c[0] == "set_episode_status"])
        self.assertEqual(calls_before, calls_after)

    def test_bangumi_api_requires_unlock_when_password_configured(self) -> None:
        save_access_password("secret-pass")
        status, _ = self._request("GET", "/api/bangumi/settings")
        self.assertEqual(status, 302)


if __name__ == "__main__":
    unittest.main()
