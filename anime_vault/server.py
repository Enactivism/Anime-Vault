from __future__ import annotations

import hashlib
import hmac
import html
import json
from email import policy
from email.parser import BytesParser
import os
import re
import threading
import time
import traceback
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from .bangumi import (
    BANGUMI_TOKEN_URL,
    COLLECTION_STATUS_LABELS,
    DEFAULT_USER_AGENT,
    BangumiClient,
    BangumiError,
    compute_watched_count,
    find_episode_by_number,
    find_episodes_up_to,
    format_token_hint,
    parse_subject_id,
    pull_subject_state,
)
from .config import (
    ALLOWED_IMAGE_SUFFIXES,
    BASE_DIR,
    IMAGE_SUFFIX_BY_CONTENT_TYPE,
    POSTER_DIR,
    STILLS_DIR,
)
from .devices import extract_link_snapshot, merge_device_links
from .media import (
    episode_file_for_number,
    list_video_files,
    resolve_media_directory,
    video_mime_type,
)
from .playlists import convert_urls_to_m3u8, parse_m3u8_upload
from .renderers import (
    asset_url,
    compose_episode_url,
    display_episode_number,
    local_placeholder_url,
    render_anime_form_page,
    render_bangumi_section,
    render_card,
    render_chip_list,
    render_episode_section,
    render_playback_section,
    render_source_list,
    render_template,
    render_video_player_stage,
)
from .repository import (
    anime_exists,
    batch_set_episode_completed,
    clear_bangumi_settings,
    create_anime,
    delete_anime,
    delete_bangumi_subject_state,
    delete_device_profile,
    get_anime,
    get_device_profile,
    load_all_bangumi_states,
    load_all_device_anime_links,
    load_bangumi_settings,
    load_bangumi_subject_state,
    load_catalog,
    load_device_anime_link,
    load_device_profiles,
    load_episode_progress,
    export_catalog_archive,
    export_user_data,
    import_catalog_archive,
    import_user_data,
    load_playback_activity,
    record_playback_activity,
    record_last_played_episode,
    load_privacy_settings,
    save_access_password,
    save_bangumi_settings,
    save_bangumi_subject_state,
    save_device_anime_link,
    save_device_profile,
    save_episode_progress,
    save_episode_config,
    save_playback_url,
    set_anime_bangumi_subject_id,
    sync_all_device_anime_links,
    update_anime,
    verify_access_password,
)


UPLOAD_TARGETS = {
    "poster_file": (POSTER_DIR, "poster"),
    "still_file": (STILLS_DIR, "still"),
}
MAX_CATALOG_ARCHIVE_BYTES = 256 * 1024 * 1024
ZIP_CONTENT_TYPES = {
    "application/zip",
    "application/x-zip-compressed",
    "application/octet-stream",
}
AUTH_COOKIE_NAME = "anime_vault_session"
AUTH_SESSION_SECONDS = 12 * 60 * 60
DEVICE_COOKIE_NAME = "anime_vault_device"
DEVICE_COOKIE_MAX_AGE = 365 * 24 * 60 * 60
AUTO_COMPLETE_RATIO = 0.85
_BGM_PUSH_IN_FLIGHT_LOCK = threading.Lock()
_BGM_PUSH_IN_FLIGHT: set[tuple[str, int, int]] = set()


class AnimeRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def do_GET(self) -> None:
        if self.handle_authentication_gate():
            return
        route = unquote(urlparse(self.path).path)
        if route == "/api/backup/export":
            self.export_backup()
            return
        if route == "/api/catalog/export":
            self.export_catalog()
            return
        if route == "/api/bangumi/settings":
            self.get_bangumi_settings()
            return
        if route == "/api/bangumi/search":
            self.search_bangumi_subjects()
            return
        if route == "/api/devices":
            self.list_devices_route()
            return
        if self.handle_dynamic_route(include_body=True):
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        if self.handle_authentication_gate():
            return
        if self.handle_dynamic_route(include_body=False):
            return
        super().do_HEAD()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        if route == "/auth/unlock":
            self.unlock_site()
            return
        if route == "/auth/setup":
            self.setup_site_password()
            return
        if route == "/auth/logout":
            self.logout_site()
            return
        if self.handle_authentication_gate():
            return
        if route == "/api/backup/import":
            self.import_backup()
            return
        if route == "/api/catalog/import":
            self.import_catalog()
            return
        if route == "/api/bangumi/settings":
            self.save_bangumi_settings_route()
            return
        if route == "/api/bangumi/settings/clear":
            self.clear_bangumi_settings_route()
            return
        if route == "/api/bangumi/sync-all":
            self.sync_all_bangumi_subjects()
            return
        if route == "/api/devices":
            self.save_device_route()
            return
        if route == "/api/devices/select":
            self.select_device_route()
            return
        if route == "/api/devices/delete":
            self.delete_device_route()
            return
        if route == "/api/devices/sync":
            self.sync_device_route()
            return
        if route == "/anime/create":
            self.create_anime_entry()
            return
        if route.startswith("/anime/") and route.endswith("/bangumi/bind"):
            slug = route.removeprefix("/anime/").removesuffix("/bangumi/bind").strip("/")
            if slug:
                self.bind_anime_bangumi(slug)
                return
        if route.startswith("/anime/") and route.endswith("/bangumi/sync"):
            slug = route.removeprefix("/anime/").removesuffix("/bangumi/sync").strip("/")
            if slug:
                self.sync_anime_bangumi(slug)
                return
        if route.startswith("/anime/") and route.endswith("/bangumi/status"):
            slug = route.removeprefix("/anime/").removesuffix("/bangumi/status").strip("/")
            if slug:
                self.update_anime_bangumi_status(slug)
                return
        if route.startswith("/anime/") and route.endswith("/bangumi/episode"):
            slug = route.removeprefix("/anime/").removesuffix("/bangumi/episode").strip("/")
            if slug:
                self.update_anime_bangumi_episode(slug)
                return
        if route.startswith("/anime/") and route.endswith("/delete"):
            slug = route.removeprefix("/anime/").removesuffix("/delete").strip("/")
            if slug:
                self.delete_anime_entry(slug)
                return
        if route.startswith("/anime/") and route.endswith("/edit"):
            slug = route.removeprefix("/anime/").removesuffix("/edit").strip("/")
            if slug:
                self.update_anime_entry(slug)
                return
        if route.startswith("/anime/") and route.endswith("/playback-url"):
            slug = route.removeprefix("/anime/").removesuffix("/playback-url").strip("/")
            if slug:
                self.update_playback_url(slug)
                return
        if route.startswith("/anime/") and route.endswith("/episodes/config"):
            slug = route.removeprefix("/anime/").removesuffix("/episodes/config").strip("/")
            if slug:
                self.update_episode_config(slug)
                return
        if route.startswith("/anime/") and route.endswith("/episodes/progress"):
            slug = route.removeprefix("/anime/").removesuffix("/episodes/progress").strip("/")
            if slug:
                self.update_episode_progress(slug)
                return
        if route.startswith("/anime/") and route.endswith("/episodes/batch-watched"):
            slug = route.removeprefix("/anime/").removesuffix("/episodes/batch-watched").strip("/")
            if slug:
                self.batch_update_local_episodes(slug)
                return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def handle_dynamic_route(self, include_body: bool) -> bool:
        parsed = urlparse(self.path)
        route = unquote(parsed.path)
        if route in {"/animeko/subscription", "/animeko/subscription.json"}:
            self.animeko_subscription(include_body)
            return True
        if route == "/animeko/search":
            self.animeko_search(include_body)
            return True
        if route.startswith("/animeko/anime/"):
            slug = route.removeprefix("/animeko/anime/").strip("/")
            if slug:
                self.animeko_detail(slug, include_body)
                return True
        if route.startswith("/animeko/episode/"):
            inner_route = route.removeprefix("/animeko/episode/").strip("/")
            if "/" in inner_route:
                slug, episode_raw = inner_route.rsplit("/", 1)
                if slug and episode_raw.isdigit():
                    self.animeko_episode(slug, int(episode_raw), include_body=include_body)
                    return True
        if route == "/":
            self.render_home(include_body=include_body)
            return True
        if route in {"/auth", "/auth/setup"}:
            auth_mode = "unlock"
            if route == "/auth/setup" and (
                not self.password_is_configured() or self.has_valid_auth_session()
            ):
                auth_mode = "setup"
            self.render_auth_page(
                auth_mode,
                include_body=include_body,
            )
            return True
        if route == "/anime/new":
            self.render_anime_form(include_body=include_body)
            return True
        if route.startswith("/anime/"):
            inner_route = route.removeprefix("/anime/").strip("/")
            if inner_route.endswith("/edit"):
                slug = inner_route.removesuffix("/edit").strip("/")
                if slug:
                    self.render_anime_edit_form(slug, include_body=include_body)
                    return True
            if "/local-episode/" in inner_route:
                slug, episode_raw = inner_route.split("/local-episode/", 1)
                if slug and episode_raw.isdigit():
                    self.stream_local_episode(slug, int(episode_raw), include_body)
                    return True
            if "/mpv-playlist/" in inner_route:
                slug, episode_raw = inner_route.split("/mpv-playlist/", 1)
                if slug and episode_raw.isdigit():
                    self.serve_mpv_playlist(slug, int(episode_raw), include_body)
                    return True
            if inner_route.endswith("/playback") and include_body:
                slug = inner_route.removesuffix("/playback").strip("/")
                if slug:
                    self.play_online_entry(slug)
                    return True
            if inner_route.endswith("/download-m3u8"):
                slug = inner_route.removesuffix("/download-m3u8").strip("/")
                if slug:
                    self.download_m3u8(slug, include_body=include_body)
                    return True
            if "/episode/" in inner_route and include_body:
                slug, episode_raw = inner_route.split("/episode/", 1)
                if slug and episode_raw.isdigit():
                    self.play_episode(slug, int(episode_raw))
                    return True
            if inner_route:
                self.render_detail(inner_route, include_body=include_body)
                return True
        return False

    def active_device_id(self) -> int:
        query_raw = parse_qs(urlparse(self.path).query).get("device", [""])[0].strip()
        if query_raw.isdigit():
            return int(query_raw)
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except (CookieError, ValueError):
            return 0
        morsel = cookie.get(DEVICE_COOKIE_NAME)
        if morsel is None:
            return 0
        raw = morsel.value.strip()
        return int(raw) if raw.isdigit() else 0

    def active_device(self) -> dict[str, Any] | None:
        return get_device_profile(self.active_device_id())

    def with_device_links(self, anime: dict[str, Any]) -> dict[str, Any]:
        device_id = self.active_device_id()
        if device_id <= 0 or get_device_profile(device_id) is None:
            return anime
        snapshot = load_device_anime_link(device_id, str(anime["slug"]))
        return merge_device_links(anime, snapshot)

    def animeko_url_token(self) -> str:
        token = parse_qs(urlparse(self.path).query).get("token", [""])[0].strip()
        return f"&token={quote(token)}" if token else ""

    def animeko_url_device(self) -> str:
        device = self.active_device()
        return f"&device={device['id']}" if device is not None else ""

    def animeko_base_url(self) -> str:
        forwarded = (self.headers.get("X-Forwarded-Proto", "") or "http").split(",", 1)[0].strip() or "http"
        host = self.headers.get("Host", "127.0.0.1:8000").strip()
        return f"{forwarded}://{host}".rstrip("/")

    def animeko_subscription_url(self) -> str:
        base = self.animeko_base_url()
        token = os.environ.get("ANIMEKO_API_TOKEN", "").strip()
        device = self.active_device()
        params = []
        if token:
            params.append(f"token={quote(token, safe='')}")
        if device is not None:
            params.append(f"device={device['id']}")
        suffix = f"?{'&'.join(params)}" if params else ""
        return f"{base}/animeko/subscription{suffix}"

    def animeko_search(self, include_body: bool = True) -> None:
        if not include_body:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        query = parse_qs(urlparse(self.path).query).get("keyword", [""])[0].strip().casefold()
        suffix_parts = []
        token_raw = parse_qs(urlparse(self.path).query).get("token", [""])[0].strip()
        if token_raw:
            suffix_parts.append(f"token={quote(token_raw)}")
        device = self.active_device()
        if device is not None:
            suffix_parts.append(f"device={device['id']}")
        url_suffix = f"?{'&'.join(suffix_parts)}" if suffix_parts else ""
        results = []
        for anime in load_catalog():
            haystack = " ".join(
                [str(anime.get("title", "")), str(anime.get("subtitle", ""))]
                + [str(value) for value in anime.get("keywords", [])]
            ).casefold()
            if query and query not in haystack:
                continue
            slug = quote(str(anime["slug"]), safe="")
            results.append(
                {
                    "title": str(anime.get("title", anime["slug"])),
                    "name": str(anime.get("title", anime["slug"])),
                    "url": f"{self.animeko_base_url()}/animeko/anime/{slug}{url_suffix}",
                }
            )
        self.respond_json(results)

    def animeko_subscription(self, include_body: bool = True) -> None:
        """Return an Animeko ExportedMediaSourceData subscription document."""
        if not include_body:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        parsed = urlparse(self.path)
        token = parse_qs(parsed.query).get("token", [""])[0].strip()
        device = self.active_device()
        search_params = []
        if token:
            search_params.append(f"token={quote(token)}")
        if device is not None:
            search_params.append(f"device={device['id']}")
        search_params.append("keyword={keyword}")
        token_query = f"?{'&'.join(search_params)}"
        base = self.animeko_base_url()
        arguments = {
            "name": "Anime Vault",
            "description": "Anime Vault 本地番剧资源",
            "iconUrl": f"{base}/static/favicon.ico",
            "tier": 0,
            "channelTiers": {},
            "searchConfig": {
                "searchUrl": f"{base}/animeko/search{token_query}",
                "searchUseOnlyFirstWord": False,
                "searchRemoveSpecial": False,
                "searchUseSubjectNamesCount": 1,
                "rawBaseUrl": base,
                "subjectFormatId": "json-path-indexed",
                "selectorSubjectFormatJsonPathIndexed": {
                    "selectLinks": "$[*]['url','link']",
                    "selectNames": "$[*]['title','name']",
                    "preferShorterName": True,
                },
                "channelFormatId": "no-channel",
                "selectorChannelFormatNoChannel": {
                    "selectEpisodes": "a.animeko-episode",
                    "selectEpisodeLinks": "",
                    "matchEpisodeSortFromName": "第\\s*(?<ep>\\d+)\\s*[话集]",
                },
                "filterByEpisodeSort": True,
                "filterBySubjectName": True,
                "selectMedia": {"distinguishSubjectName": True, "distinguishChannelName": False},
                "matchVideo": {
                    "enableNestedUrl": True,
                    "matchNestedUrl": "^.+(m3u8|vip|xigua\\.php).+\\?",
                    "matchVideoUrl": "^http(s)?://.+",
                    "cookies": "",
                    "addHeadersToVideo": {"referer": "", "userAgent": ""},
                },
                "defaultResolution": "1080P",
                "defaultSubtitleLanguage": "ChineseSimplified",
            },
        }
        self.respond_json({
            "exportedMediaSourceDataList": {
                "mediaSources": [{"factoryId": "web-selector", "version": 2, "arguments": arguments}]
            }
        })

    def animeko_detail(self, slug: str, include_body: bool = True) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        anime = self.with_device_links(anime)
        token_suffix = self.animeko_url_token()
        device_suffix = self.animeko_url_device()
        combined_suffix = f"{token_suffix}{device_suffix}".removeprefix("&")
        token_query = f"?{combined_suffix}" if combined_suffix else ""
        mode = str(anime.get("playback_mode", "online"))
        if mode == "local":
            count = len(list_video_files(str(anime.get("local_media_dir", ""))))
        elif anime.get("resource_type") == "playlist":
            count = len(anime.get("playlist_episodes", []))
        else:
            count = int(anime.get("episode_count") or 0)
        items = []
        base_url = self.animeko_base_url()
        encoded_slug = quote(slug, safe="")
        for episode in range(1, count + 1):
            if mode != "local" and not compose_episode_url(anime, episode).strip():
                continue
            href = f"{base_url}/animeko/episode/{encoded_slug}/{episode}{token_query}"
            title = ""
            if anime.get("resource_type") == "playlist":
                title = str(anime.get("playlist_episodes", [])[episode - 1].get("title", "") or "")
            # Keep the visible text limited to a canonical episode label. Animeko's
            # default greedy episode regex otherwise captures a later "集" in the
            # original M3U8 title (for example, "第 1 集 · ...第一集").
            label = f"第 {display_episode_number(anime, episode)} 集"
            title_attr = f' title="{html.escape(title, quote=True)}"' if title else ""
            items.append(
                f'<a class="animeko-episode" href="{html.escape(href, quote=True)}"{title_attr}>{label}</a>'
            )
        page = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{title}</title></head><body><main><h1>{title}</h1><div class="animeko-episodes">{episodes}</div></main></body></html>""".format(
            title=html.escape(str(anime.get("title", slug))), episodes="".join(items)
        )
        self.respond_html(page, include_body=include_body)

    def animeko_episode(
        self, slug: str, episode_number: int, include_body: bool = True
    ) -> None:
        """Stream or redirect an Animeko episode and record playback on real GET requests."""
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        if episode_number <= 0:
            self.send_error(HTTPStatus.NOT_FOUND, "Episode not found")
            return
        if anime.get("playback_mode") == "local":
            self._stream_local_episode_file(
                anime,
                slug,
                episode_number,
                include_body=include_body,
                record_activity=True,
            )
            return

        episode_count = (
            len(anime.get("playlist_episodes", []))
            if anime.get("resource_type") == "playlist"
            else int(anime.get("episode_count") or 0)
        )
        if episode_number > episode_count:
            self.send_error(HTTPStatus.NOT_FOUND, "Episode not found")
            return
        target_url = compose_episode_url(anime, episode_number).strip()
        if not target_url:
            self.send_error(HTTPStatus.BAD_REQUEST, "Episode URL is not configured")
            return
        if include_body:
            record_last_played_episode(slug, episode_number)
            record_playback_activity(slug)
        self.redirect(target_url, HTTPStatus.FOUND)

    def password_is_configured(self) -> bool:
        return load_privacy_settings() is not None

    def has_valid_auth_session(self) -> bool:
        settings = load_privacy_settings()
        if settings is None:
            return False

        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except (CookieError, ValueError):
            return False
        morsel = cookie.get(AUTH_COOKIE_NAME)
        if morsel is None:
            return False

        raw_value = morsel.value
        issued_at_raw, separator, signature = raw_value.partition(".")
        if not separator or not issued_at_raw.isdigit() or not signature:
            return False
        issued_at = int(issued_at_raw)
        now = int(time.time())
        if issued_at > now or now - issued_at > AUTH_SESSION_SECONDS:
            return False
        expected = hmac.new(
            bytes(settings["session_secret"]),
            issued_at_raw.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(signature, expected)

    def handle_authentication_gate(self) -> bool:
        route = unquote(urlparse(self.path).path)
        if route.startswith("/animeko/"):
            if self.animeko_authorized():
                return False
            self.respond_json({"error": "Animeko API authentication required"}, HTTPStatus.UNAUTHORIZED)
            return True
        if "/local-episode/" in route and self.animeko_token_present():
            if self.animeko_authorized():
                return False
            self.respond_json({"error": "Animeko API authentication required"}, HTTPStatus.UNAUTHORIZED)
            return True
        if route in {
            "/static/styles.css",
            "/static/app.js",
            "/static/backup-client.js",
            "/auth",
            "/auth/setup",
        }:
            return False
        if not self.password_is_configured() or self.has_valid_auth_session():
            return False
        if route == "/":
            self.render_auth_page("unlock")
        else:
            self.redirect("/", HTTPStatus.FOUND)
        return True

    def animeko_token_present(self) -> bool:
        parsed = urlparse(self.path)
        return bool(
            parse_qs(parsed.query).get("token", [""])[0]
            or self.headers.get("X-Animeko-Token", "")
            or self.headers.get("Authorization", "")
        )

    def animeko_authorized(self) -> bool:
        """Allow Animeko access without a browser cookie when a token is configured."""
        if not self.password_is_configured() or self.has_valid_auth_session():
            return True
        configured = os.environ.get("ANIMEKO_API_TOKEN", "").strip()
        if not configured:
            return False
        parsed = urlparse(self.path)
        query_token = parse_qs(parsed.query).get("token", [""])[0]
        header_token = self.headers.get("X-Animeko-Token", "")
        authorization = self.headers.get("Authorization", "")
        bearer = authorization.removeprefix("Bearer ").strip()
        return any(
            hmac.compare_digest(candidate, configured)
            for candidate in (query_token, header_token, bearer)
            if candidate
        )

    def auth_cookie_value(self) -> str:
        settings = load_privacy_settings()
        if settings is None:
            return ""
        issued_at = str(int(time.time()))
        signature = hmac.new(
            bytes(settings["session_secret"]),
            issued_at.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        return f"{issued_at}.{signature}"

    def set_auth_cookie_header(self, value: str, max_age: int | None = None) -> str:
        attributes = [
            f"{AUTH_COOKIE_NAME}={value}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if max_age is not None:
            attributes.append(f"Max-Age={max_age}")
        return "; ".join(attributes)

    def unlock_site(self) -> None:
        if not self.password_is_configured():
            self.render_auth_page("setup")
            return
        form_data = self.read_form_data()
        password = form_data.get("password", [""])[0]
        if not verify_access_password(password):
            self.render_auth_page("unlock", "密码不正确，请重新输入。")
            return
        self.redirect(
            "/",
            HTTPStatus.SEE_OTHER,
            {"Set-Cookie": self.set_auth_cookie_header(self.auth_cookie_value())},
        )

    def setup_site_password(self) -> None:
        if self.password_is_configured() and not self.has_valid_auth_session():
            self.render_auth_page("unlock")
            return

        form_data = self.read_form_data()
        password = form_data.get("password", [""])[0]
        confirmation = form_data.get("password_confirmation", [""])[0]
        if len(password) < 6:
            self.render_auth_page("setup", "密码至少需要 6 个字符。")
            return
        if password != confirmation:
            self.render_auth_page("setup", "两次输入的密码不一致。")
            return

        save_access_password(password)
        self.redirect(
            "/",
            HTTPStatus.SEE_OTHER,
            {"Set-Cookie": self.set_auth_cookie_header(self.auth_cookie_value())},
        )

    def logout_site(self) -> None:
        self.redirect(
            "/",
            HTTPStatus.SEE_OTHER,
            {"Set-Cookie": self.set_auth_cookie_header("", max_age=0)},
        )

    def render_auth_page(
        self,
        mode: str,
        error_message: str = "",
        include_body: bool = True,
    ) -> None:
        is_setup = mode == "setup"
        page = render_template(
            "auth.html",
            {
                "AUTH_TITLE": "设置访问密码" if is_setup else "输入访问密码",
                "AUTH_EYEBROW": "FIRST-TIME PROTECTION" if is_setup else "PRIVATE LIBRARY",
                "AUTH_HINT": (
                    "设置后，之后访问网站需要输入密码。密码只以不可逆哈希形式保存在本机数据库中。"
                    if is_setup
                    else "这是一个私人番剧库，请输入访问密码继续。"
                ),
                "AUTH_FORM_ACTION": "/auth/setup" if is_setup else "/auth/unlock",
                "AUTH_SUBMIT_LABEL": "保存密码" if is_setup else "解锁馆藏",
                "AUTH_PASSWORD_AUTOCOMPLETE": (
                    "new-password" if is_setup else "current-password"
                ),
                "AUTH_CONFIRM_FIELD": (
                    """
                    <label class="auth-field">
                      <span>确认密码</span>
                      <input name="password_confirmation" type="password" required minlength="6" autocomplete="new-password">
                    </label>
                    """
                    if is_setup
                    else ""
                ),
                "ERROR_BANNER": (
                    f'<p class="auth-error" role="alert">{html.escape(error_message)}</p>'
                    if error_message
                    else ""
                ),
            },
        )
        self.respond_html(page, include_body=include_body)


    def is_catalog_entry_available(self, anime: dict[str, Any]) -> bool:
        if str(anime.get("playback_mode", "online")) != "local":
            return True
        return resolve_media_directory(str(anime.get("local_media_dir", ""))) is not None

    def combined_catalog(self) -> list[dict[str, Any]]:
        catalog = [
            anime for anime in load_catalog() if self.is_catalog_entry_available(anime)
        ]
        activity = load_playback_activity()
        return sorted(
            catalog,
            key=lambda anime: (
                -activity.get(str(anime["slug"]), 0.0),
                str(anime.get("title", "")).casefold(),
                str(anime["slug"]),
            ),
        )

    def get_catalog_entry(self, slug: str) -> dict[str, Any] | None:
        anime = get_anime(slug)
        if anime is None:
            return None
        anime = self.with_device_links(anime)
        return anime if self.is_catalog_entry_available(anime) else None

    def render_home(
        self,
        include_body: bool = True,
    ) -> None:
        catalog = self.combined_catalog()
        bangumi_states = load_all_bangumi_states()
        bangumi_settings = load_bangumi_settings()
        bangumi_configured = bool(bangumi_settings["access_token"])
        bangumi_badge_state = "ok" if bangumi_configured else "idle"
        bangumi_badge_label = (
            f"已连接 @{html.escape(bangumi_settings['username'])}"
            if bangumi_configured and bangumi_settings["username"]
            else ("已连接" if bangumi_configured else "未配置")
        )
        bangumi_auto_checked = " checked" if bangumi_settings["auto_sync"] else ""
        bangumi_user_agent = html.escape(bangumi_settings["user_agent"], quote=True)
        bangumi_token_placeholder = (
            f"已保存（{html.escape(format_token_hint(bangumi_settings['access_token']), quote=True)}），留空保持不变"
            if bangumi_configured
            else "粘贴 Personal Access Token"
        )
        cards = "\n".join(
            render_card(anime, bangumi_state=bangumi_states.get(str(anime["slug"])))
            for anime in catalog
        )
        password_configured = self.password_is_configured()
        privacy_controls = f'''
          <div class="privacy-controls">
            <a class="privacy-link" href="/auth/setup">{'修改密码' if password_configured else '添加密码'}</a>
            {'<form method="post" action="/auth/logout"><button class="privacy-lock" type="submit">锁定</button></form>' if password_configured else ''}
          </div>
        '''
        devices = load_device_profiles()
        active_dev = self.active_device()
        active_dev_id = int(active_dev["id"]) if active_dev else 0
        active_dev_label = html.escape(str(active_dev["name"])) if active_dev else "默认"
        active_dev_state = "ok" if active_dev else "idle"
        device_options = [
            f'<option value="0"{" selected" if active_dev_id == 0 else ""}>默认（主配置）</option>'
        ]
        device_list_items = []
        for dev in devices:
            dev_id = int(dev["id"])
            selected = " selected" if dev_id == active_dev_id else ""
            device_options.append(
                f'<option value="{dev_id}"{selected}>{html.escape(str(dev["name"]))}</option>'
            )
            link_count = int(dev.get("link_count", 0) or 0)
            synced_at = float(dev.get("synced_at", 0.0) or 0.0)
            sync_meta = (
                f"已同步 {link_count} 部 · {time.strftime('%m-%d %H:%M', time.localtime(synced_at))}"
                if synced_at > 0
                else (f"已保存 {link_count} 部" if link_count > 0 else "尚未同步链接备份")
            )
            device_list_items.append(
                f'''
                <div class="device-profile-item" data-device-item="{dev_id}">
                  <div class="device-profile-info">
                    <strong>{html.escape(str(dev["name"]))}</strong>
                    <small>{html.escape(sync_meta)}</small>
                  </div>
                  <button class="backup-button backup-button--danger" type="button" data-device-delete="{dev_id}">删除</button>
                </div>
                '''.strip()
            )
        device_list_markup = (
            "".join(device_list_items)
            if device_list_items
            else '<p class="device-empty-hint">输入设备名称即可新增；每个设备会独立保存各番剧的链接与 M3U8 备份。</p>'
        )
        device_controls = f'''
          <details class="backup-panel device-panel" data-device-panel>
            <summary><span><small>Device Profile</small><strong>设备</strong></span><b class="backup-state" data-device-global-state data-state="{active_dev_state}">{active_dev_label}</b></summary>
            <div class="backup-panel__body">
              <label class="backup-field">
                <span>当前设备（仅作用于本浏览器）</span>
                <select class="bangumi-select" data-device-select>
                  {"".join(device_options)}
                </select>
              </label>
              <div class="backup-actions">
                <button class="backup-button" type="button" data-device-sync{' disabled' if active_dev_id == 0 else ''}>同步</button>
              </div>
              <div class="device-profile-list" data-device-list>
                {device_list_markup}
              </div>
              <div class="device-add-divider"><span>新增设备</span></div>
              <label class="backup-field">
                <span>设备名称</span>
                <input id="deviceName" type="text" placeholder="例如：家里电脑 / 手机 / 平板" autocomplete="off">
              </label>
              <div class="backup-actions">
                <button class="backup-button backup-button--secondary" type="button" data-device-save>添加并切换</button>
              </div>
              <p class="backup-message" data-device-message role="status" aria-live="polite" data-state="info">切换设备后使用该设备备份的剧集链接与 M3U8；点击“同步”可将当前链接与 M3U8 保存到所选设备。</p>
            </div>
          </details>
        '''
        bangumi_controls = f'''
          <details class="backup-panel bangumi-settings-panel" data-bangumi-settings-panel>
            <summary><span><small>Bangumi Sync</small><strong>Bangumi</strong></span><b class="backup-state" data-bangumi-global-state data-state="{bangumi_badge_state}">{bangumi_badge_label}</b></summary>
            <div class="backup-panel__body">
              <label class="backup-field">
                <span>Personal Access Token <a class="bangumi-help-link" href="{BANGUMI_TOKEN_URL}" target="_blank" rel="noreferrer">获取令牌 ↗</a></span>
                <input id="bangumiToken" type="password" placeholder="{bangumi_token_placeholder}" autocomplete="off">
              </label>
              <label class="backup-field">
                <span>User-Agent（可选）</span>
                <input id="bangumiUserAgent" type="text" value="{bangumi_user_agent}" placeholder="{html.escape(DEFAULT_USER_AGENT, quote=True)}" autocomplete="off">
              </label>
              <label class="bangumi-checkbox">
                <input id="bangumiAutoSync" type="checkbox"{bangumi_auto_checked}>
                <span>本地播放看完一集后自动同步到 Bangumi</span>
              </label>
              <div class="backup-actions">
                <button class="backup-button" type="button" data-bangumi-save>保存并测试</button>
                <button class="backup-button backup-button--secondary" type="button" data-bangumi-sync-all>同步全部</button>
                <button class="backup-button backup-button--danger" type="button" data-bangumi-clear>清除</button>
              </div>
              <p class="backup-message" data-bangumi-global-message role="status" aria-live="polite" data-state="info">令牌仅保存在本机 SQLite 中，不会上传到其他服务器。与 Animeko 登录同一 Bangumi 账号即可互通追番进度。</p>
            </div>
          </details>
        '''
        backup_controls = '''
          <details class="backup-panel">
            <summary><span><small>Cloud Backup</small><strong>备份服务器</strong></span><b class="backup-state" data-backup-state data-state="idle">未测试</b></summary>
            <div class="backup-panel__body">
              <label class="backup-field"><span>服务器 API 地址</span><input id="backupServerUrl" type="text" placeholder="192.168.1.20:8787/api/backup" autocomplete="url"></label>
              <label class="backup-field"><span>访问令牌</span><input id="backupServerToken" type="password" placeholder="Bearer token" autocomplete="off"></label>
              <div class="backup-actions"><button class="backup-button" type="button" data-backup-test>测试连接</button><button class="backup-button" type="button" data-backup-upload>上传备份</button><button class="backup-button backup-button--secondary" type="button" data-backup-refresh>一键刷新数据</button></div>
              <p class="backup-message" data-backup-message role="status" aria-live="polite" data-state="info">填写地址和令牌后点击“测试连接”，确认能连上备份服务器再上传或刷新。</p>
            </div>
          </details>
        '''
        page = render_template(
            "index.html",
            {
                "TOTAL_COUNT": str(len(catalog)),
                "POSTER_CARDS": cards,
                "PRIVACY_CONTROLS": privacy_controls,
                "DEVICE_CONTROLS": device_controls,
                "BANGUMI_CONTROLS": bangumi_controls,
                "BACKUP_CONTROLS": backup_controls,
                "ANIMEKO_SUBSCRIPTION_URL": html.escape(
                    self.animeko_subscription_url(), quote=True
                ),
            },
        )
        self.respond_html(page, include_body=include_body)

    def render_anime_form(
        self,
        include_body: bool = True,
        values: dict[str, str] | None = None,
        error_message: str = "",
        mode: str = "create",
    ) -> None:
        page = render_anime_form_page(values or {}, error_message, mode=mode)
        self.respond_html(page, include_body=include_body)

    def render_anime_edit_form(self, slug: str, include_body: bool = True) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        self.render_anime_form(
            include_body=include_body,
            values=self.anime_to_form_values(self.with_device_links(anime)),
            mode="edit",
        )

    def render_detail(self, slug: str, include_body: bool = True) -> None:
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        bangumi_settings = load_bangumi_settings()
        bangumi_state = load_bangumi_subject_state(slug)
        page = render_template(
            "detail.html",
            {
                "TITLE": html.escape(anime["title"]),
                "SUBTITLE": html.escape(anime["subtitle"]),
                "RELEASE_INFO": html.escape(anime["release_info"]),
                "STUDIO": html.escape(anime["studio"]),
                "SYNOPSIS": html.escape(anime["synopsis"]),
                "PLAYBACK_SECTION": render_playback_section(anime),
                "BANGUMI_SECTION": render_bangumi_section(
                    anime, bangumi_settings, bangumi_state
                ),
                "EPISODE_SECTION": render_episode_section(
                    anime, bangumi_state=bangumi_state
                ),
                "POSTER_URL": (
                    asset_url(anime["poster_path"])
                    if anime.get("poster_path")
                    else local_placeholder_url(str(anime["title"]))
                ),
                "BACKDROP_URL": asset_url(anime["still_path"]) if anime.get("still_path") else "",
                "CAST_ITEMS": render_chip_list(anime["cast"], "cast"),
                "KEYWORD_ITEMS": render_chip_list(anime["keywords"], "keyword"),
                "SOURCE_ITEMS": render_source_list(anime["sources"]),
                "BACK_LINK": "/",
                "EDIT_LINK": f"/anime/{quote(anime['slug'])}/edit",
                "DELETE_ACTION": f"/anime/{quote(anime['slug'])}/delete",
                "DELETE_TITLE": html.escape(str(anime.get("title", slug)), quote=True),
            },
        )
        self.respond_html(page, include_body=include_body)


    def delete_anime_entry(self, slug: str) -> None:
        if not delete_anime(slug):
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        self.redirect("/", HTTPStatus.SEE_OTHER)


    def update_playback_url(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        form_data = self.read_form_data()
        playback_url = form_data.get("playback_url", [""])[0].strip()
        active_dev = self.active_device()
        if active_dev is not None:
            effective = self.with_device_links(anime)
            snapshot = extract_link_snapshot(effective)
            snapshot["playback_url"] = playback_url
            save_device_anime_link(int(active_dev["id"]), slug, snapshot)
        else:
            save_playback_url(slug, playback_url)
        self.redirect(f"/anime/{quote(slug)}", HTTPStatus.SEE_OTHER)

    def create_anime_entry(self) -> None:
        result = self.read_anime_form_record()
        values = result["values"]
        if result["error"]:
            self.render_anime_form(values=values, error_message=result["error"])
            return

        if anime_exists(values["slug"]):
            self.render_anime_form(
                values=values,
                error_message="该 slug 已存在，请换一个唯一标识。",
            )
            return

        create_anime(result["record"])
        self.redirect(f"/anime/{quote(values['slug'])}", HTTPStatus.SEE_OTHER)

    def update_anime_entry(self, slug: str) -> None:
        existing = get_anime(slug)
        if existing is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        result = self.read_anime_form_record(existing_slug=slug)
        values = result["values"]
        if result["error"]:
            self.render_anime_form(
                values=values,
                error_message=result["error"],
                mode="edit",
            )
            return

        active_dev = self.active_device()
        if active_dev is not None:
            # Update shared metadata on anime while isolating playback links/M3U8 to the active device.
            merged_for_main = dict(result["record"])
            main_snapshot = extract_link_snapshot(existing)
            merged_for_main.update(main_snapshot)
            update_anime(slug, merged_for_main)
            save_device_anime_link(int(active_dev["id"]), slug, extract_link_snapshot(result["record"]))
        else:
            update_anime(slug, result["record"])
        self.redirect(f"/anime/{quote(slug)}", HTTPStatus.SEE_OTHER)

    def read_anime_form_record(self, existing_slug: str | None = None) -> dict[str, Any]:
        form_data, uploaded_files = self.read_request_data()
        existing_anime = get_anime(existing_slug) if existing_slug else None
        if existing_anime is not None:
            existing_anime = self.with_device_links(existing_anime)

        def field(name: str, default: str = "") -> str:
            return form_data.get(name, [default])[0].strip()

        slug = existing_slug or field("slug")
        values = {
            "slug": slug,
            "title": field("title"),
            "subtitle": field("subtitle"),
            "release_info": field("release_info"),
            "studio": field("studio"),
            "poster_path": field("poster_path"),
            "still_path": field("still_path"),
            "playback_url": field("playback_url"),
            "resource_type": self.normalize_resource_type(field("resource_type", "link")),
            "url_list_text": field("url_list_text"),
            "playlist_name": field("playlist_name"),
            "playback_mode": self.normalize_playback_mode(field("playback_mode", "online")),
            "local_media_dir": field("local_media_dir"),
            "synopsis": field("synopsis"),
            "cast_text": field("cast_text"),
            "keyword_text": field("keyword_text"),
            "source_text": field("source_text"),
            "episode_count": field("episode_count", "0"),
            "episode_root_domain": field("episode_root_domain"),
            "episode_route": field("episode_route"),
            "episode_query_prefix": field("episode_query_prefix"),
            "episode_start_number": field("episode_start_number", "1"),
            "playlist_episode_offset": field("playlist_episode_offset", "0"),
            "episode_other": field("episode_other"),
            "bangumi_subject_id": field("bangumi_subject_id"),
        }
        if existing_slug:
            values["form_action"] = f"/anime/{quote(existing_slug)}/edit"

        poster_upload = uploaded_files.get("poster_file")
        still_upload = uploaded_files.get("still_file")
        playlist_upload = uploaded_files.get("playlist_file")

        if not values["slug"] or not values["title"]:
            return {"values": values, "record": None, "error": "slug 和番剧名为必填项。"}

        requires_images = (
            values["playback_mode"] != "local"
            and values["resource_type"] == "link"
        )
        if requires_images:
            if not values["poster_path"] and not self.has_uploaded_file(poster_upload):
                return {
                    "values": values,
                    "record": None,
                    "error": "请填写海报路径，或直接上传海报图片。",
                }

            if not values["still_path"] and not self.has_uploaded_file(still_upload):
                return {
                    "values": values,
                    "record": None,
                    "error": "请填写详情页剧照/背景图路径，或直接上传剧照图片。",
                }

        if values["playback_mode"] == "local":
            if resolve_media_directory(values["local_media_dir"]) is None:
                return {
                    "values": values,
                    "record": None,
                    "error": "本地播放模式需要填写允许媒体库内存在的番剧目录。",
                }

        try:
            episode_count = max(0, int(values["episode_count"] or "0"))
        except ValueError:
            episode_count = 0
        try:
            episode_start_number = int(values["episode_start_number"] or "1")
        except ValueError:
            episode_start_number = 1
        try:
            playlist_episode_offset = max(0, int(values["playlist_episode_offset"] or "0"))
        except ValueError:
            playlist_episode_offset = 0

        playlist_episodes: list[dict[str, str]] = []
        playlist_name = ""
        if values["resource_type"] in {"playlist", "url_list"}:
            if self.has_uploaded_file(playlist_upload):
                try:
                    playlist_name = str(playlist_upload.get("filename", "") or "")
                    playlist_episodes = parse_m3u8_upload(
                        playlist_name,
                        playlist_upload.get("data", b""),
                    )
                except ValueError as exc:
                    return {"values": values, "record": None, "error": str(exc)}
            elif values["resource_type"] == "url_list":
                try:
                    playlist_name = f"{values['title'] or values['slug']}.m3u8"
                    generated_playlist = convert_urls_to_m3u8(
                        values["url_list_text"], values["title"], playlist_episode_offset
                    )
                    playlist_episodes = parse_m3u8_upload(playlist_name, generated_playlist)
                except ValueError as exc:
                    return {"values": values, "record": None, "error": str(exc)}
            elif existing_anime and existing_anime.get("resource_type") == "playlist":
                playlist_name = str(existing_anime.get("playlist_name", "") or "")
                playlist_episodes = list(existing_anime.get("playlist_episodes", []))
            else:
                return {
                    "values": values,
                    "record": None,
                    "error": "请选择要导入的 .m3u8 文件。",
                }
            episode_count = len(playlist_episodes)

        try:
            poster_path = self.resolve_image_path(
                slug=values["slug"],
                field_name="poster_file",
                uploaded_file=poster_upload,
                fallback_path=values["poster_path"],
            )
            still_path = self.resolve_image_path(
                slug=values["slug"],
                field_name="still_file",
                uploaded_file=still_upload,
                fallback_path=values["still_path"],
            )
        except ValueError as exc:
            return {"values": values, "record": None, "error": str(exc)}

        try:
            bangumi_subject_id = parse_subject_id(values["bangumi_subject_id"])
        except ValueError as exc:
            return {"values": values, "record": None, "error": str(exc)}

        record = {
            "slug": values["slug"],
            "title": values["title"],
            "subtitle": values["subtitle"],
            "release_info": values["release_info"],
            "studio": values["studio"],
            "synopsis": values["synopsis"],
            "cast": self.parse_lines(values["cast_text"]),
            "keywords": self.parse_tag_lines(values["keyword_text"]),
            "poster_path": poster_path,
            "still_path": still_path,
            "sources": self.parse_sources(values["source_text"]),
            "playback_url": values["playback_url"],
            "playback_mode": values["playback_mode"],
            "local_media_dir": values["local_media_dir"],
            "episode_count": episode_count,
            "episode_root_domain": values["episode_root_domain"],
            "episode_route": values["episode_route"],
            "episode_query_prefix": values["episode_query_prefix"],
            "episode_start_number": episode_start_number,
            "playlist_episode_offset": playlist_episode_offset,
            "episode_other": values["episode_other"],
            "resource_type": "playlist" if values["resource_type"] in {"playlist", "url_list"} else values["resource_type"],
            "playlist_name": playlist_name or values["playlist_name"],
            "playlist_episodes": playlist_episodes,
            "last_played_episode": 0,
            "bangumi_subject_id": bangumi_subject_id,
        }
        return {"values": values, "record": record, "error": ""}

    def anime_to_form_values(self, anime: dict[str, Any]) -> dict[str, str]:
        sources = [
            f"{source.get('label', '')} | {source.get('url', '')}"
            for source in anime.get("sources", [])
        ]
        slug = str(anime["slug"])
        return {
            "form_action": f"/anime/{quote(slug)}/edit",
            "slug": slug,
            "title": str(anime.get("title", "")),
            "subtitle": str(anime.get("subtitle", "")),
            "release_info": str(anime.get("release_info", "")),
            "studio": str(anime.get("studio", "")),
            "poster_path": str(anime.get("poster_path", "")),
            "still_path": str(anime.get("still_path", "")),
            "playback_url": str(anime.get("playback_url", "")),
            "resource_type": self.normalize_resource_type(str(anime.get("resource_type", "link"))),
            "playlist_name": str(anime.get("playlist_name", "")),
            "playback_mode": self.normalize_playback_mode(str(anime.get("playback_mode", "online"))),
            "local_media_dir": str(anime.get("local_media_dir", "")),
            "synopsis": str(anime.get("synopsis", "")),
            "cast_text": "\n".join(anime.get("cast", [])),
            "keyword_text": "\n".join(anime.get("keywords", [])),
            "source_text": "\n".join(sources),
            "episode_count": str(anime.get("episode_count") or 0),
            "episode_root_domain": str(anime.get("episode_root_domain", "")),
            "episode_route": str(anime.get("episode_route", "")),
            "episode_query_prefix": str(anime.get("episode_query_prefix", "")),
            "episode_start_number": str(anime.get("episode_start_number") or 1),
            "playlist_episode_offset": str(anime.get("playlist_episode_offset") or 0),
            "episode_other": str(anime.get("episode_other", "")),
            "bangumi_subject_id": (
                str(int(anime.get("bangumi_subject_id") or 0))
                if int(anime.get("bangumi_subject_id") or 0) > 0
                else ""
            ),
        }

    def update_episode_config(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        form_data = self.read_form_data()

        def field(name: str) -> str:
            return form_data.get(name, [""])[0].strip()

        playback_mode = self.normalize_playback_mode(field("playback_mode") or "online")
        local_media_dir = field("local_media_dir")
        if playback_mode == "local" and resolve_media_directory(local_media_dir) is None:
            self.send_error(
                HTTPStatus.BAD_REQUEST,
                "Local media directory must exist under the configured media libraries",
            )
            return

        try:
            episode_count = max(0, int(field("episode_count") or "0"))
        except ValueError:
            episode_count = 0
        try:
            episode_start_number = int(field("episode_start_number") or "1")
        except ValueError:
            episode_start_number = 1

        active_dev = self.active_device()
        if active_dev is not None:
            snapshot = extract_link_snapshot(self.with_device_links(anime))
            snapshot.update(
                {
                    "episode_count": episode_count,
                    "episode_root_domain": field("episode_root_domain"),
                    "episode_route": field("episode_route"),
                    "episode_query_prefix": field("episode_query_prefix"),
                    "episode_start_number": episode_start_number,
                    "episode_other": field("episode_other"),
                    "playback_mode": playback_mode,
                    "local_media_dir": local_media_dir,
                }
            )
            save_device_anime_link(int(active_dev["id"]), slug, snapshot)
        else:
            save_episode_config(
                slug=slug,
                episode_count=episode_count,
                episode_root_domain=field("episode_root_domain"),
                episode_route=field("episode_route"),
                episode_query_prefix=field("episode_query_prefix"),
                episode_start_number=episode_start_number,
                episode_other=field("episode_other"),
                playback_mode=playback_mode,
                local_media_dir=local_media_dir,
            )
        self.redirect(f"/anime/{quote(slug)}", HTTPStatus.SEE_OTHER)

    def update_episode_progress(self, slug: str) -> None:
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        is_local = anime.get("playback_mode") == "local"
        is_playlist = anime.get("resource_type") == "playlist"
        if not is_local and not is_playlist:
            self.send_error(HTTPStatus.BAD_REQUEST, "Episode progress is only available for local or playlist playback")
            return

        form_data = self.read_form_data()

        try:
            episode_number = int(form_data.get("episode_number", ["0"])[0])
        except ValueError:
            episode_number = 0
        if episode_number <= 0:
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid episode number")
            return
        if is_local:
            if episode_file_for_number(str(anime.get("local_media_dir", "") or ""), episode_number) is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Local episode not found")
                return
        elif episode_number > len(anime.get("playlist_episodes", [])):
            self.send_error(HTTPStatus.NOT_FOUND, "Playlist episode not found")
            return

        try:
            position_seconds = float(form_data.get("position_seconds", ["0"])[0])
        except ValueError:
            position_seconds = 0.0
        try:
            duration_seconds = float(form_data.get("duration_seconds", ["0"])[0])
        except ValueError:
            duration_seconds = 0.0
        try:
            watched_seconds = float(form_data.get("watched_seconds", ["0"])[0])
        except ValueError:
            watched_seconds = 0.0
        completed = form_data.get("completed", ["0"])[0] == "1"
        if duration_seconds > 0 and position_seconds / duration_seconds >= AUTO_COMPLETE_RATIO:
            completed = True

        save_episode_progress(
            slug=slug,
            episode_number=episode_number,
            position_seconds=position_seconds,
            duration_seconds=duration_seconds,
            completed=completed,
        )
        if watched_seconds >= 600:
            record_playback_activity(slug)
        if completed:
            self._schedule_bangumi_episode_push(slug, anime, episode_number)
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _read_json_body(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0") or 0)
        if content_length <= 0:
            return {}
        raw = self.rfile.read(content_length).decode("utf-8")
        if not raw.strip():
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象。")
        return data

    def _bangumi_client_from_settings(self) -> tuple[BangumiClient, dict[str, Any]]:
        settings = load_bangumi_settings()
        token = str(settings.get("access_token", "") or "").strip()
        if not token:
            raise BangumiError("请先在首页右上角「Bangumi」面板配置 Personal Access Token。", status=401)
        client = BangumiClient(
            access_token=token,
            user_agent=str(settings.get("user_agent", "") or ""),
        )
        return client, settings

    def _bangumi_ensure_username(
        self, client: BangumiClient, settings: dict[str, Any]
    ) -> str:
        username = str(settings.get("username", "") or "").strip()
        if username:
            return username
        me = client.get_me()
        username = str(me.get("username", "") or "").strip()
        nickname = str(me.get("nickname", "") or username).strip()
        save_bangumi_settings(
            access_token=str(settings.get("access_token", "") or ""),
            username=username,
            nickname=nickname,
            user_agent=str(settings.get("user_agent", "") or ""),
            auto_sync=bool(settings.get("auto_sync", True)),
        )
        return username

    def _serialize_bangumi_state(self, state: dict[str, Any]) -> dict[str, Any]:
        collection_type = int(state.get("collection_type", 0) or 0)
        episodes = state.get("episodes", [])
        if not isinstance(episodes, list):
            episodes = []
        return {
            "subject_id": int(state.get("subject_id", 0) or 0),
            "collection_type": collection_type,
            "collection_label": COLLECTION_STATUS_LABELS.get(collection_type, "未收藏"),
            "ep_status": int(state.get("ep_status", 0) or 0),
            "total_episodes": int(state.get("total_episodes", 0) or 0),
            "subject_name": str(state.get("subject_name", "") or ""),
            "synced_at": float(state.get("synced_at", 0.0) or 0.0),
            "watched_episodes": sorted(
                {
                    int(float(ep.get("ep") or ep.get("sort") or 0))
                    for ep in episodes
                    if isinstance(ep, dict)
                    and int(ep.get("status", 0) or 0) == 2
                    and float(ep.get("ep") or ep.get("sort") or 0) > 0
                    and float(ep.get("ep") or ep.get("sort") or 0).is_integer()
                }
            ),
        }

    def _push_bangumi_watched_episode(
        self,
        slug: str,
        subject_id: int,
        target_episode_number: int,
    ) -> dict[str, Any]:
        client, settings = self._bangumi_client_from_settings()
        username = self._bangumi_ensure_username(client, settings)
        state = pull_subject_state(client, username, subject_id)
        if int(state.get("collection_type", 0) or 0) == 0:
            client.set_collection_status(subject_id, 3)
            state["collection_type"] = 3
        episode = find_episode_by_number(state.get("episodes", []), target_episode_number)
        if episode is None:
            raise BangumiError(
                f"在 Bangumi 条目 #{subject_id} 中未找到第 {target_episode_number} 集。",
                status=404,
            )
        if int(episode.get("status", 0) or 0) != 2:
            client.set_episode_status(int(episode["id"]), 2)
            episode["status"] = 2
        episodes = state.get("episodes", [])
        state["ep_status"] = compute_watched_count(episodes)
        if (
            episodes
            and state["ep_status"] == len(episodes)
            and int(state.get("collection_type", 0) or 0) != 2
        ):
            client.set_collection_status(subject_id, 2)
            state["collection_type"] = 2
        state["synced_at"] = time.time()
        save_bangumi_subject_state(slug, state)
        return state

    def _schedule_bangumi_episode_push(
        self,
        slug: str,
        anime: dict[str, Any],
        episode_number: int,
    ) -> None:
        subject_id = int(anime.get("bangumi_subject_id", 0) or 0)
        if subject_id <= 0:
            return
        settings = load_bangumi_settings()
        if not settings.get("access_token") or not settings.get("auto_sync"):
            return
        target_episode = display_episode_number(anime, episode_number)
        cached = load_bangumi_subject_state(slug)
        if cached and int(cached.get("subject_id", 0) or 0) == subject_id:
            cached_ep = find_episode_by_number(cached.get("episodes", []), target_episode)
            if cached_ep is not None and int(cached_ep.get("status", 0) or 0) == 2:
                return
        key = (slug, subject_id, target_episode)
        with _BGM_PUSH_IN_FLIGHT_LOCK:
            if key in _BGM_PUSH_IN_FLIGHT:
                return
            _BGM_PUSH_IN_FLIGHT.add(key)

        def worker() -> None:
            try:
                self._push_bangumi_watched_episode(slug, subject_id, target_episode)
            except Exception:
                return
            finally:
                with _BGM_PUSH_IN_FLIGHT_LOCK:
                    _BGM_PUSH_IN_FLIGHT.discard(key)

        threading.Thread(target=worker, daemon=True).start()

    def get_bangumi_settings(self) -> None:
        settings = load_bangumi_settings()
        token = str(settings.get("access_token", "") or "")
        self.respond_json(
            {
                "configured": bool(token),
                "username": str(settings.get("username", "") or ""),
                "nickname": str(settings.get("nickname", "") or ""),
                "user_agent": str(settings.get("user_agent", "") or ""),
                "auto_sync": bool(settings.get("auto_sync", True)),
                "token_hint": format_token_hint(token),
                "updated_at": float(settings.get("updated_at", 0.0) or 0.0),
            }
        )

    def save_bangumi_settings_route(self) -> None:
        try:
            body = self._read_json_body()
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "请求数据无效"}, HTTPStatus.BAD_REQUEST)
            return

        current = load_bangumi_settings()
        raw_token = str(body.get("access_token", "") or "").strip()
        token = raw_token or str(current.get("access_token", "") or "").strip()
        user_agent = str(body.get("user_agent", current.get("user_agent", "")) or "").strip()
        auto_sync = bool(body.get("auto_sync", current.get("auto_sync", True)))
        if not token:
            self.respond_json({"error": "请填写 Bangumi Personal Access Token。"}, HTTPStatus.BAD_REQUEST)
            return

        try:
            client = BangumiClient(access_token=token, user_agent=user_agent)
            me = client.get_me()
        except BangumiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.status == 401 else HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return

        username = str(me.get("username", "") or "").strip()
        nickname = str(me.get("nickname", "") or username).strip()
        save_bangumi_settings(
            access_token=token,
            username=username,
            nickname=nickname,
            user_agent=user_agent,
            auto_sync=auto_sync,
        )
        self.respond_json(
            {
                "ok": True,
                "configured": True,
                "username": username,
                "nickname": nickname,
                "user_agent": user_agent,
                "auto_sync": auto_sync,
                "token_hint": format_token_hint(token),
            }
        )

    def clear_bangumi_settings_route(self) -> None:
        clear_bangumi_settings()
        self.respond_json({"ok": True, "configured": False})

    def search_bangumi_subjects(self) -> None:
        keyword = parse_qs(urlparse(self.path).query).get("q", [""])[0].strip()
        if not keyword:
            self.respond_json({"results": []})
            return
        try:
            client, _ = self._bangumi_client_from_settings()
            results = client.search_anime(keyword, limit=8)
        except BangumiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.status == 401 else HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return
        self.respond_json({"results": results})

    def bind_anime_bangumi(self, slug: str) -> None:
        if get_anime(slug) is None:
            self.respond_json({"error": "未找到对应番剧。"}, HTTPStatus.NOT_FOUND)
            return
        try:
            body = self._read_json_body()
            subject_id = parse_subject_id(body.get("subject_id", ""))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "条目 ID 无效"}, HTTPStatus.BAD_REQUEST)
            return

        set_anime_bangumi_subject_id(slug, subject_id)
        if subject_id <= 0:
            delete_bangumi_subject_state(slug)
            self.respond_json({"ok": True, "subject_id": 0, "state": None})
            return

        try:
            client, settings = self._bangumi_client_from_settings()
            username = self._bangumi_ensure_username(client, settings)
            state = pull_subject_state(client, username, subject_id)
            save_bangumi_subject_state(slug, state)
        except BangumiError as exc:
            self.respond_json(
                {
                    "ok": True,
                    "subject_id": subject_id,
                    "state": None,
                    "warning": f"已保存条目 ID {subject_id}，但拉取进度失败：{exc}",
                }
            )
            return

        self.respond_json(
            {
                "ok": True,
                "subject_id": subject_id,
                "state": self._serialize_bangumi_state(state),
            }
        )

    def sync_anime_bangumi(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.respond_json({"error": "未找到对应番剧。"}, HTTPStatus.NOT_FOUND)
            return
        subject_id = int(anime.get("bangumi_subject_id", 0) or 0)
        if subject_id <= 0:
            self.respond_json({"error": "该番剧尚未绑定 Bangumi 条目。"}, HTTPStatus.BAD_REQUEST)
            return

        try:
            client, settings = self._bangumi_client_from_settings()
            username = self._bangumi_ensure_username(client, settings)
            state = pull_subject_state(client, username, subject_id)
            save_bangumi_subject_state(slug, state)
        except BangumiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.status == 401 else HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return

        self.respond_json(
            {
                "ok": True,
                "state": self._serialize_bangumi_state(state),
            }
        )

    def sync_all_bangumi_subjects(self) -> None:
        try:
            client, settings = self._bangumi_client_from_settings()
            username = self._bangumi_ensure_username(client, settings)
        except BangumiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.status == 401 else HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return

        bound_entries = [
            anime
            for anime in load_catalog()
            if int(anime.get("bangumi_subject_id", 0) or 0) > 0
        ]
        synced = 0
        errors: list[str] = []
        for index, anime in enumerate(bound_entries):
            if index > 0:
                time.sleep(0.15)
            slug = str(anime["slug"])
            subject_id = int(anime["bangumi_subject_id"])
            try:
                state = pull_subject_state(client, username, subject_id)
                save_bangumi_subject_state(slug, state)
                synced += 1
            except BangumiError as exc:
                errors.append(f"{anime.get('title', slug)}：{exc}")

        self.respond_json(
            {
                "ok": True,
                "total": len(bound_entries),
                "synced": synced,
                "failed": len(errors),
                "errors": errors,
            }
        )

    def update_anime_bangumi_status(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.respond_json({"error": "未找到对应番剧。"}, HTTPStatus.NOT_FOUND)
            return
        subject_id = int(anime.get("bangumi_subject_id", 0) or 0)
        if subject_id <= 0:
            self.respond_json({"error": "该番剧尚未绑定 Bangumi 条目。"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            body = self._read_json_body()
            collection_type = int(body.get("type", 0))
            if collection_type not in (1, 2, 3, 4, 5):
                raise ValueError("收藏状态无效，请选择想看/在看/看过/搁置/抛弃。")
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "参数无效"}, HTTPStatus.BAD_REQUEST)
            return

        try:
            client, settings = self._bangumi_client_from_settings()
            username = self._bangumi_ensure_username(client, settings)
            client.set_collection_status(subject_id, collection_type)
            state = pull_subject_state(client, username, subject_id)
            save_bangumi_subject_state(slug, state)
        except BangumiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.status == 401 else HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return

        self.respond_json(
            {
                "ok": True,
                "state": self._serialize_bangumi_state(state),
            }
        )

    def batch_update_local_episodes(self, slug: str) -> None:
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.respond_json({"error": "未找到对应番剧。"}, HTTPStatus.NOT_FOUND)
            return
        is_local = anime.get("playback_mode") == "local"
        is_playlist = anime.get("resource_type") == "playlist"
        if not is_local and not is_playlist:
            self.respond_json({"error": "仅本地媒体或播放列表模式支持批量更新本地观看状态。"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            body = self._read_json_body()
            raw_numbers = body.get("episode_numbers", [])
            if not isinstance(raw_numbers, list):
                raise ValueError("episode_numbers 必须是整数数组。")
            episode_numbers = sorted({int(item) for item in raw_numbers if int(item) > 0})
            if not episode_numbers:
                raise ValueError("请至少选择一集。")
            completed = bool(body.get("completed", True))
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "参数无效"}, HTTPStatus.BAD_REQUEST)
            return

        total_eps = (
            len(list_video_files(str(anime.get("local_media_dir", "") or "")))
            if is_local
            else len(anime.get("playlist_episodes", []))
        )
        valid_numbers = [num for num in episode_numbers if num <= total_eps]
        if not valid_numbers:
            self.respond_json({"error": "所选集数超出可用剧集范围。"}, HTTPStatus.BAD_REQUEST)
            return
        batch_set_episode_completed(slug, valid_numbers, completed=completed)
        if completed:
            record_playback_activity(slug)
        self.respond_json(
            {
                "ok": True,
                "episode_numbers": valid_numbers,
                "completed": completed,
            }
        )

    def update_anime_bangumi_episode(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.respond_json({"error": "未找到对应番剧。"}, HTTPStatus.NOT_FOUND)
            return
        subject_id = int(anime.get("bangumi_subject_id", 0) or 0)
        if subject_id <= 0:
            self.respond_json({"error": "该番剧尚未绑定 Bangumi 条目。"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            body = self._read_json_body()
            ep_status_type = int(body.get("status", 2))
            if ep_status_type not in (0, 1, 2, 3):
                raise ValueError("单集状态无效。")
            mode = str(body.get("mode", "single") or "single")
            if mode not in {"single", "upto", "selected", "range", "all"}:
                raise ValueError("不支持的标记模式。")

            episode_number = 0
            selected_numbers: list[int] = []
            start_episode = 0
            end_episode = 0

            if mode in {"single", "upto"}:
                episode_number = int(body.get("episode_number", 0))
                if episode_number <= 0:
                    raise ValueError("集数必须为大于 0 的整数。")
            elif mode == "selected":
                raw_numbers = body.get("episode_numbers", [])
                if not isinstance(raw_numbers, list):
                    raise ValueError("请选择要标记的集数。")
                selected_numbers = sorted({int(item) for item in raw_numbers if int(item) > 0})
                if not selected_numbers:
                    raise ValueError("请至少选择一集。")
            elif mode == "range":
                start_episode = int(body.get("start_episode", 0))
                end_episode = int(body.get("end_episode", 0))
                if start_episode <= 0 or end_episode <= 0:
                    raise ValueError("起止集数必须为大于 0 的整数。")
                if start_episode > end_episode:
                    start_episode, end_episode = end_episode, start_episode
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "参数无效"}, HTTPStatus.BAD_REQUEST)
            return

        try:
            client, settings = self._bangumi_client_from_settings()
            username = self._bangumi_ensure_username(client, settings)
            state = pull_subject_state(client, username, subject_id)
            if int(state.get("collection_type", 0) or 0) == 0 and ep_status_type != 0:
                client.set_collection_status(subject_id, 3)
                state["collection_type"] = 3

            episodes = state.get("episodes", [])
            targets: list[dict[str, Any]] = []
            latest_ep = 0

            if mode == "upto":
                targets = find_episodes_up_to(episodes, episode_number)
                if not targets:
                    raise BangumiError(
                        f"在 Bangumi 条目 #{subject_id} 中未找到第 1~{episode_number} 集。",
                        status=404,
                    )
                latest_ep = episode_number
            elif mode == "range":
                targets = [
                    ep
                    for ep in find_episodes_up_to(episodes, end_episode)
                    if float(ep.get("ep") or ep.get("sort") or 0) >= float(start_episode)
                ]
                if not targets:
                    raise BangumiError(
                        f"在 Bangumi 条目 #{subject_id} 中未找到第 {start_episode}~{end_episode} 集。",
                        status=404,
                    )
                latest_ep = end_episode
            elif mode == "selected":
                for num in selected_numbers:
                    matched = find_episode_by_number(episodes, num)
                    if matched is not None and matched not in targets:
                        targets.append(matched)
                if not targets:
                    raise BangumiError(
                        f"在 Bangumi 条目 #{subject_id} 中未找到所选集数。",
                        status=404,
                    )
                latest_ep = max(selected_numbers)
            elif mode == "all":
                targets = [ep for ep in episodes if int(ep.get("id", 0) or 0) > 0]
                if not targets:
                    raise BangumiError(
                        f"在 Bangumi 条目 #{subject_id} 中未找到可标记的正篇剧集。",
                        status=404,
                    )
                latest_nums = [
                    int(float(ep.get("ep") or ep.get("sort") or 0))
                    for ep in targets
                    if float(ep.get("ep") or ep.get("sort") or 0) > 0
                ]
                latest_ep = max(latest_nums) if latest_nums else 0
            else:
                target = find_episode_by_number(episodes, episode_number)
                if target is None:
                    raise BangumiError(
                        f"在 Bangumi 条目 #{subject_id} 中未找到第 {episode_number} 集。",
                        status=404,
                    )
                client.set_episode_status(int(target["id"]), ep_status_type)
                target["status"] = ep_status_type
                latest_ep = episode_number

            if mode != "single":
                target_ids = [int(ep["id"]) for ep in targets]
                client.batch_set_episode_status(subject_id, target_ids, ep_status_type)
                target_id_set = set(target_ids)
                for ep in episodes:
                    if int(ep["id"]) in target_id_set:
                        ep["status"] = ep_status_type

            state["ep_status"] = compute_watched_count(episodes)
            # Promote collection status to "看过" (2) when all main episodes are marked watched.
            if (
                ep_status_type == 2
                and episodes
                and state["ep_status"] == len(episodes)
                and int(state.get("collection_type", 0) or 0) != 2
            ):
                client.set_collection_status(subject_id, 2)
                state["collection_type"] = 2
            state["synced_at"] = time.time()
            save_bangumi_subject_state(slug, state)
            if ep_status_type == 2 and latest_ep > 0:
                record_last_played_episode(slug, latest_ep)
                record_playback_activity(slug)
        except BangumiError as exc:
            if exc.status == 404:
                status = HTTPStatus.NOT_FOUND
            elif exc.status == 401:
                status = HTTPStatus.UNAUTHORIZED
            else:
                status = HTTPStatus.BAD_GATEWAY
            self.respond_json({"error": str(exc)}, status)
            return

        self.respond_json(
            {
                "ok": True,
                "updated_count": 1 if mode == "single" else len(targets),
                "state": self._serialize_bangumi_state(state),
            }
        )

    def _device_cookie_header(self, device_id: int) -> str:
        if device_id > 0:
            return f"{DEVICE_COOKIE_NAME}={device_id}; Path=/; SameSite=Lax; Max-Age={DEVICE_COOKIE_MAX_AGE}"
        return f"{DEVICE_COOKIE_NAME}=; Path=/; SameSite=Lax; Max-Age=0"

    def list_devices_route(self) -> None:
        devices = load_device_profiles()
        active_dev = self.active_device()
        self.respond_json(
            {
                "devices": devices,
                "active_device_id": int(active_dev["id"]) if active_dev else 0,
                "active_device_name": str(active_dev["name"]) if active_dev else "",
            }
        )

    def save_device_route(self) -> None:
        try:
            body = self._read_json_body()
            name = str(body.get("name", "") or "").strip()
            raw_id = body.get("id")
            device_id = int(raw_id) if raw_id not in (None, "", 0, "0") else None
            existed = False
            if device_id is None:
                existed = any(d["name"] == name for d in load_device_profiles())
            profile = save_device_profile(name=name, device_id=device_id)
            if device_id is None and not existed:
                # Snapshot the current anime links/M3U8 as this new device's initial backup.
                snapshot_records = [self.with_device_links(a) for a in load_catalog()]
                sync_all_device_anime_links(int(profile["id"]), snapshot_records)
                profile = get_device_profile(int(profile["id"])) or profile
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "设备参数无效"}, HTTPStatus.BAD_REQUEST)
            return

        payload = json.dumps(
            {
                "ok": True,
                "device": profile,
                "devices": load_device_profiles(),
                "active_device_id": int(profile["id"]),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", self._device_cookie_header(int(profile["id"])))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def sync_device_route(self) -> None:
        try:
            body = self._read_json_body()
            raw_id = body.get("id")
            device_id = int(raw_id) if raw_id not in (None, "", 0, "0") else self.active_device_id()
            if device_id <= 0:
                raise ValueError("请先选择一个设备，再点击同步。")
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "设备 ID 无效"}, HTTPStatus.BAD_REQUEST)
            return

        profile = get_device_profile(device_id)
        if profile is None:
            self.respond_json({"error": "未找到对应设备。"}, HTTPStatus.NOT_FOUND)
            return
        # Save the effective playback links/M3U8 of every anime into this device's backup snapshot.
        saved_map = load_all_device_anime_links(device_id)
        records = [
            merge_device_links(anime, saved_map.get(str(anime["slug"])))
            for anime in load_catalog()
        ]
        synced_count = sync_all_device_anime_links(device_id, records)
        updated_profile = get_device_profile(device_id)
        self.respond_json(
            {
                "ok": True,
                "device": updated_profile,
                "synced_count": synced_count,
                "devices": load_device_profiles(),
            }
        )

    def select_device_route(self) -> None:
        try:
            body = self._read_json_body()
            raw_id = body.get("id", 0)
            device_id = int(raw_id) if raw_id not in (None, "") else 0
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "设备 ID 无效"}, HTTPStatus.BAD_REQUEST)
            return

        profile = get_device_profile(device_id) if device_id > 0 else None
        if device_id > 0 and profile is None:
            self.respond_json({"error": "未找到对应设备。"}, HTTPStatus.NOT_FOUND)
            return
        selected_id = int(profile["id"]) if profile else 0
        payload = json.dumps(
            {
                "ok": True,
                "active_device_id": selected_id,
                "active_device_name": str(profile["name"]) if profile else "",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Set-Cookie", self._device_cookie_header(selected_id))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def delete_device_route(self) -> None:
        try:
            body = self._read_json_body()
            device_id = int(body.get("id", 0))
            if device_id <= 0:
                raise ValueError("设备 ID 无效。")
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond_json({"error": str(exc) or "设备 ID 无效"}, HTTPStatus.BAD_REQUEST)
            return

        was_active = self.active_device_id() == device_id
        deleted = delete_device_profile(device_id)
        if not deleted:
            self.respond_json({"error": "未找到要删除的设备。"}, HTTPStatus.NOT_FOUND)
            return
        payload = json.dumps(
            {
                "ok": True,
                "devices": load_device_profiles(),
                "active_device_id": 0 if was_active else self.active_device_id(),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if was_active:
            self.send_header("Set-Cookie", self._device_cookie_header(0))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def export_backup(self) -> None:
        try:
            payload = export_user_data()
        except Exception as exc:  # 兜底：返回可读错误，避免前端只看到连接中断
            traceback.print_exc()
            self.respond_json(
                {"error": f"读取本地数据失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
            )
            return
        self.respond_json(payload)

    def import_backup(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("application/json"):
            self.respond_json({"error": "请使用 application/json 提交备份"}, HTTPStatus.BAD_REQUEST)
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0") or 0)
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            count = import_user_data(payload)
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            self.respond_json({"error": str(exc) or "备份数据无效"}, HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:  # 兜底：返回可读错误，避免前端只看到连接中断
            traceback.print_exc()
            self.respond_json(
                {"error": f"写入本地数据失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
            )
            return
        self.respond_json({"ok": True, "anime_count": count})

    def export_catalog(self) -> None:
        try:
            archive_bytes, anime_count, image_count = export_catalog_archive()
        except Exception as exc:
            traceback.print_exc()
            self.respond_json(
                {"error": f"导出番剧资料压缩包失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
            )
            return
        filename = f"anime-vault-{time.strftime('%Y-%m-%d')}.zip"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(archive_bytes)))
        self.send_header("X-Anime-Count", str(anime_count))
        self.send_header("X-Image-Count", str(image_count))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(archive_bytes)

    def import_catalog(self) -> None:
        raw_content_type = self.headers.get("Content-Type", "")
        media_type = raw_content_type.split(";", 1)[0].strip().lower()
        try:
            content_length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            self.respond_json({"error": "请求大小无效"}, HTTPStatus.BAD_REQUEST)
            return
        if content_length <= 0:
            self.respond_json({"error": "请选择有效的 .zip 压缩包文件"}, HTTPStatus.BAD_REQUEST)
            return
        if content_length > MAX_CATALOG_ARCHIVE_BYTES:
            self.respond_json(
                {"error": f"压缩包体积超过 {MAX_CATALOG_ARCHIVE_BYTES // (1024 * 1024)} MiB 限制"},
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return

        if media_type == "multipart/form-data":
            _, uploaded_files = self.read_multipart_form_data()
            uploaded = uploaded_files.get("file") or next(iter(uploaded_files.values()), None)
            archive_bytes = uploaded.get("data", b"") if uploaded else b""
        elif media_type in ZIP_CONTENT_TYPES:
            archive_bytes = self.rfile.read(content_length)
        else:
            self.respond_json(
                {"error": "请使用 .zip 压缩包上传番剧资料（application/zip 或 multipart/form-data）"},
                HTTPStatus.BAD_REQUEST,
            )
            return

        try:
            anime_count, image_count = import_catalog_archive(archive_bytes)
        except (ValueError, TypeError) as exc:
            self.respond_json({"error": str(exc) or "压缩包数据无效"}, HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:
            traceback.print_exc()
            self.respond_json(
                {"error": f"写入本地数据失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
            )
            return
        self.respond_json({"ok": True, "anime_count": anime_count, "image_count": image_count})

    def play_online_entry(self, slug: str) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        anime = self.with_device_links(anime)
        if anime.get("playback_mode") == "local":
            self.send_error(HTTPStatus.NOT_FOUND, "Online playback is not configured")
            return

        playback_url = str(anime.get("playback_url", "") or "").strip()
        if not playback_url:
            self.send_error(HTTPStatus.BAD_REQUEST, "Playback URL is not configured")
            return

        record_playback_activity(slug)
        self.redirect(playback_url, HTTPStatus.FOUND)

    def play_episode(self, slug: str, episode_number: int) -> None:
        anime = get_anime(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        anime = self.with_device_links(anime)

        episode_count = int(anime.get("episode_count") or 0)
        if episode_number <= 0 or episode_number > episode_count:
            self.send_error(HTTPStatus.NOT_FOUND, "Episode not found")
            return

        target_url = compose_episode_url(anime, episode_number)
        if not target_url.strip():
            self.send_error(HTTPStatus.BAD_REQUEST, "Episode URL is not configured")
            return

        record_last_played_episode(slug, episode_number)
        record_playback_activity(slug)

        # 对于 playlist 类型的资源，渲染内嵌播放器页面
        if anime.get("resource_type") == "playlist":
            title = html.escape(str(anime.get("title", slug)))
            ep_title = html.escape(
                f"第 {display_episode_number(anime, episode_number)} 集"
            )
            video_url = html.escape(target_url, quote=True)
            prev_link = ""
            next_link = ""
            if episode_number > 1:
                prev_link = f'<a href="/anime/{quote(slug)}/episode/{episode_number - 1}" class="nav-link">⬅ 上一集</a>'
            if episode_number < episode_count:
                next_link = f'<a href="/anime/{quote(slug)}/episode/{episode_number + 1}" class="nav-link">下一集 ➡</a>'

            storage_key = html.escape(f"av_progress_{slug}_{episode_number}", quote=True)
            saved_ep = load_episode_progress(slug).get(episode_number, {})
            resume_pos = f"{float(saved_ep.get('position_seconds', 0.0)):.3f}"
            resume_dur = f"{float(saved_ep.get('duration_seconds', 0.0)):.3f}"
            resume_done = "1" if saved_ep.get("completed") else "0"
            progress_url = html.escape(f"/anime/{quote(slug)}/episodes/progress", quote=True)
            player_stage = render_video_player_stage(
                target_url,
                include_episode_nav=False,
                autoplay=True,
                video_id="video-player",
            )
            page = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{ep_title} - {title} - Anime Vault</title>
  <link rel="stylesheet" href="/static/styles.css?v=20261226-auto85">
  <script defer src="/static/app.js?v=20261226-auto85"></script>
  <style>
    .playlist-player-shell {{
      width: min(1240px, calc(100% - 32px));
      margin: 0 auto;
      padding: 20px 0 56px;
      display: grid;
      gap: 20px;
    }}
    .playlist-player-card {{
      padding: 18px;
      border: 1px solid var(--line);
      border-radius: var(--radius-xl);
      background: rgba(18, 22, 34, 0.85);
      box-shadow: var(--shadow-lg);
      display: grid;
      gap: 16px;
    }}
    .playlist-player-head {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .playlist-player-head h1 {{
      margin: 0;
      font-size: clamp(1.15rem, 2.2vw, 1.55rem);
      font-weight: 800;
      color: var(--ink);
    }}
    .nav-links {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
    }}
    .nav-link {{
      display: inline-flex;
      align-items: center;
      min-height: 36px;
      padding: 0 14px;
      border: 1px solid var(--line-strong);
      border-radius: var(--radius-sm);
      background: rgba(255, 255, 255, 0.05);
      color: var(--ink);
      font-size: 0.84rem;
      font-weight: 700;
      transition: background-color 150ms ease, border-color 150ms ease;
    }}
    .nav-link:hover {{
      background: rgba(244, 63, 94, 0.16);
      border-color: rgba(244, 63, 94, 0.55);
    }}
    .episode-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(76px, 1fr));
      gap: 8px;
    }}
    .ep-btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 38px;
      padding: 0 12px;
      border: 1px solid var(--line);
      border-radius: var(--radius-sm);
      background: var(--surface);
      color: var(--ink-soft);
      font-size: 0.84rem;
      font-weight: 750;
      font-variant-numeric: tabular-nums;
      transition: all 140ms ease;
    }}
    .ep-btn:hover {{
      border-color: rgba(244, 63, 94, 0.55);
      color: var(--ink);
      background: var(--surface-2);
    }}
    .ep-btn.active {{
      border-color: transparent;
      background: linear-gradient(135deg, var(--accent), var(--accent-strong));
      color: #fff;
      box-shadow: 0 6px 18px rgba(244, 63, 94, 0.34);
    }}
  </style>
</head>
<body>
  <div class="playlist-player-shell">
    <header class="detail-nav">
      <a class="back-link" href="/anime/{quote(slug)}">← 返回详情页</a>
      <p class="eyebrow">PLAYLIST PLAYER</p>
    </header>
    <main class="playlist-player-card">
      <div class="playlist-player-head">
        <h1>{title} · {ep_title}</h1>
        <div class="nav-links">
          {prev_link}
          {next_link}
        </div>
      </div>
      <div class="local-player playlist-player" data-playlist-player data-storage-key="{storage_key}" data-progress-url="{progress_url}" data-episode-number="{episode_number}" data-resume-position="{resume_pos}" data-resume-duration="{resume_dur}" data-resume-completed="{resume_done}">
        {player_stage}
      </div>
      <div class="episode-grid">
'''
            for i in range(1, episode_count + 1):
                active = "active" if i == episode_number else ""
                display_episode = display_episode_number(anime, i)
                page += '<a href="/anime/' + quote(slug) + '/episode/' + str(i) + '" class="ep-btn ' + active + '">' + str(display_episode) + '</a>'
            page += '''    </div>
    </main>
  </div>
</body>
</html>'''
            self.respond_html(page)
            return

        self.redirect(target_url, HTTPStatus.FOUND)


    def _stream_local_episode_file(
        self,
        anime: dict[str, Any],
        slug: str,
        episode_number: int,
        *,
        include_body: bool = True,
        record_activity: bool = False,
    ) -> None:
        target_path = episode_file_for_number(
            str(anime.get("local_media_dir", "") or ""), episode_number
        )
        if target_path is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Local episode not found")
            return

        def on_playback_started() -> None:
            record_last_played_episode(slug, episode_number)
            if record_activity:
                record_playback_activity(slug)

        self.respond_video_file(
            target_path,
            include_body=include_body,
            on_playback_started=on_playback_started,
        )

    def stream_local_episode(
        self, slug: str, episode_number: int, include_body: bool = True
    ) -> None:
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        if anime.get("playback_mode") != "local":
            self.send_error(HTTPStatus.NOT_FOUND, "Local playback is not configured")
            return

        self._stream_local_episode_file(
            anime,
            slug,
            episode_number,
            include_body=include_body,
            record_activity=self.animeko_token_present(),
        )

    def serve_mpv_playlist(
        self, slug: str, episode_number: int, include_body: bool = True
    ) -> None:
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return
        if anime.get("playback_mode") != "local":
            self.send_error(HTTPStatus.NOT_FOUND, "Local playback is not configured")
            return

        target_path = episode_file_for_number(
            str(anime.get("local_media_dir", "") or ""), episode_number
        )
        if target_path is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Local episode not found")
            return

        if include_body:
            record_last_played_episode(slug, episode_number)
        base_url = f"http://{self.headers.get('Host', '127.0.0.1:8000')}"
        media_url = f"{base_url}/anime/{quote(slug)}/local-episode/{episode_number}"
        title = f"{anime.get('title', slug)} - 第 {episode_number} 集"
        playlist = f"#EXTM3U\n#EXTINF:-1,{title}\n{media_url}\n"
        payload = playlist.encode("utf-8")
        filename = f"{self.slug_to_filename(slug)}-{episode_number:02d}.m3u"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if include_body:
            self.wfile.write(payload)

    def download_m3u8(self, slug: str, include_body: bool = True) -> None:
        """Generate and return an M3U8 playlist for the given anime entry.
        Supports `playlist` resource_type and `local` playback_mode. Other types
        will return a 400 response.
        """
        anime = self.get_catalog_entry(slug)
        if anime is None:
            self.send_error(HTTPStatus.NOT_FOUND, "Anime not found")
            return

        # Playlist-based entries: reconstruct original m3u8 from stored episodes
        if anime.get("resource_type") == "playlist":
            episodes = list(anime.get("playlist_episodes", []))
            if not episodes:
                self.send_error(HTTPStatus.NOT_FOUND, "Playlist is empty")
                return
            lines = ["#EXTM3U"]
            for ep in episodes:
                title = str(ep.get("title", ""))
                url = str(ep.get("url", ""))
                lines.append(f"#EXTINF:-1,{title}")
                lines.append(url)
            payload = ("\n".join(lines) + "\n").encode("utf-8")
            filename = str(
                anime.get("playlist_name") or f"{self.slug_to_filename(slug)}.m3u8"
            )
            self.send_m3u8_payload(payload, filename, include_body=include_body)
            return

        # Local media entries: build a playlist pointing to local episode streaming endpoints
        if anime.get("playback_mode") == "local":
            local_dir = str(anime.get("local_media_dir", "") or "")
            files = list_video_files(local_dir)
            if not files:
                self.send_error(HTTPStatus.NOT_FOUND, "No local episodes found")
                return
            base_url = f"http://{self.headers.get('Host', '127.0.0.1:8000')}"
            lines = ["#EXTM3U"]
            for idx in range(1, len(files) + 1):
                title = f"{anime.get('title', slug)} - 第 {idx} 集"
                media_url = f"{base_url}/anime/{quote(slug)}/local-episode/{idx}"
                lines.append(f"#EXTINF:-1,{title}")
                lines.append(media_url)
            payload = ("\n".join(lines) + "\n").encode("utf-8")
            filename = f"{self.slug_to_filename(slug)}.m3u8"
            self.send_m3u8_payload(payload, filename, include_body=include_body)
            return

        # If the entry isn't playlist or local, there's no m3u8 to download
        playback_url = str(anime.get("playback_url", "") or "").strip()
        if playback_url and ".m3u8" in playback_url:
            # Redirect to the upstream M3U8 URL so the browser can download it
            self.redirect(playback_url, HTTPStatus.FOUND)
            return

        self.send_error(HTTPStatus.BAD_REQUEST, "M3U8 下载不可用：该番剧没有可导出的播放列表或本地媒体。")

    def send_m3u8_payload(
        self, payload: bytes, filename: str, include_body: bool = True
    ) -> None:
        """Send an M3U8 attachment with a safe UTF-8 filename.

        ``send_header`` writes the header as latin-1. Putting a Chinese upload
        filename directly into Content-Disposition therefore raises a
        UnicodeEncodeError and leaves the browser with an empty response.
        ``filename*`` carries the real UTF-8 name while the ASCII filename is
        retained for older clients.
        """
        safe_filename = Path(filename).name.replace("\r", "_").replace("\n", "_")
        if not safe_filename or safe_filename in {".", ".."}:
            safe_filename = "download.m3u8"
        if not safe_filename.lower().endswith(".m3u8"):
            safe_filename = f"{safe_filename}.m3u8"

        ascii_stem = Path(safe_filename).stem.encode("ascii", "ignore").decode("ascii")
        ascii_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", ascii_stem).strip("._-")
        ascii_filename = f"{ascii_stem or 'download'}.m3u8"
        encoded_filename = quote(safe_filename, safe="!#$&+-.^_`|~")
        content_disposition = (
            f'attachment; filename="{ascii_filename}"; '
            f"filename*=UTF-8''{encoded_filename}"
        )

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
        self.send_header("Content-Disposition", content_disposition)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if include_body:
            self.wfile.write(payload)

    def respond_video_file(
        self,
        path: Path,
        include_body: bool = True,
        on_playback_started: Callable[[], None] | None = None,
    ) -> None:
        file_size = path.stat().st_size
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK
        range_header = self.headers.get("Range", "")

        if range_header.startswith("bytes="):
            parsed_range = range_header.removeprefix("bytes=").split(",", 1)[0]
            raw_start, _, raw_end = parsed_range.partition("-")
            try:
                if raw_start:
                    start = int(raw_start)
                    end = int(raw_end) if raw_end else file_size - 1
                elif raw_end:
                    suffix_size = int(raw_end)
                    start = max(file_size - suffix_size, 0)
                if start < 0 or end < start or start >= file_size:
                    raise ValueError
                end = min(end, file_size - 1)
                status = HTTPStatus.PARTIAL_CONTENT
            except ValueError:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

        content_length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", video_mime_type(path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(content_length))
        self.send_header("Cache-Control", "private, max-age=3600")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()
        if not include_body:
            return

        remaining = content_length
        sent_bytes = 0
        playback_recorded = False
        probe_threshold = 64 * 1024

        def maybe_record_playback() -> None:
            nonlocal playback_recorded
            if playback_recorded or on_playback_started is None:
                return
            # Avoid recording tiny range probes (e.g. bytes=0-1 or tail moov checks)
            # while still recording small test clips streamed in full.
            if file_size <= probe_threshold:
                should_record = content_length == file_size and file_size > 0
            else:
                should_record = sent_bytes > probe_threshold
            if should_record:
                playback_recorded = True
                on_playback_started()

        if file_size <= probe_threshold:
            maybe_record_playback()

        with path.open("rb") as source:
            source.seek(start)
            while remaining > 0:
                chunk_limit = (
                    probe_threshold + 1
                    if on_playback_started is not None and not playback_recorded
                    else 1024 * 1024
                )
                chunk = source.read(min(chunk_limit, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                sent_bytes += len(chunk)
                remaining -= len(chunk)
                maybe_record_playback()

    def normalize_playback_mode(self, value: str) -> str:
        return "local" if value == "local" else "online"

    def normalize_resource_type(self, value: str) -> str:
        if value in {"playlist", "url_list"}:
            return value
        return "link"

    def read_form_data(self) -> dict[str, list[str]]:
        form_data, _ = self.read_request_data()
        return form_data

    def read_request_data(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        content_type = self.headers.get("Content-Type", "")
        if content_type.startswith("multipart/form-data"):
            return self.read_multipart_form_data()

        content_length = int(self.headers.get("Content-Length", "0") or 0)
        payload = self.rfile.read(content_length).decode("utf-8") if content_length else ""
        return parse_qs(payload, keep_blank_values=True), {}

    def read_multipart_form_data(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, dict[str, Any]]]:
        content_length = int(self.headers.get("Content-Length", "0") or 0)
        payload = self.rfile.read(content_length) if content_length else b""
        # The stdlib email parser replaces the removed cgi.FieldStorage in Python 3.13.
        raw_message = (
            f"Content-Type: {self.headers.get('Content-Type', '')}\r\n"
            "MIME-Version: 1.0\r\n\r\n"
        ).encode("ascii", "replace") + payload
        form = BytesParser(policy=policy.default).parsebytes(raw_message)
        fields: dict[str, list[str]] = {}
        files: dict[str, dict[str, Any]] = {}
        if not form.is_multipart():
            return fields, files
        for item in form.iter_parts():
            disposition = item.get_content_disposition()
            name = item.get_param("name", header="content-disposition")
            if not name or disposition != "form-data":
                continue
            filename = item.get_filename()
            if filename:
                files[name] = {
                    "filename": filename,
                    "content_type": item.get_content_type() or "",
                    "data": item.get_payload(decode=True) or b"",
                }
                continue
            # Browsers commonly omit a charset on multipart text fields.  The
            # payload is still UTF-8, but email.message would otherwise decode
            # it as ASCII and replace every Chinese byte with U+FFFD.
            raw_value = item.get_payload(decode=True)
            if raw_value is not None:
                charset = item.get_content_charset() or "utf-8"
                try:
                    value = raw_value.decode(charset)
                except (LookupError, UnicodeDecodeError):
                    value = raw_value.decode("utf-8", errors="replace")
            else:
                value = item.get_content()
            fields.setdefault(name, []).append(str(value))
        return fields, files

    def has_uploaded_file(self, uploaded_file: dict[str, Any] | None) -> bool:
        if uploaded_file is None:
            return False
        return bool(uploaded_file.get("filename"))

    def resolve_image_path(
        self,
        slug: str,
        field_name: str,
        uploaded_file: dict[str, Any] | None,
        fallback_path: str,
    ) -> str:
        if not self.has_uploaded_file(uploaded_file):
            return fallback_path
        return self.save_uploaded_image(
            slug=slug,
            field_name=field_name,
            uploaded_file=uploaded_file,
        )

    def save_uploaded_image(
        self,
        slug: str,
        field_name: str,
        uploaded_file: dict[str, Any],
    ) -> str:
        filename = str(uploaded_file.get("filename", "") or "").strip()
        content_type = str(uploaded_file.get("content_type", "") or "").strip().lower()
        payload = uploaded_file.get("data", b"")
        if not isinstance(payload, bytes) or not payload:
            raise ValueError("上传的图片文件为空，请重新选择。")
        if content_type and not content_type.startswith("image/"):
            raise ValueError("只能上传图片文件，请重新选择。")

        suffix = Path(filename).suffix.lower()
        if not suffix:
            suffix = IMAGE_SUFFIX_BY_CONTENT_TYPE.get(content_type, "")
        if suffix not in ALLOWED_IMAGE_SUFFIXES:
            raise ValueError(
                "仅支持 JPG、JPEG、PNG、GIF、WEBP、BMP、SVG、AVIF 格式的图片上传。"
            )

        target_dir, target_suffix = UPLOAD_TARGETS[field_name]
        target_dir.mkdir(parents=True, exist_ok=True)
        safe_slug = self.slug_to_filename(slug)
        target_path = target_dir / f"{safe_slug}-{target_suffix}{suffix}"
        target_path.write_bytes(payload)
        return target_path.relative_to(BASE_DIR).as_posix()

    def slug_to_filename(self, slug: str) -> str:
        normalized = re.sub(r"[^\w-]+", "-", slug.strip()).strip("-")
        return normalized or "anime"

    def parse_lines(self, raw_text: str) -> list[str]:
        return [line.strip() for line in raw_text.splitlines() if line.strip()]

    def parse_tag_lines(self, raw_text: str) -> list[str]:
        normalized = raw_text.replace("，", ",")
        items: list[str] = []
        for block in normalized.splitlines():
            for item in block.split(","):
                cleaned = item.strip()
                if cleaned:
                    items.append(cleaned)
        return items

    def parse_sources(self, raw_text: str) -> list[dict[str, str]]:
        sources: list[dict[str, str]] = []
        for line in raw_text.splitlines():
            cleaned = line.strip()
            if not cleaned:
                continue
            if "|" in cleaned:
                label, url = cleaned.split("|", 1)
                sources.append({"label": label.strip(), "url": url.strip()})
            else:
                sources.append({"label": cleaned, "url": cleaned})
        return sources

    def redirect(
        self,
        location: str,
        status: HTTPStatus,
        headers: dict[str, str] | None = None,
    ) -> None:
        location = quote(location, safe="/:?#[]@!$&'()*+,;=%-._~")
        self.send_response(status)
        self.send_header("Location", location)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def respond_html(self, page: str, include_body: bool = True) -> None:
        payload = page.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if include_body:
            self.wfile.write(payload)

    def respond_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), AnimeRequestHandler)
