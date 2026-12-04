"""Wikipedia（英語版）の記事 HTML から取得する。

LICENSE: CC BY-SA 4.0（表示・継承が必要）。robots.txt は ``/w/`` と ``/api/`` を
Disallow しているため、matkit は記事 URL（``/wiki/<title>``）だけを使う。
"""

from __future__ import annotations

from urllib.parse import unquote, urlsplit

from matkit.errors import OfflineError, SourceError
from matkit.models import RawRequest
from matkit.sources.base import FetchedDocument, FetchOptions, Source
from matkit.sources.http import check_robots, now_utc, polite_get


class WikipediaSource(Source):
    id = "wikipedia"
    requires_network = True

    def fetch(self, options: FetchOptions) -> FetchedDocument:
        link = self.resolve_link(options)
        url = options.url or str(link.get("url") or "")
        if not url:
            raise SourceError("wikipedia record has no URL")
        record = link.get("record") or _title_from_url(url)
        material_key = link.get("material_key") or options.material
        material_hint = self.material_hint(options) or (record or None)
        access = self.access_policy()
        user_agent = access.user_agent

        if self.settings.offline:
            cached = self.settings.store.find_raw_by_url(url)
            if cached is None:
                raise OfflineError(
                    f"offline mode and no stored raw for {url}",
                    hint="オンラインで一度 fetch するか、--source file で保存済みファイルを使う",
                )
            return FetchedDocument(
                data=self.settings.store.read_raw_bytes(cached),
                url=url,
                source_id=self.id,
                source_label=self.label,
                content_type=cached.content_type,
                retrieved_at=cached.retrieved_at,
                license=cached.license,
                access=cached.access,
                request=cached.request,
                http_status=cached.http_status,
                record=cached.record,
                material_key=cached.material_key,
                material_hint=cached.material_hint,
                notes=[*cached.notes, "reused a stored raw (offline mode)"],
                from_cache=True,
            )

        allowed, rule, notes = check_robots(self.settings, url, user_agent)
        access.robots_checked = rule is not None
        access.robots_allowed = allowed
        access.robots_rule = rule
        response = polite_get(
            self.settings,
            url,
            user_agent=user_agent,
            min_interval_s=access.min_interval_s,
        )
        content_type = response.headers.get("content-type")
        if content_type and "html" not in content_type:
            raise SourceError(
                f"unexpected content type for {url}: {content_type}",
                hint="記事 HTML のみを対象にしている",
            )
        return FetchedDocument(
            data=response.content,
            url=str(response.url),
            source_id=self.id,
            source_label=self.label,
            content_type=content_type,
            retrieved_at=now_utc(),
            license=self.effective_license(options),
            access=access,
            request=RawRequest(
                method="GET", url=url, user_agent=user_agent, accept=response.headers.get("accept")
            ),
            http_status=response.status_code,
            record=record,
            material_key=material_key,
            material_hint=material_hint,
            notes=notes,
        )


def _title_from_url(url: str) -> str | None:
    parts = urlsplit(url)
    if "/wiki/" not in parts.path:
        return None
    return unquote(parts.path.split("/wiki/", 1)[1]).replace("_", " ")
