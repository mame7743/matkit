"""Qt デスクトップ GUI（任意依存）。

PySide6 は `matkit[qt]`（`uv sync --extra qt`）で入る。未導入でも matkit の
CLI / Python API は動く。`open_window()` は PySide6 が無ければ `ToolError` を投げる。
"""

from __future__ import annotations

from matkit.errors import ToolError

INSTALL_HINT = "uv sync --extra qt  (or: pip install 'matkit[qt]')"


def require_pyside6() -> None:
    try:
        import PySide6  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 環境依存
        raise ToolError(
            "the Qt GUI requires PySide6, which is not installed",
            hint=INSTALL_HINT,
        ) from exc


__all__ = ["INSTALL_HINT", "require_pyside6"]
