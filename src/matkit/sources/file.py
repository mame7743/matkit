"""手元のファイル（CSV / HTML / JSON / PDF）を収集元として取り込む。

ネットワークを使わないため、保存済み原本の再処理とテストの土台になる。
ライセンスは利用者が ``--license`` で明示しない限り ``unknown`` とする。
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit

from matkit.errors import DataError, UsageError
from matkit.models import RawRequest
from matkit.sources.base import FetchedDocument, FetchOptions, Source
from matkit.sources.http import now_utc
from matkit.store import ext_for_path

_CONTENT_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".csv": "text/csv",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
}


class LocalFileSource(Source):
    id = "file"
    requires_network = False

    def search(self, query: str, *, limit: int = 20):  # noqa: D102 - カタログを持たない
        return []

    def fetch(self, options: FetchOptions) -> FetchedDocument:
        target = options.url
        if not target:
            raise UsageError(
                "--url (file path) is required for --source file",
                hint="matkit fetch --source file --url ./data/copper.csv --license CC0-1.0",
            )
        path = _to_path(target)
        try:
            data = path.read_bytes()
        except FileNotFoundError as exc:
            raise DataError(f"file not found: {path}") from exc
        except OSError as exc:
            raise DataError(f"cannot read {path}: {exc}") from exc
        suffix = ext_for_path(path)
        access = self.access_policy()
        return FetchedDocument(
            data=data,
            url=options.source_url or str(path.resolve()),
            source_id=self.id,
            source_label=options.label or self.label,
            content_type=_CONTENT_TYPES.get(suffix, "application/octet-stream"),
            retrieved_at=now_utc(),
            license=self.effective_license(options),
            access=access,
            request=RawRequest(method="READ", url=str(path.resolve()), user_agent=""),
            http_status=None,
            record=path.name,
            material_key=options.material,
            material_hint=options.material,
            notes=[f"local file: {path.resolve()}"],
        )


def _to_path(target: str) -> Path:
    if target.startswith("file://"):
        return Path(unquote(urlsplit(target).path))
    return Path(target).expanduser()
