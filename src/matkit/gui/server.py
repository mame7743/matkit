"""ローカル GUI（読み取り専用の調査画面と設定）。

単一利用者・ループバック限定の HTTP サーバー。標準ライブラリだけで動かし、
`markdown` / Web フレームワーク / 外部 CDN に依存しない。

設計方針（`docs/10-gui-design.md`）:

- 既定で 127.0.0.1 だけを listen する。外部公開の機能は提供しない。
- 起動ごとのトークンを HTML に埋め、`/api/*` はトークン・Host・Origin を検査する。
- 画面は材料文書を**無改変で表示**する。Coverage・比較の算定は未実装なので、
  状態を捏造せず「未実装」と表示する。
- 任意パスの読み書き API を作らない。文書は起動時に指定されたものと
  `studies/` 配下のプロファイルだけを扱う。
"""

from __future__ import annotations

import json
import secrets
import socket
import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from matkit import __version__
from matkit.config import Settings
from matkit.errors import MatkitError
from matkit.models import SCHEMA_VERSION, MaterialDocument
from matkit.store import dump_json
from matkit.workspace import DocumentEntry, Workspace, WorkspaceError

STATIC_DIR = Path(__file__).with_name("static")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
INDEX_FILE = "index.html"


class GuiError(Exception):
    """API のエラー。`status` と `code` を HTTP 応答へ引き継ぐ。"""

    def __init__(self, status: HTTPStatus, code: str, message: str, hint: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ok": False,
            "errors": [{"code": self.code, "message": self.message}],
        }
        if self.hint:
            body["errors"][0]["hint"] = self.hint
        return body


@dataclass
class GuiConfig:
    """サーバーの設定。`documents` は利用者が明示した材料文書。"""

    settings: Settings
    documents: list[Path] = field(default_factory=list)
    quiet: bool = False


class GuiState:
    """サーバーが公開する状態。データ操作は `Workspace` に委譲する。"""

    def __init__(self, config: GuiConfig) -> None:
        self.config = config
        self.settings = config.settings
        self.token = secrets.token_urlsafe(32)
        self.workspace = Workspace(settings=config.settings, documents_paths=config.documents)

    # --- 文書 ---
    def documents(self) -> list[DocumentEntry]:
        return self.workspace.documents()

    def find_document(self, entry_id: str) -> DocumentEntry:
        return self.workspace.find_document(entry_id)

    def raw_availability(self, document: MaterialDocument) -> dict[str, Any]:
        return self.workspace.raw_availability(document)

    # --- 設定・収集元 ---
    def settings_view(self) -> dict[str, Any]:
        return self.workspace.settings_view()

    def sources_view(self) -> dict[str, Any]:
        return self.workspace.sources()

    def save_local_source(self, body: Any) -> dict[str, Any]:
        return self.workspace.save_local_source(body)

    def delete_local_source(self, source_id: str) -> dict[str, Any]:
        return self.workspace.delete_local_source(source_id)

    def unit_check(self) -> dict[str, Any]:
        return self.workspace.unit_check()

    # --- 集計 ---
    def materials_view(self) -> dict[str, Any]:
        return self.workspace.materials()

    def agents_view(self) -> dict[str, Any]:
        return self.workspace.agents()

    # --- プロファイル ---
    def profiles(self) -> list[dict[str, Any]]:
        return self.workspace.profiles()

    def get_profile(self, profile_id: str) -> dict[str, Any]:
        return self.workspace.profile(profile_id)

    def save_profile(self, body: Any) -> dict[str, Any]:
        return self.workspace.save_profile(body)


class _Handler(BaseHTTPRequestHandler):
    server_version = f"matkit-gui/{__version__}"
    protocol_version = "HTTP/1.1"

    # 注入: GuiServer が __init__ 前にクラス属性として渡す
    state: GuiState

    # --- ログ ---
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 基底の名前
        if getattr(self, "quiet", False):
            return
        super().log_message(format, *args)

    # --- 応答 ---
    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str,
        *,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        self._send(status, dump_json(payload).encode(), "application/json; charset=utf-8")

    def _error(self, exc: GuiError) -> None:
        self._json(exc.status, exc.payload())

    # --- 検査 ---
    def _check_host(self) -> None:
        raw = self.headers.get("Host") or ""
        host = raw[1:].split("]")[0] if raw.startswith("[") else raw.split(":")[0]
        if host not in LOOPBACK:
            raise GuiError(HTTPStatus.FORBIDDEN, "host_not_allowed", "Host が許可されていない")

    def _check_token(self) -> None:
        if self.headers.get("X-Matkit-Token") != self.state.token:
            raise GuiError(
                HTTPStatus.FORBIDDEN,
                "token_required",
                "セッショントークンがありません",
                hint="画面を開き直す",
            )

    def _check_origin(self) -> None:
        """状態変更は同一オリジンからのみ受け付ける（CSRF 対策）。"""
        for header in ("Origin", "Referer"):
            value = self.headers.get(header)
            if not value:
                continue
            parsed = urlparse(value)
            if parsed.hostname not in LOOPBACK:
                raise GuiError(
                    HTTPStatus.FORBIDDEN,
                    "origin_not_allowed",
                    f"{header} が許可されていない",
                )

    def _body(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            raise GuiError(HTTPStatus.BAD_REQUEST, "empty_body", "本文がありません")
        if length > 1_000_000:
            raise GuiError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body_too_large", "本文が大きすぎる"
            )
        raw = self.rfile.read(length)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GuiError(
                HTTPStatus.BAD_REQUEST, "invalid_json", f"JSON として読めない: {exc}"
            ) from None

    # --- ルーティング ---
    def do_GET(self) -> None:  # noqa: N802 - 基底クラスの名前
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        self.quiet = self.state.config.quiet
        path = unquote(urlparse(self.path).path)
        try:
            self._check_host()
            if path in {"/", f"/{INDEX_FILE}"}:
                self._index()
                return
            if path.startswith("/static/"):
                self._static(path.removeprefix("/static/"))
                return
            if not path.startswith("/api/"):
                raise GuiError(HTTPStatus.NOT_FOUND, "not_found", "そのパスは無い")
            self._check_token()
            self._api(method, path.removeprefix("/api/"))
        except GuiError as exc:
            self._error(exc)
        except WorkspaceError as exc:
            self._error(
                GuiError(
                    HTTPStatus(exc.status),
                    exc.code,
                    exc.message,
                    exc.hint,
                )
            )
        except MatkitError as exc:
            self._error(GuiError(HTTPStatus.BAD_REQUEST, exc.code, exc.message, exc.hint))
        except Exception as exc:  # noqa: BLE001 - 画面へは 500 として返す
            self._error(
                GuiError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "internal",
                    f"{type(exc).__name__}: {exc}",
                )
            )

    def _index(self) -> None:
        html = (STATIC_DIR / INDEX_FILE).read_text(encoding="utf-8")
        body = html.replace("__MATKIT_TOKEN__", self.state.token)
        self._send(
            HTTPStatus.OK,
            body.encode(),
            "text/html; charset=utf-8",
            extra={
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
                    "form-action 'none'; frame-ancestors 'none'"
                )
            },
        )

    def _static(self, name: str) -> None:
        target = (STATIC_DIR / name).resolve()
        if STATIC_DIR.resolve() not in target.parents or not target.is_file():
            raise GuiError(HTTPStatus.NOT_FOUND, "not_found", "そんなファイルは無い")
        content_type = {
            ".js": "text/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".html": "text/html; charset=utf-8",
        }.get(target.suffix, "application/octet-stream")
        self._send(HTTPStatus.OK, target.read_bytes(), content_type)

    def _api(self, method: str, route: str) -> None:
        state = self.state
        parts = [part for part in route.split("/") if part]

        if method == "GET" and parts == ["meta"]:
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "data": {
                        "app_version": __version__,
                        "envelope_version": "0.1.0",
                        "document_schema_version": SCHEMA_VERSION,
                        "store_root": str(state.settings.store_root),
                        "offline": state.settings.offline,
                        "network": "disabled",
                        "network_note": "GUI は取得・送信を行わない（設定の offline とは別）",
                        "gui_scope": "browse-and-settings",
                        "coverage": {
                            "implemented": False,
                            "note": "Coverage・比較は未実装。状態は表示しない",
                        },
                    },
                },
            )
            return

        if method == "GET" and parts == ["documents"]:
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "data": {"documents": [entry.summary() for entry in state.documents()]},
                },
            )
            return

        if method == "GET" and len(parts) == 2 and parts[0] == "documents":
            entry = state.find_document(parts[1])
            if entry.document is None:
                raise GuiError(
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                    "document_unreadable",
                    entry.error or "文書を読めない",
                )
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "data": {
                        "path": str(entry.path),
                        "sha256": entry.sha256,
                        "document": entry.document.model_dump(mode="json"),
                        "raws": state.raw_availability(entry.document),
                        "read_only": True,
                    },
                },
            )
            return

        if method == "GET" and parts == ["sources"]:
            self._json(HTTPStatus.OK, {"ok": True, "data": state.sources_view()})
            return

        if method == "GET" and parts == ["materials"]:
            self._json(HTTPStatus.OK, {"ok": True, "data": state.materials_view()})
            return

        if method == "GET" and parts == ["agents"]:
            self._json(HTTPStatus.OK, {"ok": True, "data": state.agents_view()})
            return

        if method == "POST" and parts == ["sources", "local"]:
            self._check_origin()
            self._json(HTTPStatus.OK, {"ok": True, "data": state.save_local_source(self._body())})
            return

        if method == "DELETE" and len(parts) == 3 and parts[:2] == ["sources", "local"]:
            self._check_origin()
            self._json(HTTPStatus.OK, {"ok": True, "data": state.delete_local_source(parts[2])})
            return

        if method == "GET" and parts == ["settings"]:
            self._json(HTTPStatus.OK, {"ok": True, "data": state.settings_view()})
            return

        if method == "POST" and parts == ["unit", "check"]:
            self._check_origin()
            self._json(HTTPStatus.OK, {"ok": True, "data": state.unit_check()})
            return

        if method == "GET" and parts == ["profiles"]:
            self._json(HTTPStatus.OK, {"ok": True, "data": {"profiles": state.profiles()}})
            return

        if len(parts) == 2 and parts[0] == "profiles":
            profile_id = parts[1]
            if method == "GET":
                self._json(
                    HTTPStatus.OK,
                    {"ok": True, "data": {"profile": state.get_profile(profile_id)}},
                )
                return
            if method == "PUT":
                self._check_origin()
                body = self._body()
                if isinstance(body, dict) and body.get("profile_id") not in {None, profile_id}:
                    raise GuiError(
                        HTTPStatus.BAD_REQUEST,
                        "profile_id_mismatch",
                        "URL と profile_id が一致しない",
                    )
                self._json(HTTPStatus.OK, {"ok": True, "data": state.save_profile(body)})
                return

        raise GuiError(HTTPStatus.NOT_FOUND, "not_found", "その API は無い")


class GuiServer:
    """`ThreadingHTTPServer` の薄いラッパー。テストではスレッドで起動する。"""

    def __init__(self, config: GuiConfig, *, host: str = "127.0.0.1", port: int = 0) -> None:
        if host not in LOOPBACK:
            raise ValueError(f"GUI may only listen on loopback, not {host!r}")
        self.state = GuiState(config)
        handler = type("Handler", (_Handler,), {"state": self.state})
        server_class = ThreadingHTTPServer
        if ":" in host:
            server_class = type(
                "ThreadingHTTPServerV6",
                (ThreadingHTTPServer,),
                {"address_family": socket.AF_INET6},
            )
        self.httpd = server_class((host, port), handler)
        self.httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    # --- 情報 ---
    @property
    def token(self) -> str:
        return self.state.token

    @property
    def host(self) -> str:
        return str(self.httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/"

    # --- 実行 ---
    def serve_forever(self) -> None:
        self.httpd.serve_forever()

    def start(self) -> GuiServer:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> GuiServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def create_server(
    settings: Settings,
    *,
    documents: list[Path] | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    quiet: bool = False,
) -> GuiServer:
    """テストと CLI の共通入口。"""
    return GuiServer(
        GuiConfig(settings=settings, documents=documents or [], quiet=quiet),
        host=host,
        port=port,
    )
