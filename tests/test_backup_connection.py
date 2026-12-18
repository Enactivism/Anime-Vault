"""
备份服务器面板的接口和页面契约测试。

页面上的“测试连接 / 上传备份 / 一键刷新数据”按钮、连接状态徽标和提示区域
由后端模板渲染，前端 static/app.js 通过 data-backup-* 属性绑定行为。
这里保证这些钩子不会被误删，并覆盖本机导出 / 导入接口。
"""
from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from anime_vault.repository import (
    ensure_database,
    get_anime,
    load_catalog,
    load_episode_progress,
    load_media_library_paths,
    load_playback_activity,
)
from anime_vault.server import create_server


class BackupPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self.temp_dir.name)
        self.db_path = self.base_dir / "anime.db"
        self.db_patch = patch("anime_vault.repository.DB_PATH", self.db_path)
        self.base_patch = patch("anime_vault.repository.BASE_DIR", self.base_dir)
        self.db_patch.start()
        self.base_patch.start()
        ensure_database()
        self.server = create_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        load_catalog.cache_clear()
        self.base_patch.stop()
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_address[1], timeout=5
        )
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        result = (response.status, dict(response.getheaders()), payload)
        connection.close()
        return result

    def import_backup(self, payload: dict) -> tuple[int, dict]:
        status, _, body = self.request(
            "POST",
            "/api/backup/import",
            body=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return status, json.loads(body)

    def test_home_page_renders_connection_state_and_test_button(self) -> None:
        status, _, body = self.request("GET", "/")
        page = body.decode("utf-8")

        self.assertEqual(status, 200)
        # 连接状态徽标：收起面板时也能看到是否连上。
        self.assertIn('data-backup-state', page)
        self.assertIn('data-state="idle"', page)
        # 三个操作按钮和提示区域。
        self.assertIn("data-backup-test", page)
        self.assertIn("data-backup-upload", page)
        self.assertIn("data-backup-refresh", page)
        self.assertIn("data-backup-message", page)
        self.assertIn('aria-live="polite"', page)
        # 测试连接排在数据操作之前，先确认连通性再改数据。
        self.assertLess(page.index("测试连接"), page.index("上传备份"))

    def test_backup_client_script_is_loadable_without_unlocking(self) -> None:
        status, headers, body = self.request("GET", "/static/backup-client.js")

        self.assertEqual(status, 200)
        content_type = next(
            (value for name, value in headers.items() if name.lower() == "content-type"), ""
        )
        self.assertIn("javascript", content_type)
        self.assertIn("AnimeVaultBackup", body.decode("utf-8"))

    def test_home_page_loads_the_backup_client_script(self) -> None:
        _, _, body = self.request("GET", "/")
        page = body.decode("utf-8")

        self.assertIn("/static/backup-client.js", page)
        self.assertLess(
            page.index("backup-client.js"),
            page.index("app.js"),
            "backup-client.js 必须在 app.js 之前加载",
        )

    def test_home_page_has_local_catalog_file_controls(self) -> None:
        status, _, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("data-catalog-export", page)
        self.assertIn("data-catalog-import", page)
        self.assertIn(
            'type="file" data-catalog-file accept=".zip,application/zip,application/x-zip-compressed"',
            page,
        )
        self.assertIn("data-catalog-message", page)

    def test_export_contains_only_catalog_metadata(self) -> None:
        metadata = {
            "slug": "cloud-a",
            "title": "云端番剧 A",
            "subtitle": "副标题",
            "release_info": "2026",
            "studio": "制作公司",
            "synopsis": "番剧简介",
            "cast": ["配音演员"],
            "keywords": ["关键词"],
            "poster_path": "poster/a.jpg",
            "still_path": "Stills/a.jpg",
            "sources": [{"label": "资料来源", "url": "https://example.com/info"}],
        }
        status, result = self.import_backup({
            "format": "anime-vault-backup",
            "version": 1,
            "anime": [{
                **metadata,
                "playback_url": "https://example.com/watch",
                "episode_count": 12,
                "resource_type": "playlist",
                "playlist_episodes": [{"url": "https://example.com/episode-1.m3u8"}],
            }],
            "episode_progress": [{"slug": "cloud-a", "episode_number": 3, "position_seconds": 120.0}],
            "playback_activity": [{"slug": "cloud-a", "qualified_played_at": 1757840000}],
            "media_library_paths": ["/media/anime"],
        })
        self.assertEqual((status, result), (200, {"ok": True, "anime_count": 1}))

        status, _, body = self.request("GET", "/api/backup/export")
        exported = json.loads(body)

        self.assertEqual(status, 200)
        self.assertEqual(set(exported), {"format", "version", "exported_at", "anime"})
        self.assertEqual(exported["format"], "anime-vault-backup")
        self.assertEqual(exported["version"], 2)
        self.assertEqual(exported["anime"], {"metadata": [metadata]})

        self.assertEqual(self.import_backup(exported), (200, {"ok": True, "anime_count": 1}))
        self.assertEqual(get_anime("cloud-a")["episode_count"], 12)
        self.assertEqual(get_anime("cloud-a")["sources"], metadata["sources"])

    def test_invalid_catalog_file_is_rejected_before_any_records_are_saved(self) -> None:
        for invalid in ({"cast": [None]}, {"keywords": 42}, {"sources": [{"label": "官网"}]}):
            with self.subTest(invalid=invalid):
                status, result = self.import_backup({
                    "format": "anime-vault-backup",
                    "version": 2,
                    "anime": {"metadata": [
                        {"slug": "a", "title": "番剧 A"},
                        {"slug": "b", "title": "番剧 B", **invalid},
                    ]},
                })
                self.assertEqual(status, 400)
                self.assertIn("第 2 条", result["error"])
                self.assertEqual(load_catalog(), [])

    def test_catalog_backup_updates_metadata_without_overwriting_local_playback(self) -> None:
        playback = {
            "playback_url": "https://example.com/watch",
            "local_media_dir": "/media/anime/a",
            "episode_count": 12,
            "resource_type": "playlist",
            "playlist_episodes": [{"url": "https://example.com/episode-1.m3u8"}],
            "last_played_episode": 3,
        }
        status, _ = self.import_backup({
            "format": "anime-vault-backup",
            "version": 1,
            "anime": [
                {"slug": "a", "title": "本地番剧 A", **playback},
                {"slug": "local-only", "title": "本地番剧"},
            ],
            "episode_progress": [{"slug": "a", "episode_number": 3, "position_seconds": 120.0}],
            "playback_activity": [{"slug": "a", "qualified_played_at": 1757840000}],
            "media_library_paths": ["/media/anime"],
        })
        self.assertEqual(status, 200)
        progress = load_episode_progress("a")
        activity = load_playback_activity()
        self.assertEqual(progress[3]["position_seconds"], 120.0)
        self.assertEqual(activity, {"a": 1757840000})

        payload = {
            "format": "anime-vault-backup",
            "version": 2,
            "anime": {"metadata": [
                {"slug": "a", "title": "云端番剧 A", "synopsis": "新简介", "episode_count": 99},
                {"slug": "cloud-only", "title": "云端新番", "playback_url": "https://example.com/watch"},
            ]},
            "media_library_paths": ["/cloud"],
        }
        for _ in range(2):
            self.assertEqual(self.import_backup(payload), (200, {"ok": True, "anime_count": 2}))

        restored = get_anime("a")
        self.assertEqual(restored["title"], "云端番剧 A")
        self.assertEqual(restored["synopsis"], "新简介")
        self.assertEqual({key: restored[key] for key in playback}, playback)
        self.assertIsNotNone(get_anime("local-only"))
        self.assertEqual(get_anime("cloud-only")["playback_url"], "")
        self.assertEqual(load_episode_progress("a"), progress)
        self.assertEqual(load_playback_activity(), activity)
        self.assertEqual(load_media_library_paths(), ["/media/anime"])

    def test_legacy_import_replaces_catalog_and_reports_count(self) -> None:
        status, _ = self.import_backup({
            "format": "anime-vault-backup",
            "version": 2,
            "anime": {"metadata": [{"slug": "local-a", "title": "本地番剧 A"}]},
        })
        self.assertEqual(status, 200)

        status, result = self.import_backup({
            "format": "anime-vault-backup",
            "version": 1,
            "exported_at": 1757850000,
            "anime": [{"slug": "cloud-a", "title": "云端番剧 A"}],
            "episode_progress": [],
            "playback_activity": [],
            "media_library_paths": [],
        })

        self.assertEqual(status, 200)
        self.assertEqual(result, {"ok": True, "anime_count": 1})
        self.assertEqual([anime["slug"] for anime in load_catalog()], ["cloud-a"])
        self.assertEqual(load_catalog()[0]["title"], "云端番剧 A")

    def test_import_failure_returns_readable_error_instead_of_dropping_connection(self) -> None:
        """导入异常必须变成可读的 JSON 错误，否则前端只能看到“没有反馈”。"""
        with patch(
            "anime_vault.server.import_user_data",
            side_effect=RuntimeError("boom"),
        ):
            status, _, body = self.request(
                "POST",
                "/api/backup/import",
                body=json.dumps({"format": "anime-vault-backup"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )

        self.assertEqual(status, 500)
        self.assertIn("boom", json.loads(body.decode("utf-8"))["error"])

    def test_import_rejects_invalid_payload_with_reason(self) -> None:
        status, _, body = self.request(
            "POST",
            "/api/backup/import",
            body=b'{"format": "something-else"}',
            headers={"Content-Type": "application/json"},
        )
        result = json.loads(body.decode("utf-8"))

        self.assertEqual(status, 400)
        self.assertIn("error", result)
        self.assertTrue(result["error"])

    def test_import_requires_json_content_type(self) -> None:
        status, _, body = self.request(
            "POST",
            "/api/backup/import",
            body=b"not json",
            headers={"Content-Type": "text/plain"},
        )
        result = json.loads(body.decode("utf-8"))

        self.assertEqual(status, 400)
        self.assertIn("application/json", result["error"])

    def test_catalog_archive_export_and_import_bundle_images_and_preserve_playback(self) -> None:
        poster_bytes = b"\x89PNG\r\n\x1a\nposter-binary"
        still_bytes = b"\xff\xd8\xff\xe0still-binary"
        (self.base_dir / "poster").mkdir(parents=True, exist_ok=True)
        (self.base_dir / "Stills").mkdir(parents=True, exist_ok=True)
        (self.base_dir / "poster" / "a.png").write_bytes(poster_bytes)
        (self.base_dir / "Stills" / "a.jpg").write_bytes(still_bytes)

        playback = {
            "playback_url": "https://example.com/watch",
            "episode_count": 12,
        }
        status, _ = self.import_backup({
            "format": "anime-vault-backup",
            "version": 1,
            "anime": [{
                "slug": "archive-a",
                "title": "压缩包番剧 A",
                "subtitle": "副标题",
                "poster_path": "poster/a.png",
                "still_path": "Stills/a.jpg",
                **playback,
            }, {
                "slug": "archive-b",
                "title": "共用海报番剧 B",
                "poster_path": "poster/a.png",
                "still_path": "Stills/missing.jpg",
            }],
            "episode_progress": [{"slug": "archive-a", "episode_number": 2, "position_seconds": 45.0}],
            "playback_activity": [{"slug": "archive-a", "qualified_played_at": 1757840000}],
            "media_library_paths": ["/media/anime"],
        })
        self.assertEqual(status, 200)

        status, headers, archive_bytes = self.request("GET", "/api/catalog/export")
        normalized_headers = {k.lower(): v for k, v in headers.items()}
        self.assertEqual(status, 200)
        self.assertEqual(normalized_headers["content-type"], "application/zip")
        self.assertIn(".zip", normalized_headers["content-disposition"])
        self.assertEqual(normalized_headers["x-anime-count"], "2")
        self.assertEqual(normalized_headers["x-image-count"], "2")

        with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertEqual(names, {"catalog.json", "poster/a.png", "Stills/a.jpg"})
            manifest = json.loads(zf.read("catalog.json").decode("utf-8"))
            self.assertEqual(manifest["format"], "anime-vault-backup")
            self.assertEqual(manifest["version"], 2)
            self.assertEqual(len(manifest["anime"]["metadata"]), 2)
            self.assertEqual(zf.read("poster/a.png"), poster_bytes)
            self.assertEqual(zf.read("Stills/a.jpg"), still_bytes)

        # 删除磁盘图片并修改库中资料后，通过压缩包重新导入应恢复图片和资料，同时保留播放进度。
        (self.base_dir / "poster" / "a.png").unlink()
        (self.base_dir / "Stills" / "a.jpg").unlink()
        self.import_backup({
            "format": "anime-vault-backup",
            "version": 2,
            "anime": {"metadata": [{"slug": "archive-a", "title": "旧标题"}]},
        })

        status, _, body = self.request(
            "POST",
            "/api/catalog/import",
            body=archive_bytes,
            headers={"Content-Type": "application/zip"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "anime_count": 2, "image_count": 2})
        self.assertEqual((self.base_dir / "poster" / "a.png").read_bytes(), poster_bytes)
        self.assertEqual((self.base_dir / "Stills" / "a.jpg").read_bytes(), still_bytes)
        restored = get_anime("archive-a")
        self.assertEqual(restored["title"], "压缩包番剧 A")
        self.assertEqual(restored["playback_url"], playback["playback_url"])
        self.assertEqual(restored["episode_count"], playback["episode_count"])
        self.assertEqual(load_episode_progress("archive-a")[2]["position_seconds"], 45.0)

    def test_catalog_archive_import_supports_wrapped_folder_and_multipart(self) -> None:
        buf = io.BytesIO()
        manifest = {
            "format": "anime-vault-backup",
            "version": 2,
            "anime": {"metadata": [
                {"slug": "wrapped", "title": "带目录压缩包", "poster_path": "poster/w.webp"},
            ]},
        }
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("anime-export/catalog.json", json.dumps(manifest, ensure_ascii=False))
            zf.writestr("anime-export/poster/w.webp", b"webp-data")

        boundary = "zip-test-boundary"
        multipart = b"".join([
            f"--{boundary}\r\n".encode(),
            b'Content-Disposition: form-data; name="file"; filename="backup.zip"\r\n',
            b"Content-Type: application/zip\r\n\r\n",
            buf.getvalue(),
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ])
        status, _, body = self.request(
            "POST",
            "/api/catalog/import",
            body=multipart,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "anime_count": 1, "image_count": 1})
        self.assertEqual((self.base_dir / "poster" / "w.webp").read_bytes(), b"webp-data")
        self.assertEqual(get_anime("wrapped")["title"], "带目录压缩包")

    def test_catalog_archive_import_rejects_invalid_or_unsafe_archives_atomically(self) -> None:
        invalid_cases: list[tuple[str, bytes, str]] = [
            ("not a zip", b"not-a-zip", "压缩包格式无效"),
        ]

        missing_manifest = io.BytesIO()
        with zipfile.ZipFile(missing_manifest, "w") as zf:
            zf.writestr("poster/a.png", b"png")
        invalid_cases.append(("missing manifest", missing_manifest.getvalue(), "catalog.json"))

        bad_record = io.BytesIO()
        with zipfile.ZipFile(bad_record, "w") as zf:
            zf.writestr("catalog.json", json.dumps({
                "format": "anime-vault-backup",
                "version": 2,
                "anime": {"metadata": [
                    {"slug": "good", "title": "正常", "poster_path": "poster/good.png"},
                    {"slug": "bad", "title": "异常", "keywords": 123},
                ]},
            }))
            zf.writestr("poster/good.png", b"should-not-write")
        invalid_cases.append(("invalid record", bad_record.getvalue(), "第 2 条"))

        traversal = io.BytesIO()
        with zipfile.ZipFile(traversal, "w") as zf:
            zf.writestr("catalog.json", json.dumps({
                "format": "anime-vault-backup",
                "version": 2,
                "anime": {"metadata": [
                    {"slug": "evil", "title": "越界", "poster_path": "../evil.png"},
                ]},
            }))
            zf.writestr("../evil.png", b"evil")
        invalid_cases.append(("path traversal", traversal.getvalue(), "不安全"))

        non_image = io.BytesIO()
        with zipfile.ZipFile(non_image, "w") as zf:
            zf.writestr("catalog.json", json.dumps({
                "format": "anime-vault-backup",
                "version": 2,
                "anime": {"metadata": [
                    {"slug": "script", "title": "脚本", "poster_path": "poster/run.py"},
                ]},
            }))
            zf.writestr("poster/run.py", b"print(1)")
        invalid_cases.append(("non-image", non_image.getvalue(), "不受支持"))

        for label, archive_bytes, expected_msg in invalid_cases:
            with self.subTest(case=label):
                status, _, body = self.request(
                    "POST",
                    "/api/catalog/import",
                    body=archive_bytes,
                    headers={"Content-Type": "application/zip"},
                )
                self.assertEqual(status, 400)
                self.assertIn(expected_msg, json.loads(body.decode("utf-8"))["error"])
                self.assertEqual(load_catalog(), [])
                self.assertFalse((self.base_dir / "poster" / "good.png").exists())
                self.assertFalse((self.base_dir / "poster" / "run.py").exists())


if __name__ == "__main__":
    unittest.main()
