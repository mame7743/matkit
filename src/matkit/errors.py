"""matkit の例外と終了コード。

終了コードは AI エージェント向けの公開インターフェースなので、変更しない。
"""

from __future__ import annotations

EXIT_OK = 0
#: check がエラーを検出した（または --strict で警告を検出した）。
EXIT_INVALID = 1
#: 引数・サブコマンドの誤り。
EXIT_USAGE = 2
#: 入力データ（ファイル・JSON・スキーマ）の誤り。
EXIT_DATA = 3
#: 収集元・ネットワーク・アクセス方針（robots.txt など）の問題。
EXIT_SOURCE = 4
#: 抽出の失敗（対象が無い、形式が非対応、1 件も抽出できなかった）。
EXIT_EXTRACT = 5
#: 外部ツール（`unit`）が見つからない、または呼び出しに失敗した。
EXIT_TOOL = 6
#: matkit 自身の想定外の不具合。
EXIT_INTERNAL = 70


class MatkitError(Exception):
    """matkit の全エラーの基底クラス。"""

    exit_code = EXIT_INTERNAL
    code = "internal_error"

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        return payload


class UsageError(MatkitError):
    exit_code = EXIT_USAGE
    code = "usage"


class DataError(MatkitError):
    exit_code = EXIT_DATA
    code = "invalid_data"


class SourceError(MatkitError):
    exit_code = EXIT_SOURCE
    code = "source_error"


class AccessDenied(SourceError):
    """robots.txt もしくは利用条件により取得しない。"""

    code = "access_denied"


class OfflineError(SourceError):
    """--offline またはオフライン設定で取得が必要になった。"""

    code = "offline"


class ExtractionError(MatkitError):
    exit_code = EXIT_EXTRACT
    code = "extraction_failed"


class ToolError(MatkitError):
    exit_code = EXIT_TOOL
    code = "tool_error"
