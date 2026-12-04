"""HTTP 取得の礼儀（robots.txt・アクセス間隔・User-Agent）をまとめる。

robots.txt は取得して保存し、判定結果を RawRecord に残す。拒否された場合は
取得しない（`AccessDenied`）。robots.txt 自体が取得できない場合は「不明」として
記録したうえで続行し、その事実を note に残す（推測で許可とも拒否とも書かない）。
"""

from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from matkit.config import Settings
from matkit.errors import AccessDenied, SourceError

ROBOTS_TTL_S = 24 * 60 * 60
_LAST_REQUEST: dict[str, float] = {}


def host_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def robots_url(url: str) -> str:
    return f"{host_of(url)}/robots.txt"


def _cached_robots(settings: Settings, url: str) -> tuple[str | None, bool]:
    """(robots.txt 本文, キャッシュが新しかったか)。"""
    host = urlsplit(url).netloc.replace(":", "_")
    path = settings.store.cache_path("robots", f"{host}.txt")
    if not path.exists():
        return None, False
    age = time.time() - path.stat().st_mtime
    text = path.read_text(encoding="utf-8", errors="replace")
    return text, age < ROBOTS_TTL_S


def _fetch_robots(settings: Settings, url: str, user_agent: str) -> str | None:
    target = robots_url(url)
    try:
        response = httpx.get(
            target,
            headers={"User-Agent": user_agent, "Accept": "text/plain"},
            timeout=settings.timeout_s,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        return None
    if response.status_code >= 400:
        # robots.txt が無い（404 など）なら制限は宣言されていない。
        return ""
    text = response.text
    path = settings.store.cache_path("robots", f"{urlsplit(url).netloc.replace(':', '_')}.txt")
    with contextlib.suppress(OSError):
        path.write_text(text, encoding="utf-8")
    return text


def check_robots(
    settings: Settings, url: str, user_agent: str
) -> tuple[bool | None, str | None, list[str]]:
    """(許可, 適用ルール, notes)。許可が不明なら None。"""
    notes: list[str] = []
    if settings.offline:
        return None, None, ["robots.txt not checked (offline)"]
    text, fresh = _cached_robots(settings, url)
    if text is None or not fresh:
        fetched = _fetch_robots(settings, url, user_agent)
        if fetched is None:
            notes.append(f"robots.txt could not be retrieved from {robots_url(url)}")
            return None, None, notes
        text = fetched
    if not text.strip():
        notes.append(f"robots.txt is empty at {robots_url(url)} (no restrictions declared)")
        return True, f"{robots_url(url)}: empty (no restrictions declared)", notes
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    allowed = parser.can_fetch(user_agent or "*", url)
    rule = f"{robots_url(url)}: {'allow' if allowed else 'disallow'} {url}"
    if not allowed:
        raise AccessDenied(
            f"robots.txt disallows fetching {url}",
            hint=(
                "この収集元は matkit から取得しない。利用条件を確認し、"
                "許可された方法（API・ダウンロード・手元のファイル）を使うこと。"
            ),
        )
    return allowed, rule, notes


def polite_get(
    settings: Settings,
    url: str,
    *,
    user_agent: str,
    min_interval_s: float,
    accept: str = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
) -> httpx.Response:
    """アクセス間隔を守って 1 回だけ GET する。"""
    if settings.offline:
        raise SourceError(
            "network access is disabled (offline mode)", hint="MATKIT_OFFLINE=0 で解除できる"
        )
    host = host_of(url)
    last = _LAST_REQUEST.get(host)
    if last is not None and min_interval_s > 0:
        wait = min_interval_s - (time.monotonic() - last)
        if wait > 0:
            time.sleep(wait)
    headers = {"User-Agent": user_agent, "Accept": accept, "Accept-Language": "en;q=0.9"}
    try:
        response = httpx.get(
            url,
            headers=headers,
            timeout=settings.timeout_s,
            follow_redirects=True,
        )
    except httpx.HTTPError as exc:
        raise SourceError(
            f"failed to fetch {url}: {exc}",
            hint="ネットワークと URL を確認する。オフラインなら保存済み raw を使う。",
        ) from exc
    finally:
        _LAST_REQUEST[host] = time.monotonic()
    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", "unknown")
        raise SourceError(
            f"rate limited by {host} (429, Retry-After: {retry_after})",
            hint="アクセス頻度を下げる。取得済みの原本を再利用すること。",
        )
    if response.status_code >= 400:
        raise SourceError(f"HTTP {response.status_code} for {url}")
    return response


def now_utc() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)
