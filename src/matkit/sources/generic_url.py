"""任意 URL からの取得（利用者が指定した収集元）。

ライセンスは宣言しない。``--license`` を指定しなければ ``unknown`` として保存し、
推測で埋めない。robots.txt と利用条件は取得前に確認し、拒否なら取得しない。
"""

from __future__ import annotations

from matkit.errors import OfflineError, SourceError, UsageError
from matkit.models import RawRequest
from matkit.sources.base import FetchedDocument, FetchOptions, Source
from matkit.sources.http import check_robots, now_utc, polite_get


class GenericUrlSource(Source):
    id = "url"
    requires_network = True

    def search(self, query: str, *, limit: int = 20):  # noqa: D102 - カタログを持たない
        return []

    def fetch(self, options: FetchOptions) -> FetchedDocument:
        url = options.url
        if not url:
            raise UsageError(
                "--url is required for --source url",
                hint="matkit fetch --url https://example.com/data.html --license CC-BY-4.0",
            )
        access = self.access_policy()
        user_agent = access.user_agent
        if self.settings.offline:
            cached = self.settings.store.find_raw_by_url(url)
            if cached is None:
                raise OfflineError(f"offline mode and no stored raw for {url}")
            return FetchedDocument(
                data=self.settings.store.read_raw_bytes(cached),
                url=url,
                source_id=self.id,
                source_label=cached.source_label,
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
            self.settings, url, user_agent=user_agent, min_interval_s=access.min_interval_s
        )
        content_type = response.headers.get("content-type")
        if content_type and not any(
            token in content_type for token in ("html", "csv", "json", "pdf", "text/plain")
        ):
            raise SourceError(
                f"unsupported content type for {url}: {content_type}",
                hint="MVP は HTML / CSV / JSON を対象にする",
            )
        return FetchedDocument(
            data=response.content,
            url=str(response.url),
            source_id=self.id,
            source_label=options.label or self.label,
            content_type=content_type,
            retrieved_at=now_utc(),
            license=self.effective_license(options),
            access=access,
            request=RawRequest(method="GET", url=url, user_agent=user_agent),
            http_status=response.status_code,
            record=options.label,
            material_key=options.material,
            material_hint=options.material,
            notes=notes,
        )
