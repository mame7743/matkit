#!/usr/bin/env python3
"""UI スクリーンショットを撮る（ドキュメント用・ネットワーク不要）。

Qt 版の 6 タブ（既定 1280×860）と、狭幅 2 枚（既定 900×700）を保存する。
Retina などの高解像度環境では幅を `--width` に縮小して保存する。

    uv run python -m matkit.demo --out /tmp/ui-store
    uv run python scripts/capture_ui.py --store /tmp/ui-store --out docs/images/ui

画面なし環境では `QT_QPA_PLATFORM=offscreen` を付ける（フォント描画は環境依存）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from matkit.config import Settings
from matkit.qt.app import MainWindow, create_window

TABS = ("study", "materials", "sources", "profile", "agents", "env")


def _save(window: MainWindow, path: Path, width: int) -> None:
    pixmap = window.grab()
    if pixmap.width() > width:
        pixmap = pixmap.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap.save(str(path), "PNG")
    print(f"  {path} ({pixmap.width()}×{pixmap.height()})")


def capture(store: Path, out: Path, *, width: int, height: int, narrow: tuple[int, int]) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    settings = Settings(store_root=store, offline=True, store_origin="コマンドライン --store")
    window = create_window(settings)
    window.resize(width, height)
    window.show()
    app.processEvents()

    # Run 画面（プロファイルを選び、結果案まで進めた状態）
    run_view = window.run_view
    if run_view.profile_combo.count():
        run_view.approval_combo.setCurrentIndex(run_view.approval_combo.findData("auto"))
        run_view.start_run_now()
        app.processEvents()
        if run_view.value_table.rowCount():
            run_view.value_table.selectRow(0)
        app.processEvents()
        _save(window, out / "qt-run.png", width)
        window.show_mode(1)

    for index, name in enumerate(TABS):
        window.tabs.setCurrentIndex(index)
        app.processEvents()
        if name == "study":
            # 相関式（導出値）を持つ文書を開き、根拠が写るよう 1 行目を選ぶ
            entries = window.study_tab.entries
            target = next(
                (
                    position
                    for position, entry in enumerate(entries)
                    if entry.document and entry.document.correlations
                ),
                0,
            )
            window.study_tab.document_combo.setCurrentIndex(target)
            app.processEvents()
            window.study_tab.property_table.selectRow(0)
            app.processEvents()
        app.processEvents()
        _save(window, out / f"qt-{name}.png", width)

    window.resize(*narrow)
    for index, name in ((0, "study"), (1, "materials")):
        window.tabs.setCurrentIndex(index)
        app.processEvents()
        app.processEvents()
        _save(window, out / f"qt-{name}-narrow.png", width)

    window.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True, help="表示するストア")
    parser.add_argument("--out", type=Path, default=Path("docs/images/ui"), help="保存先")
    parser.add_argument("--width", type=int, default=1280, help="保存する画像の幅")
    parser.add_argument("--height", type=int, default=860, help="ウィンドウの高さ")
    parser.add_argument(
        "--narrow",
        default="900x700",
        help="狭幅のウィンドウサイズ（例: 900x700）",
    )
    args = parser.parse_args()

    if not args.store.exists():
        print(f"store not found: {args.store}", file=sys.stderr)
        print("先に: uv run python -m matkit.demo --out <store>", file=sys.stderr)
        return 3
    narrow_width, _, narrow_height = args.narrow.partition("x")
    narrow = (int(narrow_width), int(narrow_height or 700))

    print(f"capture: {args.store} → {args.out}")
    return capture(args.store, args.out, width=args.width, height=args.height, narrow=narrow)


if __name__ == "__main__":
    raise SystemExit(main())
