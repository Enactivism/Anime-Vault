from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


BANGUMI_API_BASE = "https://api.bgm.tv"
BANGUMI_TOKEN_URL = "https://next.bgm.tv/demo/access-token"
BANGUMI_APP_DOCS_URL = "https://bangumi.github.io/api/"
BANGUMI_DEVELOPER_URL = "https://bgm.tv/dev/app"
DEFAULT_USER_AGENT = "Enactivism/Anime-Vault/1.0 (https://github.com/Enactivism/Anime-Vault)"

COLLECTION_STATUS_LABELS: dict[int, str] = {
    0: "未收藏",
    1: "想看",
    2: "看过",
    3: "在看",
    4: "搁置",
    5: "抛弃",
}

EPISODE_STATUS_LABELS: dict[int, str] = {
    0: "未看",
    1: "想看",
    2: "看过",
    3: "抛弃",
}

_SUBJECT_URL_RE = re.compile(
    r"(?:https?://)?(?:bgm\.tv|bangumi\.tv|chii\.in)/subject/(\d+)",
    re.IGNORECASE,
)


class BangumiError(RuntimeError):
    """Error raised when communicating with the Bangumi API."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


def parse_subject_id(raw_value: str | int | None) -> int:
    """Parse a Bangumi subject ID from plain digits or a subject URL."""
    if raw_value is None:
        return 0
    if isinstance(raw_value, bool):
        raise ValueError("Bangumi 条目 ID 无效。")
    if isinstance(raw_value, int):
        if raw_value < 0:
            raise ValueError("Bangumi 条目 ID 不能为负数。")
        return raw_value
    text = str(raw_value).strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    match = _SUBJECT_URL_RE.search(text)
    if match:
        return int(match.group(1))
    raise ValueError("Bangumi 条目 ID 无效，请填写纯数字 ID 或 bgm.tv/subject/数字 链接。")


def normalize_user_agent(raw_value: str | None) -> str:
    value = (raw_value or "").strip()
    if value:
        return value
    env_value = os.environ.get("BANGUMI_USER_AGENT", "").strip()
    return env_value or DEFAULT_USER_AGENT


def format_token_hint(token: str) -> str:
    cleaned = token.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "••••"
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


def _extract_error_message(raw_body: bytes, status: int) -> str:
    detail = ""
    if raw_body:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
            if isinstance(payload, dict):
                detail = str(payload.get("description") or payload.get("title") or "").strip()
        except (UnicodeDecodeError, json.JSONDecodeError):
            detail = ""

    if status == 401:
        return "Bangumi 访问令牌无效或已过期，请检查令牌后重试。"
    if status == 403:
        return "Bangumi 拒绝访问，请确认令牌权限和 User-Agent 设置。"
    if status == 404:
        return detail or "在 Bangumi 上未找到对应的条目或记录。"
    if status == 429:
        return "Bangumi API 请求过于频繁，请稍后再试。"
    if status >= 500:
        return f"Bangumi 服务器暂时异常（HTTP {status}）。"
    if detail:
        return f"Bangumi API 错误（HTTP {status}）：{detail}"
    return f"Bangumi API 请求失败（HTTP {status}）。"


class BangumiClient:
    """Minimal Bangumi v0 OpenAPI client using only Python stdlib."""

    def __init__(
        self,
        access_token: str,
        user_agent: str = "",
        timeout: float = 12.0,
        base_url: str = BANGUMI_API_BASE,
    ) -> None:
        self.access_token = access_token.strip()
        if not self.access_token:
            raise BangumiError("请先配置 Bangumi Personal Access Token。", status=401)
        self.user_agent = normalize_user_agent(user_agent)
        self.timeout = timeout
        self.base_url = base_url.rstrip("/")

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            url = f"{url}?{query}"

        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
            "User-Agent": self.user_agent,
        }
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw_error = exc.read()
            raise BangumiError(
                _extract_error_message(raw_error, exc.code),
                status=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BangumiError(f"无法连接 Bangumi API：{exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BangumiError("Bangumi API 返回了无法解析的数据。") from exc

    def get_me(self) -> dict[str, Any]:
        data = self._request("GET", "/v0/me")
        if not isinstance(data, dict) or not data.get("username"):
            raise BangumiError("未能获取 Bangumi 用户信息，请检查令牌是否有效。")
        return data

    def search_anime(self, keyword: str, limit: int = 8) -> list[dict[str, Any]]:
        cleaned = keyword.strip()
        if not cleaned:
            return []
        safe_limit = max(1, min(20, int(limit)))
        data = self._request(
            "POST",
            "/v0/search/subjects",
            params={"limit": safe_limit, "offset": 0},
            payload={"keyword": cleaned, "filter": {"type": [2]}},
        )
        items = data.get("data", []) if isinstance(data, dict) else []
        results: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            images = item.get("images") if isinstance(item.get("images"), dict) else {}
            results.append(
                {
                    "id": int(item["id"]),
                    "name": str(item.get("name", "") or ""),
                    "name_cn": str(item.get("name_cn", "") or ""),
                    "date": str(item.get("date", "") or ""),
                    "eps": int(item.get("eps") or item.get("total_episodes") or 0),
                    "image": str(
                        images.get("small")
                        or images.get("grid")
                        or images.get("common")
                        or ""
                    ),
                    "url": f"https://bgm.tv/subject/{int(item['id'])}",
                }
            )
        return results

    def get_subject(self, subject_id: int) -> dict[str, Any]:
        data = self._request("GET", f"/v0/subjects/{int(subject_id)}")
        if not isinstance(data, dict):
            raise BangumiError("未找到对应的 Bangumi 条目。", status=404)
        return data

    def get_user_collection(self, username: str, subject_id: int) -> dict[str, Any] | None:
        encoded_user = urllib.parse.quote(username.strip(), safe="")
        try:
            data = self._request(
                "GET",
                f"/v0/users/{encoded_user}/collections/{int(subject_id)}",
            )
        except BangumiError as exc:
            if exc.status == 404:
                return None
            raise
        return data if isinstance(data, dict) else None

    def set_collection_status(self, subject_id: int, collection_type: int) -> None:
        if collection_type not in (1, 2, 3, 4, 5):
            raise ValueError("收藏状态无效。")
        self._request(
            "POST",
            f"/v0/users/-/collections/{int(subject_id)}",
            payload={"type": int(collection_type)},
        )

    def get_user_episodes(
        self, subject_id: int, limit: int = 100
    ) -> tuple[list[dict[str, Any]], int]:
        """Fetch all main-story episodes (episode_type=0) with user statuses."""
        episodes: list[dict[str, Any]] = []
        offset = 0
        total = 0
        safe_limit = max(1, min(100, int(limit)))

        while True:
            data = self._request(
                "GET",
                f"/v0/users/-/collections/{int(subject_id)}/episodes",
                params={
                    "offset": offset,
                    "limit": safe_limit,
                    "episode_type": 0,
                },
            )
            if not isinstance(data, dict):
                break
            chunk = data.get("data", [])
            if not isinstance(chunk, list) or not chunk:
                break
            total = int(data.get("total") or total or 0)
            for entry in chunk:
                if not isinstance(entry, dict):
                    continue
                ep = entry.get("episode")
                if not isinstance(ep, dict) or not ep.get("id"):
                    continue
                raw_sort = ep.get("sort", 0)
                try:
                    sort_value = float(raw_sort)
                except (TypeError, ValueError):
                    sort_value = 0.0
                raw_ep = ep.get("ep", 0)
                try:
                    ep_value = float(raw_ep) if raw_ep not in (None, "") else 0.0
                except (TypeError, ValueError):
                    ep_value = 0.0
                try:
                    status = int(entry.get("type", 0) or 0)
                except (TypeError, ValueError):
                    status = 0
                episodes.append(
                    {
                        "id": int(ep["id"]),
                        "sort": sort_value,
                        "ep": ep_value,
                        "name": str(ep.get("name", "") or ""),
                        "name_cn": str(ep.get("name_cn", "") or ""),
                        "status": status,
                    }
                )
            offset += len(chunk)
            if len(chunk) < safe_limit or (total and offset >= total):
                break

        episodes.sort(key=lambda item: (item["sort"], item["id"]))
        return episodes, total or len(episodes)

    def set_episode_status(self, episode_id: int, status: int) -> None:
        if status not in EPISODE_STATUS_LABELS:
            raise ValueError("单集状态无效。")
        self._request(
            "PUT",
            f"/v0/users/-/collections/-/episodes/{int(episode_id)}",
            payload={"type": int(status)},
        )

    def batch_set_episode_status(
        self, subject_id: int, episode_ids: list[int], status: int
    ) -> None:
        if status not in EPISODE_STATUS_LABELS:
            raise ValueError("单集状态无效。")
        clean_ids = [int(ep_id) for ep_id in episode_ids if int(ep_id) > 0]
        if not clean_ids:
            return
        self._request(
            "PATCH",
            f"/v0/users/-/collections/{int(subject_id)}/episodes",
            payload={"episode_id": clean_ids, "type": int(status)},
        )


def match_episode_number(episode: dict[str, Any], target_number: int) -> bool:
    """Return True if a Bangumi episode entry matches the displayed episode number."""
    for key in ("ep", "sort"):
        raw = episode.get(key)
        if raw in (None, ""):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value == float(target_number):
            return True
    return False


def find_episode_by_number(
    episodes: list[dict[str, Any]], episode_number: int
) -> dict[str, Any] | None:
    for episode in episodes:
        if match_episode_number(episode, episode_number):
            return episode
    return None


def find_episodes_up_to(
    episodes: list[dict[str, Any]], episode_number: int
) -> list[dict[str, Any]]:
    matched: list[dict[str, Any]] = []
    for episode in episodes:
        raw = episode.get("ep") or episode.get("sort") or 0
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if 0 < value <= float(episode_number):
            matched.append(episode)
    return matched


def compute_watched_count(episodes: list[dict[str, Any]]) -> int:
    return sum(1 for episode in episodes if int(episode.get("status", 0) or 0) == 2)


def watched_episode_numbers(episodes: list[dict[str, Any]]) -> set[int]:
    watched: set[int] = set()
    for episode in episodes:
        if int(episode.get("status", 0) or 0) != 2:
            continue
        raw = episode.get("ep") or episode.get("sort") or 0
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value.is_integer():
            watched.add(int(value))
    return watched


def pull_subject_state(
    client: BangumiClient,
    username: str,
    subject_id: int,
) -> dict[str, Any]:
    """Fetch collection status and main-story episode states for a subject."""
    collection = client.get_user_collection(username, subject_id)
    subject_name = ""
    collection_type = 0
    total_episodes = 0

    if collection is not None:
        collection_type = int(collection.get("type", 0) or 0)
        subject_info = collection.get("subject")
        if isinstance(subject_info, dict):
            subject_name = str(
                subject_info.get("name_cn") or subject_info.get("name") or ""
            ).strip()
            total_episodes = int(subject_info.get("eps") or 0)

    if not subject_name:
        subject = client.get_subject(subject_id)
        subject_name = str(
            subject.get("name_cn") or subject.get("name") or ""
        ).strip()
        total_episodes = int(
            subject.get("eps") or subject.get("total_episodes") or total_episodes or 0
        )

    episodes: list[dict[str, Any]] = []
    ep_status = 0
    try:
        episodes, fetched_total = client.get_user_episodes(subject_id)
        if fetched_total > total_episodes:
            total_episodes = fetched_total
        ep_status = compute_watched_count(episodes)
    except BangumiError as exc:
        # Uncollected subjects may return 404 on user episode collection endpoints.
        if exc.status != 404:
            raise
        if collection is not None:
            ep_status = int(collection.get("ep_status", 0) or 0)

    if collection is not None and not episodes:
        ep_status = int(collection.get("ep_status", 0) or ep_status)

    return {
        "subject_id": int(subject_id),
        "collection_type": collection_type,
        "ep_status": ep_status,
        "total_episodes": total_episodes or len(episodes),
        "subject_name": subject_name,
        "episodes": episodes,
        "synced_at": time.time(),
    }
