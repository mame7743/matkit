"""NIST Cryogenics（TRC）の材料物性ページから曲線フィット係数を取得する。

ページ構成（2026-12 時点で確認）:

- ``<h1>Material Properties: OFHC Copper (UNS C10100/C10200)</h1>``
- ``<table class="properties">`` … 列ごとに物性、行に ``UNITS`` / 係数 ``a``〜``i`` /
  ``data range`` / ``equation range`` / ``curve fit % error relative to data``
- ``<table class="equation">`` … 式の形（例 ``log10 y = a+b(log10 T)+…``）が文章で書かれる

LICENSE: 米国政府の著作物（NIST）。matkit は「public-domain-us-government」として
記録し、帰属（NIST/TRC）と出典 URL を保持する。**曲線フィット係数は物性値ではない**
ため、物性値は `matkit evaluate` で計算し、`derivation` に相関式・温度・適合誤差を残す。
"""

from __future__ import annotations

from matkit.errors import OfflineError, SourceError
from matkit.models import RawRequest
from matkit.sources.base import FetchedDocument, FetchOptions, Source
from matkit.sources.http import check_robots, now_utc, polite_get


class NistTrcSource(Source):
    id = "nist_trc"
    requires_network = True

    def fetch(self, options: FetchOptions) -> FetchedDocument:
        link = self.resolve_link(options)
        url = options.url or str(link.get("url") or "")
        if not url:
            raise SourceError("nist_trc record has no URL")
        record = link.get("record")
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
            self.settings, url, user_agent=user_agent, min_interval_s=access.min_interval_s
        )
        content_type = response.headers.get("content-type")
        if content_type and "html" not in content_type:
            raise SourceError(f"unexpected content type for {url}: {content_type}")
        return FetchedDocument(
            data=response.content,
            url=str(response.url),
            source_id=self.id,
            source_label=self.label,
            content_type=content_type,
            retrieved_at=now_utc(),
            license=self.effective_license(options),
            access=access,
            request=RawRequest(method="GET", url=url, user_agent=user_agent),
            http_status=response.status_code,
            record=record,
            material_key=link.get("material_key") or options.material,
            material_hint=self.material_hint(options),
            notes=notes,
        )
