from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .bangumi import (
    BANGUMI_TOKEN_URL,
    COLLECTION_STATUS_LABELS,
    watched_episode_numbers,
)
from .config import TEMPLATE_DIR
from .media import list_video_files
from .repository import load_episode_progress


@lru_cache(maxsize=None)
def load_template(name: str) -> str:
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def render_template(name: str, context: dict[str, str]) -> str:
    output = load_template(name)
    for key, value in context.items():
        output = output.replace(f"{{{{{key}}}}}", value)
    return output


def asset_url(path: str) -> str:
    return "/" + quote(path.replace("\\", "/"), safe="/")


def local_placeholder_url(title: str) -> str:
    initial = html.escape(title.strip()[:1] or "A")
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 720">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#171c2b"/><stop offset="1" stop-color="#0e121d"/>'
        '</linearGradient></defs><rect width="480" height="720" fill="url(#g)"/>'
        '<circle cx="120" cy="140" r="140" fill="rgba(244,63,94,.22)"/>'
        '<circle cx="380" cy="580" r="160" fill="rgba(99,102,241,.22)"/>'
        f'<text x="240" y="395" text-anchor="middle" font-family="sans-serif" font-size="136" font-weight="800" fill="#f3f5fa">{initial}</text>'
        '</svg>'
    )
    return "data:image/svg+xml," + quote(svg, safe="/:;,+='")


def render_card(
    anime: dict[str, Any],
    bangumi_state: dict[str, Any] | None = None,
) -> str:
    title = html.escape(anime["title"])
    subtitle = html.escape(anime["subtitle"])
    release_info = html.escape(anime["release_info"])
    poster_path = str(anime.get("poster_path", "") or "")
    still_path = str(anime.get("still_path", "") or "")
    mode = "local" if anime.get("playback_mode") == "local" else "online"
    detail_url = f"/anime/{quote(anime['slug'])}"
    search_text = " ".join([anime["title"], anime["subtitle"], *anime["keywords"]]).lower()
    if poster_path:
        poster_markup = f'<img class="poster-card__image" src="{asset_url(poster_path)}" alt="{title} 海报" loading="lazy">'
    else:
        initial = html.escape(str(anime["title"]).strip()[:1] or "A")
        poster_markup = f'<div class="poster-card__image poster-card__image--local" aria-hidden="true"><span>{initial}</span></div>'
    glow_style = f"background-image: url('{asset_url(still_path)}');" if still_path else ""
    badge = '<span class="poster-card__badge">本地</span>' if mode == "local" else ""
    episode_count = (
        len(anime.get("playlist_episodes", []))
        if anime.get("resource_type") == "playlist"
        else int(anime.get("episode_count") or 0)
    )
    ep_pill = (
        f'<span class="poster-card__ep-pill">{episode_count} 集</span>'
        if episode_count > 0
        else ""
    )
    bgm_pill = ""
    if bangumi_state and int(bangumi_state.get("subject_id", 0) or 0) > 0:
        collection_type = int(bangumi_state.get("collection_type", 0) or 0)
        ep_status = int(bangumi_state.get("ep_status", 0) or 0)
        total_eps = int(bangumi_state.get("total_episodes", 0) or 0)
        if collection_type > 0 or ep_status > 0:
            status_label = COLLECTION_STATUS_LABELS.get(collection_type, "已绑定")
            progress_suffix = f" {ep_status}/{total_eps}" if total_eps > 0 else (f" {ep_status}" if ep_status > 0 else "")
            bgm_pill = f'<span class="poster-card__bgm-pill" data-bgm-type="{collection_type}">{html.escape(status_label + progress_suffix)}</span>'
    badges_markup = (
        f'<div class="poster-card__badges">{badge}{ep_pill}{bgm_pill}</div>'
        if (badge or ep_pill or bgm_pill)
        else ""
    )
    subtitle_markup = f'<p class="poster-card__subtitle">{subtitle}</p>' if subtitle else ""
    release_markup = f'<p class="poster-card__release">{release_info}</p>' if release_info else ""
    return f"""
    <article class="poster-card" data-search="{html.escape(search_text)}" data-mode="{mode}">
      <a class="poster-card__link" href="{detail_url}" aria-label="查看 {title} 详情">
        <div class="poster-card__media">
          <div class="poster-card__glow" style="{glow_style}"></div>
          {poster_markup}
          {badges_markup}
        </div>
        <div class="poster-card__meta">
          {release_markup}
          <h2>{title}</h2>
          {subtitle_markup}
        </div>
      </a>
    </article>
    """.strip()


def render_anime_form_page(
    values: dict[str, str],
    error_message: str = "",
    mode: str = "create",
) -> str:
    is_edit = mode == "edit"
    context = {
        "ERROR_BANNER": (
            f'<p class="editor-error">{html.escape(error_message)}</p>'
            if error_message
            else ""
        ),
        "FORM_ACTION": values.get("form_action", "/anime/create"),
        "FORM_EYEBROW": "EDIT ANIME" if is_edit else "NEW ANIME",
        "FORM_PANEL_EYEBROW": "Edit Entry" if is_edit else "Create Entry",
        "FORM_TITLE": "编辑番剧" if is_edit else "新增番剧",
        "FORM_HINT": (
            "修改基础信息、海报剧照、播放地址和剧集配置。slug 会保持不变。"
            if is_edit
            else "海报和剧照可以手填项目内路径或直接上传；M3U8 资源可不提供图片。"
        ),
        "SLUG_READONLY": "readonly" if is_edit else "",
        "SUBMIT_LABEL": "保存修改" if is_edit else "创建番剧",
        "SLUG": html.escape(values.get("slug", ""), quote=True),
        "TITLE": html.escape(values.get("title", ""), quote=True),
        "SUBTITLE": html.escape(values.get("subtitle", ""), quote=True),
        "RELEASE_INFO": html.escape(values.get("release_info", ""), quote=True),
        "STUDIO": html.escape(values.get("studio", ""), quote=True),
        "POSTER_PATH": html.escape(values.get("poster_path", ""), quote=True),
        "STILL_PATH": html.escape(values.get("still_path", ""), quote=True),
        "PLAYBACK_URL": html.escape(values.get("playback_url", ""), quote=True),
        "RESOURCE_LINK_CHECKED": (
            "checked" if values.get("resource_type", "link") == "link" else ""
        ),
        "RESOURCE_PLAYLIST_CHECKED": (
            "checked" if values.get("resource_type", "link") == "playlist" else ""
        ),
        "RESOURCE_URL_LIST_CHECKED": (
            "checked" if values.get("resource_type", "link") == "url_list" else ""
        ),
        "PLAYLIST_FILE_STATUS": html.escape(
            values.get("playlist_name", "") or "未选择文件"
        ),
        "URL_LIST_TEXT": html.escape(values.get("url_list_text", "")),
        "PLAYBACK_MODE_ONLINE_CHECKED": (
            "checked" if values.get("playback_mode", "online") != "local" else ""
        ),
        "PLAYBACK_MODE_LOCAL_CHECKED": (
            "checked" if values.get("playback_mode", "online") == "local" else ""
        ),
        "LOCAL_MEDIA_DIR": html.escape(values.get("local_media_dir", ""), quote=True),
        "SYNOPSIS": html.escape(values.get("synopsis", "")),
        "CAST_TEXT": html.escape(values.get("cast_text", "")),
        "KEYWORD_TEXT": html.escape(values.get("keyword_text", "")),
        "SOURCE_TEXT": html.escape(values.get("source_text", "")),
        "EPISODE_COUNT": html.escape(values.get("episode_count", "0"), quote=True),
        "EPISODE_ROOT_DOMAIN": html.escape(
            values.get("episode_root_domain", ""), quote=True
        ),
        "EPISODE_ROUTE": html.escape(values.get("episode_route", ""), quote=True),
        "EPISODE_QUERY_PREFIX": html.escape(
            values.get("episode_query_prefix", ""), quote=True
        ),
        "EPISODE_START_NUMBER": html.escape(
            values.get("episode_start_number", "1"), quote=True
        ),
        "PLAYLIST_EPISODE_OFFSET": html.escape(
            values.get("playlist_episode_offset", "0"), quote=True
        ),
        "EPISODE_OTHER": html.escape(values.get("episode_other", ""), quote=True),
        "BANGUMI_SUBJECT_ID": html.escape(
            values.get("bangumi_subject_id", ""), quote=True
        ),
    }
    return render_template("anime_form.html", context)


def render_chip_list(items: list[str], variant: str) -> str:
    return "\n".join(
        f'<li class="{variant}-chip">{html.escape(item)}</li>' for item in items
    )


def render_source_list(items: list[dict[str, str]]) -> str:
    return "\n".join(
        (
            '<li><a href="{url}" target="_blank" rel="noreferrer">'
            "{label}</a></li>"
        ).format(url=html.escape(item["url"]), label=html.escape(item["label"]))
        for item in items
    )


def render_playback_section(anime: dict[str, Any]) -> str:
    if anime.get("playback_mode") == "local":
        local_dir = html.escape(str(anime.get("local_media_dir", "") or ""))
        slug = quote(str(anime["slug"]))
        return (
            '<section class="playback-card playback-card--local">'
            f'<p>本地媒体库：{local_dir}</p>'
            f'<p><a class="playback-download" href="/anime/{slug}/download-m3u8">下载 M3U8</a></p>'
            '</section>'
        )
    if anime.get("resource_type") == "playlist":
        playlist_name = html.escape(str(anime.get("playlist_name", "") or "M3U8 播放列表"))
        episode_count = len(anime.get("playlist_episodes", []))
        slug = quote(str(anime["slug"]))
        return (
            '<section class="playback-card playback-card--playlist">'
            f'<p>资源：{playlist_name} · 已解析 {episode_count} 集</p>'
            f'<p><a class="playback-download" href="/anime/{slug}/download-m3u8">下载 M3U8</a></p>'
            "</section>"
        )
    slug = quote(str(anime["slug"]))
    playback_url = str(anime.get("playback_url", "") or "")
    playback_open_url = f"/anime/{slug}/playback"
    return f"""
    <section class="playback-card">
      <form class="playback-form" method="post" action="/anime/{slug}/playback-url" data-playback-form data-playback-open-url="{html.escape(playback_open_url, quote=True)}">
        <input
          class="playback-form__input"
          data-playback-input
          name="playback_url"
          type="url"
          inputmode="url"
          aria-label="番剧播放地址"
          placeholder="请输入播放地址"
          value="{html.escape(playback_url, quote=True)}"
          readonly
        >
        <div class="playback-form__dock" data-playback-dock>
          <div class="playback-form__actions">
            <button class="playback-form__button playback-form__button--toggle" type="button" data-edit-toggle aria-pressed="false">编辑地址</button>
            <button class="playback-form__button playback-form__button--save" type="submit" data-save-button disabled>保存地址</button>
          </div>
        </div>
      </form>
    </section>
    """.strip()


def episode_url_components(anime: dict[str, Any]) -> dict[str, str]:
    return {
        "root_domain": str(anime.get("episode_root_domain", "") or "").strip(),
        "route": str(anime.get("episode_route", "") or "").strip(),
        "query_prefix": str(anime.get("episode_query_prefix", "") or "").strip(),
        "other": str(anime.get("episode_other", "") or "").strip(),
    }


def episode_start_number(anime: dict[str, Any]) -> int:
    raw_value = anime.get("episode_start_number", 1)
    if raw_value in (None, ""):
        return 1
    return int(raw_value)


def playlist_episode_offset(anime: dict[str, Any]) -> int:
    try:
        return max(0, int(anime.get("playlist_episode_offset", 0) or 0))
    except (TypeError, ValueError):
        return 0


def display_episode_number(anime: dict[str, Any], episode_number: int) -> int:
    resource_type = anime.get("resource_type", "link")
    if anime.get("playback_mode") != "local" and resource_type in {"link", "playlist"}:
        return episode_number + playlist_episode_offset(anime)
    return episode_number


def compose_episode_url(anime: dict[str, Any], episode_number: int) -> str:
    if anime.get("resource_type") == "playlist":
        episodes = anime.get("playlist_episodes", [])
        if 0 < episode_number <= len(episodes):
            return str(episodes[episode_number - 1].get("url", "") or "")
        return ""
    components = episode_url_components(anime)
    root_domain = components["root_domain"].rstrip("/")
    route = components["route"]
    start_number = episode_start_number(anime)
    mapped_episode_number = start_number + episode_number - 1
    if route and not route.startswith("/"):
        route = "/" + route
    return f"{root_domain}{route}{components['query_prefix']}{mapped_episode_number}{components['other']}"


def playback_mode(anime: dict[str, Any]) -> str:
    return "local" if anime.get("playback_mode") == "local" else "online"


def format_progress_time(seconds: float) -> str:
    if seconds <= 0:
        return "00:00"
    whole_seconds = int(seconds)
    hours = whole_seconds // 3600
    minutes = (whole_seconds % 3600) // 60
    secs = whole_seconds % 60
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


CHINESE_NUMERAL_VALUES = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def parse_season_number(raw_value: str) -> int | None:
    value = raw_value.strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if "十" in value:
        left, _, right = value.partition("十")
        tens = CHINESE_NUMERAL_VALUES.get(left, 1) if left else 1
        ones = CHINESE_NUMERAL_VALUES.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(value) == 1:
        return CHINESE_NUMERAL_VALUES.get(value)
    return None


def local_group_label(raw_name: str) -> str:
    cleaned = re.sub(r"【.*?】|\[.*?\]", "", raw_name).strip()
    compact = re.sub(r"\s+", " ", cleaned)
    lower = compact.lower()
    if "剧场版" in compact or "movie" in lower:
        return "剧场版"
    if "狂三外传" in compact:
        return "狂三外传"
    if "oad" in lower:
        return "OAD"
    if "ova" in lower:
        return "OVA"
    if lower in {"special", "specials"} or "specials" in lower:
        return "特别篇"

    season_match = re.search(r"season\s*0*(\d+)", lower)
    if season_match:
        season_number = int(season_match.group(1))
        return "特别篇" if season_number == 0 else f"第 {season_number} 季"

    chinese_match = re.search(r"第\s*([0-9一二两三四五六七八九十〇零]+)\s*季", compact)
    if chinese_match:
        season_number = parse_season_number(chinese_match.group(1))
        if season_number is not None:
            return f"第 {season_number} 季"

    return compact or "剧集"


def local_episode_group_for_file(file_path: Path, base_dir: Path) -> str:
    try:
        relative = file_path.relative_to(base_dir)
    except ValueError:
        return "剧集"
    if len(relative.parts) <= 1:
        return "剧集"
    return local_group_label(relative.parts[0])


def local_group_sort_key(label: str) -> tuple[int, int, str]:
    season_match = re.fullmatch(r"第 (\d+) 季", label)
    if season_match:
        return (0, int(season_match.group(1)), label)
    special_order = {"特别篇": 0, "OAD": 1, "OVA": 2, "狂三外传": 3}
    if label in special_order:
        return (1, special_order[label], label)
    if label == "剧场版":
        return (2, 0, label)
    return (3, 0, label)


def clean_local_episode_text(raw_text: str) -> str:
    fallback = raw_text.strip()
    bracket_parts = re.findall(r"\[([^\]]+)\]", fallback)
    cleaned = re.sub(r"【.*?】|\[.*?\]", " ", fallback)
    cleaned = re.sub(
        r"\([^)]*(?:1080|720|2160|x264|x265|hevc|aac|flac|bdrip|web|baha|bilibili|chs|cht)[^)]*\)",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b(?:bd|bdrip|web-dl|webrip|hevc|x264|x265|aac|flac|dts-hd|ma|10bit|8bit|1080p|720p|2160p|mkv|mp4)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b\d{3,4}x\d{3,4}\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[\[\]]", " ", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -")
    if cleaned:
        return cleaned

    useful_parts = []
    for part in bracket_parts:
        compact = re.sub(r"[._]+", " ", part).strip()
        lower = compact.lower()
        if re.search(r"raws?$|sub$|subgroup|字幕组|1080|720|2160|x264|x265|hevc|aac|flac|bdrip|web|chs|cht|gb|10bit|8bit", lower):
            continue
        useful_parts.append(compact)
    return " ".join(useful_parts) or fallback


def local_episode_display_title(file_path: Path, base_dir: Path, group_label: str) -> str:
    try:
        relative = file_path.relative_to(base_dir)
    except ValueError:
        return clean_local_episode_text(file_path.stem)
    if group_label == "剧场版" and len(relative.parts) > 2:
        return clean_local_episode_text(relative.parts[-2])
    return clean_local_episode_text(file_path.stem)


def local_episode_source_label(file_path: Path, base_dir: Path, group_label: str) -> str:
    try:
        relative = file_path.relative_to(base_dir)
    except ValueError:
        return ""
    if len(relative.parts) <= 2:
        return ""
    parent_parts = list(relative.parts[1:-1])
    if group_label == "剧场版" and parent_parts:
        parent_parts = parent_parts[:-1]
    labels = [clean_local_episode_text(part) for part in parent_parts]
    labels = [label for label in labels if label and label != group_label]
    return " / ".join(labels)


def render_video_player_stage(
    video_src: str,
    *,
    include_episode_nav: bool = False,
    autoplay: bool = False,
    video_id: str = "",
) -> str:
    """Render the shared custom video player stage with SVG icon controls."""
    prev_button = (
        '<button class="local-player__icon-button" type="button" data-player-prev aria-label="上一集" title="上一集">'
        '<svg class="player-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<polygon points="19 20 9 12 19 4 19 20" fill="currentColor"/>'
        '<line x1="5" y1="19" x2="5" y2="5"/>'
        "</svg>"
        "</button>"
        if include_episode_nav
        else ""
    )
    next_button = (
        '<button class="local-player__icon-button" type="button" data-player-next aria-label="下一集" title="下一集">'
        '<svg class="player-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<polygon points="5 4 15 12 5 20 5 4" fill="currentColor"/>'
        '<line x1="19" y1="5" x2="19" y2="19"/>'
        "</svg>"
        "</button>"
        if include_episode_nav
        else ""
    )
    id_attr = f' id="{html.escape(video_id, quote=True)}"' if video_id else ""
    autoplay_attr = " autoplay playsinline" if autoplay else " playsinline"
    return f"""
          <div class="local-player__stage" data-local-player-stage tabindex="0">
            <video{id_attr} class="local-player__video" data-local-video preload="metadata"{autoplay_attr} src="{html.escape(video_src, quote=True)}"></video>
            <button class="local-player__center-play" type="button" data-player-toggle aria-label="播放">
              <svg class="player-icon player-icon--center-play" viewBox="0 0 24 24" width="28" height="28" fill="currentColor" aria-hidden="true">
                <path d="M8 5.14a1 1 0 0 1 1.52-.85l10.5 6.86a1 1 0 0 1 0 1.7l-10.5 6.86A1 1 0 0 1 8 18.86V5.14Z"/>
              </svg>
            </button>
            <div class="local-player__controls" data-player-controls>
              <label class="local-player__timeline" aria-label="播放进度">
                <input data-player-seek type="range" min="0" max="1000" value="0" step="1">
              </label>
              <div class="local-player__control-row">
                <div class="local-player__control-group">
                  {prev_button}
                  <button class="local-player__play-button" type="button" data-player-toggle aria-label="播放" title="播放 / 暂停">
                    <svg class="player-icon player-icon--play" viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true">
                      <path d="M8 5.14a1 1 0 0 1 1.52-.85l10.5 6.86a1 1 0 0 1 0 1.7l-10.5 6.86A1 1 0 0 1 8 18.86V5.14Z"/>
                    </svg>
                    <svg class="player-icon player-icon--pause" viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true">
                      <rect x="6" y="4.5" width="4.2" height="15" rx="1.4"/>
                      <rect x="13.8" y="4.5" width="4.2" height="15" rx="1.4"/>
                    </svg>
                  </button>
                  {next_button}
                  <button class="local-player__icon-button local-player__seek-button" type="button" data-player-seek-offset="-10" aria-label="后退 10 秒" title="后退 10 秒">
                    <svg class="player-icon player-icon--seek" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>
                      <path d="M3 3v5h5"/>
                      <text x="12" y="15.2" text-anchor="middle" font-family="system-ui, sans-serif" font-size="7.6" font-weight="800" fill="currentColor" stroke="none">10</text>
                    </svg>
                  </button>
                  <button class="local-player__icon-button local-player__seek-button" type="button" data-player-seek-offset="10" aria-label="前进 10 秒" title="前进 10 秒">
                    <svg class="player-icon player-icon--seek" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/>
                      <path d="M21 3v5h-5"/>
                      <text x="12" y="15.2" text-anchor="middle" font-family="system-ui, sans-serif" font-size="7.6" font-weight="800" fill="currentColor" stroke="none">10</text>
                    </svg>
                  </button>
                  <button class="local-player__icon-button local-player__seek-button local-player__seek-button--op" type="button" data-player-seek-offset="85" aria-label="前进 85 秒" title="前进 85 秒">
                    <svg class="player-icon player-icon--seek" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/>
                      <path d="M21 3v5h-5"/>
                      <text x="12" y="15.2" text-anchor="middle" font-family="system-ui, sans-serif" font-size="7.6" font-weight="800" fill="currentColor" stroke="none">85</text>
                    </svg>
                  </button>
                  <span class="local-player__time"><span data-player-current>00:00</span> / <span data-player-duration>00:00</span></span>
                </div>
                <div class="local-player__control-group local-player__control-group--right">
                  <div class="local-player__volume">
                    <button class="local-player__icon-button" type="button" data-player-mute aria-label="静音" title="静音 / 取消静音">
                      <svg class="player-icon player-icon--vol" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="currentColor"/>
                        <path d="M15.54 8.46a5 5 0 0 1 0 7.07"/>
                        <path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>
                      </svg>
                      <svg class="player-icon player-icon--muted" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="currentColor"/>
                        <line x1="22" y1="9" x2="16" y2="15"/>
                        <line x1="16" y1="9" x2="22" y2="15"/>
                      </svg>
                    </button>
                    <input data-player-volume type="range" min="0" max="1" value="1" step="0.01" aria-label="音量">
                  </div>
                  <select class="local-player__speed" data-player-speed aria-label="播放速度" title="播放速度">
                    <option value="0.75">0.75x</option>
                    <option value="1" selected>1.0x</option>
                    <option value="1.25">1.25x</option>
                    <option value="1.5">1.5x</option>
                    <option value="2">2.0x</option>
                  </select>
                  <button class="local-player__icon-button" type="button" data-player-fullscreen aria-label="全屏" title="全屏 / 退出全屏">
                    <svg class="player-icon player-icon--fs-enter" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M8 3H5a2 2 0 0 0-2 2v3"/>
                      <path d="M21 8V5a2 2 0 0 0-2-2h-3"/>
                      <path d="M3 16v3a2 2 0 0 0 2 2h3"/>
                      <path d="M16 21h3a2 2 0 0 0 2-2v-3"/>
                    </svg>
                    <svg class="player-icon player-icon--fs-exit" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                      <path d="M8 3v3a2 2 0 0 1-2 2H3"/>
                      <path d="M21 8h-3a2 2 0 0 1-2-2V3"/>
                      <path d="M3 16h3a2 2 0 0 1 2 2v3"/>
                      <path d="M16 21v-3a2 2 0 0 1 2-2h3"/>
                    </svg>
                  </button>
                </div>
              </div>
            </div>
          </div>
    """.strip()


def render_bangumi_section(
    anime: dict[str, Any],
    bangumi_settings: dict[str, Any],
    bangumi_state: dict[str, Any] | None = None,
) -> str:
    slug = str(anime["slug"])
    encoded_slug = quote(slug, safe="")
    subject_id = int(anime.get("bangumi_subject_id", 0) or 0)
    configured = bool(str(bangumi_settings.get("access_token", "") or "").strip())
    title_query = html.escape(str(anime.get("title", "") or ""), quote=True)

    if not configured:
        bound_hint = (
            f'（已填写条目 ID：{subject_id}）' if subject_id > 0 else ""
        )
        return f"""
        <section class="bangumi-panel bangumi-panel--unconfigured">
          <div class="bangumi-panel__head">
            <div>
              <p class="bangumi-panel__eyebrow">Bangumi Sync</p>
              <h2>Bangumi 进度同步</h2>
            </div>
            <span class="backup-state" data-state="idle">未连接</span>
          </div>
          <p class="bangumi-panel__note">
            尚未配置 Bangumi Personal Access Token{bound_hint}。请先返回
            <a href="/">首页右上角「Bangumi」面板</a>填写令牌（<a href="{BANGUMI_TOKEN_URL}" target="_blank" rel="noreferrer">前往官方页面生成</a>），即可与 Animeko 共用追番进度。
          </p>
        </section>
        """.strip()

    if subject_id <= 0:
        return f"""
        <section class="bangumi-panel" data-bangumi-panel data-slug="{html.escape(slug, quote=True)}" data-bind-url="/anime/{encoded_slug}/bangumi/bind" data-search-url="/api/bangumi/search">
          <div class="bangumi-panel__head">
            <div>
              <p class="bangumi-panel__eyebrow">Bangumi Sync</p>
              <h2>Bangumi 进度同步</h2>
            </div>
            <span class="backup-state" data-state="empty">未绑定条目</span>
          </div>
          <div class="bangumi-bind-row">
            <input class="bangumi-input" type="text" data-bangumi-search-input value="{title_query}" placeholder="搜索番剧名称，或直接粘贴 bgm.tv/subject/ID 链接">
            <button class="backup-button" type="button" data-bangumi-search-button>搜索条目</button>
            <button class="backup-button backup-button--secondary" type="button" data-bangumi-direct-bind>按 ID 绑定</button>
          </div>
          <div class="bangumi-results" data-bangumi-results hidden></div>
          <p class="backup-message" data-bangumi-message role="status" aria-live="polite" data-state="info">绑定对应 Bangumi 条目后，即可在这里查看、标记并与 Animeko 同步追番进度。</p>
        </section>
        """.strip()

    state = bangumi_state if bangumi_state and int(bangumi_state.get("subject_id", 0) or 0) == subject_id else {}
    collection_type = int(state.get("collection_type", 0) or 0)
    ep_status = int(state.get("ep_status", 0) or 0)
    total_episodes = int(state.get("total_episodes", 0) or 0)
    subject_name = str(state.get("subject_name", "") or f"条目 #{subject_id}")
    synced_at = float(state.get("synced_at", 0.0) or 0.0)
    status_options = []
    for code in (1, 3, 2, 4, 5):
        selected = " selected" if collection_type == code else ""
        status_options.append(
            f'<option value="{code}"{selected}>{COLLECTION_STATUS_LABELS[code]}</option>'
        )
    if collection_type == 0:
        status_options.insert(0, '<option value="0" selected>未收藏</option>')

    progress_text = f"{ep_status} / {total_episodes} 集" if total_episodes > 0 else f"已看 {ep_status} 集"
    pct = min(100, int(round((ep_status / total_episodes) * 100))) if total_episodes > 0 else 0
    episode_total = max(
        total_episodes,
        len(anime.get("playlist_episodes", []))
        if anime.get("resource_type") == "playlist"
        else int(anime.get("episode_count") or 0),
    )
    default_ep = min(max(1, ep_status + 1), episode_total) if episode_total > 0 else max(1, ep_status + 1)
    sync_label = "已同步" if synced_at > 0 else "待同步"
    sync_level = "ok" if synced_at > 0 else "warn"

    return f"""
    <section
      class="bangumi-panel"
      data-bangumi-panel
      data-slug="{html.escape(slug, quote=True)}"
      data-subject-id="{subject_id}"
      data-bind-url="/anime/{encoded_slug}/bangumi/bind"
      data-sync-url="/anime/{encoded_slug}/bangumi/sync"
      data-status-url="/anime/{encoded_slug}/bangumi/status"
      data-episode-url="/anime/{encoded_slug}/bangumi/episode"
    >
      <div class="bangumi-panel__head">
        <div>
          <p class="bangumi-panel__eyebrow">Bangumi Sync</p>
          <h2>
            <a class="bangumi-subject-link" href="https://bgm.tv/subject/{subject_id}" target="_blank" rel="noreferrer">{html.escape(subject_name)}</a>
          </h2>
        </div>
        <div class="bangumi-panel__head-actions">
          <span class="backup-state" data-bangumi-state data-state="{sync_level}">{sync_label}</span>
          <button class="backup-button" type="button" data-bangumi-sync>同步进度</button>
          <button class="backup-button backup-button--secondary" type="button" data-bangumi-unbind>解绑</button>
        </div>
      </div>
      <div class="bangumi-progress-bar-wrap">
        <div class="bangumi-progress-bar"><span data-bangumi-progress-fill style="width: {pct}%"></span></div>
        <strong class="bangumi-progress-text" data-bangumi-progress-text>{html.escape(progress_text)}</strong>
      </div>
      <div class="bangumi-controls-row">
        <label class="bangumi-inline-field">
          <span>收藏状态</span>
          <select class="bangumi-select" data-bangumi-status-select>
            {"".join(status_options)}
          </select>
        </label>
        <div class="bangumi-inline-field bangumi-mark-group">
          <span>更新集数</span>
          <div class="bangumi-mark-controls">
            <input class="bangumi-input bangumi-input--ep" type="number" min="1" step="1" value="{default_ep}" data-bangumi-ep-input aria-label="集数编号">
            <button class="backup-button" type="button" data-bangumi-mark-one>标记已看</button>
            <button class="backup-button backup-button--secondary" type="button" data-bangumi-mark-upto>看到本集</button>
            <button class="backup-button backup-button--secondary" type="button" data-bangumi-mark-all>全集已看</button>
          </div>
        </div>
        <div class="bangumi-inline-field bangumi-mark-group">
          <span>区间批量</span>
          <div class="bangumi-mark-controls">
            <input class="bangumi-input bangumi-input--ep" type="number" min="1" step="1" value="1" data-bangumi-range-start aria-label="起始集数">
            <span class="bangumi-range-sep">~</span>
            <input class="bangumi-input bangumi-input--ep" type="number" min="1" step="1" value="{episode_total if episode_total > 0 else default_ep}" data-bangumi-range-end aria-label="结束集数">
            <button class="backup-button" type="button" data-bangumi-mark-range>批量已看</button>
            <button class="backup-button backup-button--danger" type="button" data-bangumi-unmark-range>取消已看</button>
          </div>
        </div>
      </div>
      <p class="backup-message" data-bangumi-message role="status" aria-live="polite" data-state="info">点击“同步进度”可拉取 Bangumi / Animeko 最新追番状态。</p>
    </section>
    """.strip()


def render_episode_section(
    anime: dict[str, Any],
    bangumi_state: dict[str, Any] | None = None,
) -> str:
    mode = playback_mode(anime)
    has_synced_bgm = bool(
        bangumi_state
        and int(bangumi_state.get("subject_id", 0) or 0) == int(anime.get("bangumi_subject_id", 0) or 0)
        and int(bangumi_state.get("subject_id", 0) or 0) > 0
        and float(bangumi_state.get("synced_at", 0.0) or 0.0) > 0
        and bool(bangumi_state.get("episodes"))
        and (
            int(bangumi_state.get("collection_type", 0) or 0) > 0
            or int(bangumi_state.get("ep_status", 0) or 0) > 0
        )
    )
    bgm_watched = (
        watched_episode_numbers(bangumi_state.get("episodes", []))
        if bangumi_state
        and int(bangumi_state.get("subject_id", 0) or 0) == int(anime.get("bangumi_subject_id", 0) or 0)
        and int(bangumi_state.get("subject_id", 0) or 0) > 0
        else set()
    )
    playlist_episodes = (
        anime.get("playlist_episodes", [])
        if anime.get("resource_type") == "playlist"
        else []
    )
    local_files = list_video_files(str(anime.get("local_media_dir", "") or "")) if mode == "local" else []
    count = (
        len(local_files)
        if mode == "local"
        else len(playlist_episodes) if playlist_episodes else int(anime.get("episode_count") or 0)
    )
    last_played = int(anime.get("last_played_episode") or 0)
    if last_played > count:
        last_played = 0

    selected_title = f"第 {last_played} 集" if last_played > 0 else "选择剧集开始播放"
    episodes_container_class = "episodes-grid"
    progress_by_episode = (
        load_episode_progress(str(anime["slug"]))
        if (mode == "local" or anime.get("resource_type") == "playlist")
        else {}
    )
    if count <= 0:
        empty_text = "本地目录中没有找到支持的视频文件" if mode == "local" else "尚未配置剧集"
        episodes = f'<p class="episodes-empty">{empty_text}</p>'
    elif mode == "local":
        episodes_container_class = "episode-seasons"
        base_dir = Path(str(anime.get("local_media_dir", "") or "")).expanduser().resolve()
        grouped_files: dict[str, list[tuple[int, Path]]] = {}
        for global_episode_number, file_path in enumerate(local_files, 1):
            group_label = local_episode_group_for_file(file_path, base_dir)
            grouped_files.setdefault(group_label, []).append((global_episode_number, file_path))

        groups: list[dict[str, Any]] = []
        for group_label, group_files in sorted(grouped_files.items(), key=lambda item: local_group_sort_key(item[0])):
            group: dict[str, Any] = {"label": group_label, "items": []}
            source_episode_counts: dict[str, int] = {}
            for _, (global_episode_number, file_path) in enumerate(group_files, 1):
                active = " episode-card--active" if global_episode_number == last_played else ""
                episode_name = local_episode_display_title(file_path, base_dir, group_label)
                source_label = local_episode_source_label(file_path, base_dir, group_label)
                source_key = source_label or "__default__"
                source_episode_counts[source_key] = source_episode_counts.get(source_key, 0) + 1
                local_episode_number = source_episode_counts[source_key]
                episode_label = f"第 {local_episode_number} 集"
                episode_title = f"{group_label} · {episode_label} · {episode_name}"
                if global_episode_number == last_played:
                    selected_title = episode_title
                source_markup = (
                    f'<span class="episode-card__source">{html.escape(source_label)}</span>'
                    if source_label
                    else ""
                )
                progress = progress_by_episode.get(global_episode_number, {})
                position_seconds = float(progress.get("position_seconds", 0.0))
                duration_seconds = float(progress.get("duration_seconds", 0.0))
                completed = bool(progress.get("completed", False))
                if completed:
                    progress_text = "已看完"
                elif position_seconds > 0:
                    progress_text = f"看到 {format_progress_time(position_seconds)}"
                else:
                    progress_text = ""
                progress_markup = (
                    f'<span class="episode-card__progress" data-progress-label>{html.escape(progress_text)}</span>'
                    if progress_text
                    else '<span class="episode-card__progress" data-progress-label hidden></span>'
                )
                bgm_badge = (
                    '<span class="episode-card__bgm-badge" data-bgm-watched-badge>BGM 已看</span>'
                    if local_episode_number in bgm_watched
                    else ""
                )
                if completed or local_episode_number in bgm_watched:
                    ep_progress_pct = 100
                    progress_state_class = " episode-card--watched"
                elif duration_seconds > 0 and position_seconds > 0:
                    ep_progress_pct = max(1, min(99, round((position_seconds / duration_seconds) * 100)))
                    progress_state_class = " episode-card--in-progress"
                elif not has_synced_bgm and last_played > 0 and global_episode_number < last_played:
                    ep_progress_pct = 100
                    progress_state_class = " episode-card--watched"
                else:
                    ep_progress_pct = 0
                    progress_state_class = " episode-card--unwatched"
                try:
                    relative_title = file_path.relative_to(base_dir).as_posix()
                except ValueError:
                    relative_title = file_path.name
                group["items"].append(
                    """
                    <a class="episode-card{active}{progress_class}" style="--ep-progress: {ep_pct}%;" href="{episode_url}" title="{relative_title}" data-local-episode data-episode-number="{episode}" data-bgm-episode="{local_episode}" data-episode-title="{title}" data-progress-position="{position}" data-progress-duration="{duration}" data-progress-completed="{completed}">
                      <span class="episode-card__roman">{local_episode}</span>
                      <span class="episode-card__label">{label}</span>
                      <span class="episode-card__title">{episode_name}</span>
                      {source_markup}
                      {progress_markup}
                      {bgm_badge}
                    </a>
                    """.strip().format(
                        active=active,
                        progress_class=progress_state_class,
                        ep_pct=ep_progress_pct,
                        episode_url=html.escape(
                            f"/anime/{quote(str(anime['slug']))}/local-episode/{global_episode_number}",
                            quote=True,
                        ),
                        episode=global_episode_number,
                        local_episode=local_episode_number,
                        relative_title=html.escape(relative_title, quote=True),
                        title=html.escape(episode_title, quote=True),
                        label=html.escape(episode_label),
                        episode_name=html.escape(episode_name),
                        source_markup=source_markup,
                        progress_markup=progress_markup,
                        bgm_badge=bgm_badge,
                        position=html.escape(f"{position_seconds:.3f}", quote=True),
                        duration=html.escape(f"{duration_seconds:.3f}", quote=True),
                        completed="1" if completed else "0",
                    )
                )
            groups.append(group)

        season_blocks = []
        for group in groups:
            items = "\n".join(group["items"])
            count_label = len(group["items"])
            season_blocks.append(
                f"""
                <section class="episode-season">
                  <div class="episode-season__head">
                    <h3>{html.escape(group['label'])}</h3>
                    <span>{count_label} 个视频</span>
                  </div>
                  <div class="episodes-grid">
                    {items}
                  </div>
                </section>
                """.strip()
            )
        episodes = "\n".join(season_blocks)
    else:
        episode_items = []
        for episode_number in range(1, count + 1):
            active = " episode-card--active" if episode_number == last_played else ""
            episode_title = (
                str(playlist_episodes[episode_number - 1].get("title", "") or "")
                if playlist_episodes
                else ""
            )
            title_markup = (
                f'<span class="episode-card__title">{html.escape(episode_title)}</span>'
                if episode_title
                else ""
            )
            display_ep = display_episode_number(anime, episode_number)
            ep_progress = progress_by_episode.get(episode_number, {})
            position_seconds = float(ep_progress.get("position_seconds", 0.0))
            duration_seconds = float(ep_progress.get("duration_seconds", 0.0))
            completed = bool(ep_progress.get("completed", False))
            if completed:
                progress_text = "已看完"
            elif position_seconds > 0:
                progress_text = f"看到 {format_progress_time(position_seconds)}"
            else:
                progress_text = ""
            progress_markup = (
                f'<span class="episode-card__progress" data-progress-label>{html.escape(progress_text)}</span>'
                if progress_text
                else '<span class="episode-card__progress" data-progress-label hidden></span>'
            )
            bgm_badge = (
                '<span class="episode-card__bgm-badge" data-bgm-watched-badge>BGM 已看</span>'
                if display_ep in bgm_watched
                else ""
            )
            if completed or display_ep in bgm_watched:
                ep_progress_pct = 100
                progress_state_class = " episode-card--watched"
            elif duration_seconds > 0 and position_seconds > 0:
                ep_progress_pct = max(1, min(99, round((position_seconds / duration_seconds) * 100)))
                progress_state_class = " episode-card--in-progress"
            elif not has_synced_bgm and last_played > 0 and episode_number < last_played:
                ep_progress_pct = 100
                progress_state_class = " episode-card--watched"
            else:
                ep_progress_pct = 0
                progress_state_class = " episode-card--unwatched"
            episode_items.append(
                """
                <a class="episode-card{active}{progress_class}" style="--ep-progress: {ep_pct}%;" href="/anime/{slug}/episode/{episode}" target="_blank" rel="noreferrer noopener" title="{title}" data-episode-number="{episode}" data-bgm-episode="{display_episode}" data-progress-position="{position}" data-progress-duration="{duration}" data-progress-completed="{completed}">
                  <span class="episode-card__roman">{display_episode}</span>
                  <span class="episode-card__label">第 {display_episode} 集</span>
                  {title_markup}
                  {progress_markup}
                  {bgm_badge}
                </a>
                """.strip().format(
                    active=active,
                    progress_class=progress_state_class,
                    ep_pct=ep_progress_pct,
                    slug=quote(anime["slug"]),
                    episode=episode_number,
                    display_episode=display_ep,
                    title=html.escape(episode_title, quote=True),
                    title_markup=title_markup,
                    progress_markup=progress_markup,
                    bgm_badge=bgm_badge,
                    position=html.escape(f"{position_seconds:.3f}", quote=True),
                    duration=html.escape(f"{duration_seconds:.3f}", quote=True),
                    completed="1" if completed else "0",
                )
            )
        episodes = "\n".join(episode_items)

    local_player = ""
    if mode == "local":
        has_initial = 0 < last_played <= count
        initial_src = (
            f"/anime/{quote(str(anime['slug']))}/local-episode/{last_played}"
            if has_initial
            else ""
        )
        initial_mpv_url = (
            f"/anime/{quote(str(anime['slug']))}/mpv-playlist/{last_played}"
            if has_initial
            else "#"
        )
        initial_title = selected_title if has_initial else "选择剧集开始播放"
        hidden_attr = "" if has_initial else " hidden"
        mpv_hidden_attr = "" if has_initial else " hidden"
        player_stage = render_video_player_stage(initial_src, include_episode_nav=True)
        local_player = f"""
        <div class="local-player" data-local-player data-progress-url="/anime/{quote(anime['slug'])}/episodes/progress"{hidden_attr}>
          <div class="local-player__head">
            <div>
              <p class="local-player__eyebrow">Local Player</p>
              <h3 data-local-player-title>{html.escape(initial_title)}</h3>
            </div>
            <div class="local-player__head-actions">
              <a class="local-player__mpv-link" href="{html.escape(initial_mpv_url, quote=True)}" data-mpv-link{mpv_hidden_attr}>MPV</a>
              <span class="local-player__badge">本地播放</span>
            </div>
          </div>
          {player_stage}
        </div>
        """.strip()

    last_label = str(display_episode_number(anime, last_played)) if last_played > 0 else "未播放"
    episode_count_value = str(count) if count > 0 else "0"
    start_number_value = str(episode_start_number(anime))
    playlist_offset_value = str(playlist_episode_offset(anime))
    components = episode_url_components(anime)
    online_checked = "selected" if mode == "online" else ""
    local_checked = "selected" if mode == "local" else ""
    local_media_dir = str(anime.get("local_media_dir", "") or "")
    is_playlist = anime.get("resource_type") == "playlist"
    config_button = "" if is_playlist else '<button class="episodes-panel__config-toggle" type="button" data-episodes-config-toggle aria-expanded="false">配置</button>'
    config_form = "" if is_playlist else f"""
      <form class="episodes-config" method="post" action="/anime/{quote(anime['slug'])}/episodes/config" data-episodes-config-form hidden>
        <div class="episodes-config__grid">
          <label class="episodes-config__field">
            <span>播放模式</span>
            <select name="playback_mode" data-playback-mode>
              <option value="online" {online_checked}>在线跳转</option>
              <option value="local" {local_checked}>本地页内播放</option>
            </select>
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>总集数</span>
            <input name="episode_count" type="number" min="0" step="1" value="{html.escape(episode_count_value, quote=True)}">
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>根域名</span>
            <input name="episode_root_domain" type="text" value="{html.escape(components['root_domain'], quote=True)}">
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>路由</span>
            <input name="episode_route" type="text" value="{html.escape(components['route'], quote=True)}">
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>查询参数前缀</span>
            <input name="episode_query_prefix" type="text" value="{html.escape(components['query_prefix'], quote=True)}">
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>集数查询偏移</span>
            <input name="episode_start_number" type="number" step="1" value="{html.escape(start_number_value, quote=True)}">
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>集数</span>
            <input type="text" value="自动生成" readonly>
          </label>
          <label class="episodes-config__field" data-online-config>
            <span>其他</span>
            <input name="episode_other" type="text" value="{html.escape(components['other'], quote=True)}">
          </label>
          <label class="episodes-config__field episodes-config__field--wide" data-local-config>
            <span>本地番剧目录</span>
            <input name="local_media_dir" type="text" value="{html.escape(local_media_dir, quote=True)}" placeholder="/mnt/GameDriver/MediaLib/Anime/番剧名">
          </label>
        </div>
        <div class="episodes-config__actions">
          <button class="episodes-config__save" type="submit">保存配置</button>
        </div>
      </form>
    """
    encoded_slug = quote(str(anime["slug"]), safe="")
    has_bangumi = int(anime.get("bangumi_subject_id", 0) or 0) > 0
    is_playlist_mode = anime.get("resource_type") == "playlist"
    can_batch_mark = count > 0 and (mode == "local" or is_playlist_mode or has_bangumi)
    batch_toggle_button = (
        '<button class="episodes-panel__config-toggle" type="button" data-batch-mode-toggle aria-pressed="false">批量标记</button>'
        if can_batch_mark
        else ""
    )
    batch_toolbar = (
        f"""
      <div class="episodes-batch-bar" data-batch-toolbar hidden>
        <div class="episodes-batch-bar__info">
          <strong>已选 <span data-batch-count>0</span> 集</strong>
          <small>点击剧集勾选，按住 Shift 可连续选区</small>
        </div>
        <div class="episodes-batch-bar__actions">
          <button class="backup-button backup-button--secondary" type="button" data-batch-select-all>全选</button>
          <button class="backup-button backup-button--secondary" type="button" data-batch-select-unwatched>选未看</button>
          <button class="backup-button backup-button--secondary" type="button" data-batch-select-clear>清空</button>
          <button class="backup-button backup-button--success" type="button" data-batch-mark-watched disabled>标记已看</button>
          <button class="backup-button backup-button--danger" type="button" data-batch-mark-unwatched disabled>取消已看</button>
          <button class="backup-button backup-button--secondary" type="button" data-batch-exit>退出</button>
        </div>
        <p class="backup-message episodes-batch-bar__message" data-batch-message role="status" aria-live="polite" hidden></p>
      </div>
        """.strip()
        if can_batch_mark
        else ""
    )
    local_batch_attr = (
        f' data-local-batch-url="/anime/{encoded_slug}/episodes/batch-watched"'
        if (mode == "local" or is_playlist_mode)
        else ""
    )
    bgm_batch_attr = f' data-bgm-batch-url="/anime/{encoded_slug}/bangumi/episode"' if has_bangumi else ""
    return f"""
    <section class="episodes-panel" data-episodes-panel data-playback-mode="{mode}"{local_batch_attr}{bgm_batch_attr}>
      <div class="episodes-panel__head">
        <div class="episodes-panel__title">
          <p class="episodes-panel__eyebrow">Episodes</p>
          <h2>剧集</h2>
        </div>
        <div class="episodes-panel__status">
          <span class="episodes-panel__status-label">上一次播放</span>
          <span class="episodes-panel__status-value" data-last-played-value>{last_label}</span>
        </div>
        <div class="episodes-panel__head-actions">
          {batch_toggle_button}
          {config_button}
        </div>
      </div>
      {config_form}
      {batch_toolbar}
      {local_player}
      <div class="{episodes_container_class}">
        {episodes}
      </div>
    </section>
    """.strip()
