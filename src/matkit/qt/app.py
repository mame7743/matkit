"""Qt デスクトップ GUI（読み取り専用の調査画面と設定）。

`matkit qt` で起動する。データ操作は `matkit.workspace.Workspace` に委譲し、
この層は表示・入力・確認だけを持つ。

- ネットワークを使わない（取得・送信の機能を持たない）。
- 材料文書は**無改変で表示**する。Coverage・比較は未実装なので状態を捏造しない。
- ローカル記録（URL/API/PDF/Excel など）は候補メモであり、取得を有効化しない。

PySide6 は任意依存（`uv sync --extra qt`）。無い場合は起動時に案内を出す。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from matkit.config import Settings
from matkit.workspace import DocumentEntry, Workspace, WorkspaceError

PROPERTY_LABELS = {
    "density": "密度",
    "youngs_modulus": "ヤング率",
    "shear_modulus": "せん断弾性率",
    "bulk_modulus": "体積弾性率",
    "poisson_ratio": "ポアソン比",
    "thermal_expansion": "線膨張係数",
    "thermal_conductivity": "熱伝導率",
    "specific_heat": "比熱",
    "yield_strength": "降伏応力",
    "proof_stress_0_2": "0.2% 耐力",
    "tensile_strength": "引張強度",
    "melting_point": "融点",
    "max_service_temperature": "最高使用温度",
}

VALUE_BASIS = [
    ("measured", "実測"),
    ("calculated", "計算"),
    ("estimated", "推定"),
    ("unknown", "不明"),
]

KIND_LABELS = [
    ("url", "URL"),
    ("html", "HTML"),
    ("api", "API"),
    ("pdf", "PDF"),
    ("excel", "Excel"),
    ("csv", "CSV"),
    ("file", "手元のファイル"),
    ("other", "その他"),
]

STATUS_LABELS = [("candidate", "候補"), ("deferred", "保留"), ("rejected", "不採用")]
KIND_TEXT = dict(KIND_LABELS)
STATUS_TEXT = dict(STATUS_LABELS)
SOURCE_STATUS_TEXT = {
    "adopted": "採用済み（実装あり）",
    "candidate": "採用候補",
    "deferred": "保留",
    "rejected": "不採用",
    "unassessed": "未評価",
}


def label_for(key: str | None, fallback: str | None = None) -> str:
    if not key:
        return fallback or "（未対応）"
    return PROPERTY_LABELS.get(key, key)


def pairs_text(value: Any) -> str:
    """dict を「key: value」の複数行にする（内部表現をそのまま見せない）。"""
    if not value:
        return ""
    if isinstance(value, dict):
        return "\n".join(f"{key}: {item}" for key, item in value.items())
    return str(value)


def quantity(record: dict[str, Any] | None) -> str:
    if not record:
        return "—"
    values = " – ".join(record.get("values") or []) or "—"
    unit = f" {record['unit']}" if record.get("unit") else ""
    qualifier = record.get("qualifier") or "exact"
    suffix = f" ({qualifier})" if qualifier != "exact" else ""
    return values + unit + suffix


def conditions(record: dict[str, Any]) -> str:
    items = record.get("conditions") or []
    if not items:
        return "—"
    return " / ".join(item.get("text") or quantity(item.get("quantity")) for item in items)


def muted(widget: QWidget) -> QWidget:
    """テーマ（ライト/ダーク）に追従する補助テキスト色にする。"""
    widget.setForegroundRole(QPalette.ColorRole.PlaceholderText)
    return widget


def breakable(text: str, width: int = 44) -> str:
    """URL やハッシュのような長い語を折り返せるよう、ゼロ幅スペースを挿入する。"""
    out = []
    for token in str(text).split(" "):
        if len(token) > width:
            token = "\u200b".join(
                token[index : index + width] for index in range(0, len(token), width)
            )
        out.append(token)
    return " ".join(out)


def _set_widths(table: QTableWidget, widths: list[int | None]) -> None:
    header = table.horizontalHeader()
    for column, width in enumerate(widths):
        if width is None:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        else:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            table.setColumnWidth(column, width)


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.setWordWrap(True)
    table.horizontalHeader().setStretchLastSection(False)
    return table


def _fill(
    table: QTableWidget, rows: list[list[str]], *, mono_columns: tuple[int, ...] = ()
) -> None:
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for row_index, values in enumerate(rows):
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if column in mono_columns:
                font = QFont("monospace")
                font.setStyleHint(QFont.StyleHint.TypeWriter)
                item.setFont(font)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, row_index)
            table.setItem(row_index, column, item)
    table.resizeRowsToContents()


class KeyValuePanel(QWidget):
    """右側の詳細（出典・抽出箇所・検査結果）。"""

    def __init__(self) -> None:
        super().__init__()
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.clear("物性を選ぶと、出典と抽出箇所を表示する。")

    def clear(self, message: str) -> None:
        self._reset_layout()
        label = QLabel(message)
        label.setWordWrap(True)
        muted(label)
        self._layout.addWidget(label)
        self._layout.addStretch(1)

    def _reset_layout(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            layout = item.layout()
            if layout is not None:
                while layout.count():
                    sub = layout.takeAt(0)
                    child = sub.widget()
                    if child is not None:
                        child.setParent(None)
                        child.deleteLater()

    def _add_pair(self, name: str, value: Any) -> None:
        label = QLabel(name)
        label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        field = QLabel(breakable(value))
        field.setWordWrap(True)
        field.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self._layout.addWidget(label)
        self._layout.addWidget(field)

    def show_property(
        self,
        record: dict[str, Any],
        raws: dict[str, Any],
    ) -> None:
        self._reset_layout()
        title = QLabel(record.get("name_raw") or "—")
        title.setWordWrap(True)
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        title.setFont(font)
        self._layout.addWidget(title)

        tag = "導出値" if record.get("derivation") else "抽出値"
        self._layout.addWidget(QLabel(f"{tag} / status: {record.get('status')}"))

        provenance = record.get("provenance") or {}
        locator = provenance.get("locator") or {}
        license_info = provenance.get("license") or {}
        raw_info = (raws or {}).get(provenance.get("raw_id"), {})
        normalized = record.get("normalized")
        error = record.get("normalization_error")

        pairs = [
            ("物性キー", record.get("property") or "未対応（unit の物性表に無い）"),
            ("原値", record.get("raw_text")),
            ("正規化", quantity(normalized) if normalized else "—"),
            ("正規化の要求", pairs_text(normalized.get("request")) if normalized else None),
            ("正規化エラー", f"{error.get('code')}: {error.get('message')}" if error else None),
            ("条件", conditions(record)),
            ("適用範囲", pairs_text(record.get("applicability"))),
            ("収集元", provenance.get("source_id")),
            ("出典 URL", provenance.get("url")),
            ("取得日時", provenance.get("retrieved_at")),
            ("原本", provenance.get("raw_id")),
            ("原本 SHA-256", provenance.get("raw_sha256")),
            (
                "原本の保存",
                None
                if not raw_info
                else ("ストアにある" if raw_info.get("present") else "ストアに無い（未照合）"),
            ),
            (
                "ライセンス",
                f"{license_info.get('id')}"
                + (
                    f" / {license_info.get('attribution')}"
                    if license_info.get("attribution")
                    else ""
                )
                if license_info
                else None,
            ),
            ("抽出器", provenance.get("extractor")),
            (
                "抽出箇所",
                (
                    f"{locator.get('kind') or '—'}"
                    + (f" — {pairs_text(locator.get('detail'))}" if locator.get("detail") else "")
                ),
            ),
            ("引用", provenance.get("citation")),
        ]
        for name, value in pairs:
            if value in (None, ""):
                continue
            self._add_pair(name, value)

        if record.get("derivation"):
            derivation = record["derivation"]
            self._layout.addWidget(QLabel("<b>導出の記録</b>"))
            for name, key in (
                ("種別", "kind"),
                ("相関式", "correlation_id"),
                ("温度 (K)", "temperature_k"),
                ("適合誤差", "curve_fit_error"),
                ("丸め", "rounding"),
            ):
                if derivation.get(key):
                    self._add_pair(name, derivation[key])
            note = QLabel("測定値ではない。適合誤差と温度を添えて報告する。")
            note.setForegroundRole(QPalette.ColorRole.Link)
            note.setWordWrap(True)
            self._layout.addWidget(note)

        if locator.get("excerpt"):
            self._layout.addWidget(QLabel("<b>原本の抜粋</b>"))
            excerpt = QPlainTextEdit(locator["excerpt"])
            excerpt.setReadOnly(True)
            excerpt.setMaximumHeight(120)
            self._layout.addWidget(excerpt)

        validation = record.get("validation") or {}
        issues = validation.get("issues") or []
        self._layout.addWidget(QLabel("<b>検査結果</b>"))
        if not issues:
            if validation.get("checked_at"):
                line = QLabel(f"検査済み（この物性値に指摘は無い）: {validation['checked_at']}")
                line.setForegroundRole(QPalette.ColorRole.Link)
            else:
                line = QLabel("検査記録が無い（check を実行していない）。")
                muted(line)
            line.setWordWrap(True)
            self._layout.addWidget(line)
        else:
            for issue in issues:
                line = QLabel(
                    f"[{issue.get('severity')}] {issue.get('code')}: {issue.get('message')}"
                )
                line.setWordWrap(True)
                severity = issue.get("severity")
                if severity == "error":
                    line.setForegroundRole(QPalette.ColorRole.BrightText)
                elif severity == "warning":
                    line.setForegroundRole(QPalette.ColorRole.Link)
                else:
                    muted(line)
                self._layout.addWidget(line)

        if record.get("notes"):
            self._layout.addWidget(QLabel("<b>メモ</b>"))
            for note in record["notes"]:
                item = QLabel(f"・{note}")
                item.setWordWrap(True)
                self._layout.addWidget(item)

        self._layout.addStretch(1)


class StudyTab(QWidget):
    """調査: 文書選択・物性表・相関式・根拠パネル。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self.entries: list[DocumentEntry] = []
        self.current: dict[str, Any] | None = None
        self.material_filter: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        top = QHBoxLayout()
        top.addWidget(QLabel("材料文書"))
        self.document_combo = QComboBox()
        self.document_combo.setMinimumWidth(420)
        self.document_combo.currentIndexChanged.connect(self._document_changed)
        top.addWidget(self.document_combo, 1)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("物性の絞り込み（キー・見出し・単位）")
        self.filter_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter_edit, 1)
        clear_filter = QPushButton("材料フィルタを解除")
        clear_filter.clicked.connect(self._clear_material_filter)
        top.addWidget(clear_filter)
        layout.addLayout(top)

        self.notice = QLabel("")
        self.notice.setWordWrap(True)
        muted(self.notice)
        layout.addWidget(self.notice)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        left_layout.addWidget(self.summary)
        left_layout.addWidget(QLabel("<b>物性値</b>"))
        self.property_table = _table(["物性", "原値", "正規化", "条件", "種別"])
        _set_widths(self.property_table, [250, 170, 170, None, 80])
        self.property_table.itemSelectionChanged.connect(self._property_selected)
        left_layout.addWidget(self.property_table, 3)
        left_layout.addWidget(QLabel("<b>相関式（曲線フィット。物性値ではない）</b>"))
        self.correlation_table = _table(["物性", "単位", "範囲", "適合誤差", "評価"])
        _set_widths(self.correlation_table, [250, 110, 120, 90, None])
        left_layout.addWidget(self.correlation_table, 2)
        splitter.addWidget(left)

        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail = KeyValuePanel()
        self.detail_scroll.setWidget(self.detail)
        splitter.addWidget(self.detail_scroll)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([820, 460])
        layout.addWidget(splitter, 1)

    # --- 文書 ---
    def reload(self) -> None:
        data = self.window.workspace.documents()
        allowed = None
        if self.material_filter:
            materials = self.window.workspace.materials()["materials"]
            material = next(
                (item for item in materials if item["key"] == self.material_filter), None
            )
            allowed = {doc["id"] for doc in (material or {}).get("documents", [])}
        self.entries = [entry for entry in data if allowed is None or entry.id in allowed]

        self.document_combo.blockSignals(True)
        self.document_combo.clear()
        if not self.entries:
            text = (
                "この材料の材料文書はまだ無い（収集元のリンクと調査設定だけがある）"
                if self.material_filter
                else "材料文書がありません（matkit extract --out か python -m matkit.demo で作成）"
            )
            self.document_combo.addItem(text, None)
            self.document_combo.blockSignals(False)
            self._show_empty(text)
            return
        for entry in self.entries:
            suffix = "" if entry.error is None else "  [読めない]"
            self.document_combo.addItem(f"{entry.material_label} — {entry.path}{suffix}", entry.id)
        self.document_combo.blockSignals(False)
        self.document_combo.setCurrentIndex(0)
        self._open(self.entries[0].id)

    def set_material_filter(self, key: str | None) -> None:
        self.material_filter = key
        self.reload()

    def _clear_material_filter(self) -> None:
        self.set_material_filter(None)

    def _show_empty(self, message: str) -> None:
        self.current = None
        self.summary.setText("")
        _fill(self.property_table, [])
        _fill(self.correlation_table, [])
        self.notice.setText(message)
        self.detail.clear("文書がないため表示できる内容がない。")

    def _document_changed(self, index: int) -> None:
        entry_id = self.document_combo.itemData(index)
        if entry_id:
            self._open(entry_id)

    def _open(self, entry_id: str) -> None:
        try:
            payload = self.window.workspace.document_payload(entry_id)
        except WorkspaceError as exc:
            self._show_empty(f"この文書を開けない: {exc.message}")
            return
        self.current = payload
        document = payload["document"]
        report = document.get("report")
        material = document["material"]
        parts = [
            f"<b>{material.get('name')}</b>",
            f"キー: {material.get('key') or '—'}",
            (
                f"規格・グレード: {material.get('standard') or '—'} {material.get('grade') or ''}"
            ).strip(),
            f"スキーマ: {document.get('schema_version')}",
            f"更新: {document.get('updated_at')}",
            f"ファイル: {payload['path']}",
            f"SHA-256: {payload['sha256']}",
            (
                f"検査: {report['errors']} error / {report['warnings']} warning / "
                f"{report['infos']} info"
                if report
                else "検査: 未実行"
            ),
            "Coverage: 未実装（状態の判定は行わない）",
            f"材料フィルタ: {self.material_filter or 'なし（全材料）'}",
        ]
        self.summary.setText("<br/>".join(parts))
        self.notice.setText(
            "原値・正規化値・条件・出典をそのまま表示する。値の適合判定（Coverage）と比較は未実装。"
        )

        rows = []
        for record in document.get("properties", []):
            normalized = record.get("normalized")
            error = record.get("normalization_error")
            rows.append(
                [
                    f"{label_for(record.get('property'), record.get('name_raw'))}\n"
                    f"{record.get('name_raw')}",
                    quantity(record.get("value")),
                    quantity(normalized)
                    if normalized
                    else (f"エラー: {error['code']}" if error else "—"),
                    conditions(record),
                    "導出値" if record.get("derivation") else "抽出値",
                ]
            )
        _fill(self.property_table, rows)
        if not rows:
            _fill(self.property_table, [["物性値はまだ無い（相関式のみの文書）", "", "", "", ""]])

        correlations = []
        for correlation in document.get("correlations", []):
            band = correlation.get("equation_range") or {}
            correlations.append(
                [
                    f"{label_for(correlation.get('property'), correlation.get('name_raw'))}\n"
                    f"{correlation.get('name_raw')}",
                    correlation.get("unit") or correlation.get("unit_raw") or "—",
                    f"{band.get('low') or '?'}–{band.get('high') or '?'} K",
                    correlation.get("curve_fit_error") or "—",
                    correlation.get("form")
                    or f"評価しない（{correlation.get('form_reason') or '理由不明'}）",
                ]
            )
        _fill(self.correlation_table, correlations or [["相関式は無い", "", "", "", ""]])
        self.detail.clear("物性を選ぶと、出典と抽出箇所を表示する。")

    # --- 表示 ---
    def _property_selected(self) -> None:
        if not self.current:
            return
        rows = self.property_table.selectionModel().selectedRows()
        if not rows:
            return
        index = rows[0].row()
        properties = self.current["document"].get("properties", [])
        if index >= len(properties):
            return
        self.detail.show_property(properties[index], self.current.get("raws") or {})

    def _apply_filter(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        for row in range(self.property_table.rowCount()):
            text = " ".join(
                self.property_table.item(row, column).text()
                for column in range(self.property_table.columnCount())
                if self.property_table.item(row, column)
            ).lower()
            self.property_table.setRowHidden(row, bool(needle) and needle not in text)


class MaterialsTab(QWidget):
    """材料: カタログ・文書・調査設定に出てくる全材料。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        note = QLabel(
            "カタログ・材料文書・調査設定に出てくる材料をまとめる。"
            "数は抽出・評価の件数で、要求への適合判定（Coverage）ではない。"
        )
        note.setWordWrap(True)
        muted(note)
        layout.addWidget(note)

        top = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("材料名・キー・規格・グレードで絞り込む")
        self.filter_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter_edit, 1)
        self.study_button = QPushButton("選択した材料で調査")
        self.study_button.clicked.connect(self._open_study)
        top.addWidget(self.study_button)
        layout.addLayout(top)

        self.table = _table(
            [
                "材料",
                "規格・グレード",
                "文書",
                "必要 8 項目（件数・導出）",
                "相関式",
                "収集元・リンク",
            ]
        )
        _set_widths(self.table, [210, 140, 230, 330, 70, None])
        layout.addWidget(self.table, 1)
        self.note = QLabel("")
        muted(self.note)
        layout.addWidget(self.note)
        self.materials: list[dict[str, Any]] = []

    def reload(self) -> None:
        data = self.window.workspace.materials()
        self.materials = data["materials"]
        rows = []
        for material in self.materials:
            required = material["required_properties"]
            entries = []
            for key, bucket in required.items():
                if not bucket["total"]:
                    entries.append(f"{label_for(key)} —")
                    continue
                suffix = f"（導出 {bucket['derived']}）" if bucket["derived"] else ""
                entries.append(f"{label_for(key)} {bucket['total']}{suffix}")
            counts = "\n".join(
                "、".join(entries[index : index + 2]) for index in range(0, len(entries), 2)
            )
            others = [
                key for key in material["properties"] if key not in required and key != "unmapped"
            ]
            if others:
                counts += "\nその他: " + ", ".join(label_for(key) for key in others)
            documents = (
                f"{len(material['documents'])} 文書\n"
                + "\n".join(
                    f"{Path(doc['path']).name}: "
                    f"{doc['properties']} 値 / {doc['correlations']} 相関式"
                    + ("  [エラー]" if doc.get("errors") else "")
                    for doc in material["documents"]
                )
                if material["documents"]
                else "文書なし"
            )
            links = []
            if material["sources"]:
                links.append("文書の収集元: " + ", ".join(material["sources"]))
            for link in material["links"]:
                mark = "（取得確認済み）" if link.get("verified") else ""
                links.append(f"{link.get('source')}: {link.get('url')}{mark}")
            if material["profiles"]:
                links.append("調査設定: " + ", ".join(material["profiles"]))
            rows.append(
                [
                    f"{material['name']}\n{material['key']}"
                    + ("\nカタログ" if material["catalogued"] else ""),
                    (material.get("uns") or " / ".join(material.get("grades") or []) or "—"),
                    documents,
                    counts,
                    str(material["correlations"]),
                    "\n".join(links) or "リンクなし",
                ]
            )
        _fill(self.table, rows)
        self.note.setText(data.get("note", ""))
        self.table.resizeRowsToContents()
        self._apply_filter()

    def _apply_filter(self) -> None:
        needle = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            text = " ".join(
                self.table.item(row, column).text()
                for column in range(self.table.columnCount())
                if self.table.item(row, column)
            ).lower()
            self.table.setRowHidden(row, bool(needle) and needle not in text)

    def _open_study(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, "材料", "先に材料を選ぶ")
            return
        index = rows[0].row()
        if index >= len(self.materials):
            return
        self.window.study_tab.set_material_filter(self.materials[index]["key"])
        self.window.tabs.setCurrentWidget(self.window.study_tab)


class SourcesTab(QWidget):
    """収集元: 同梱宣言の内訳とローカル記録。記録は取得を有効化しない。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        notice = QLabel(
            "到達性・取得方法・利用条件・収録範囲・実装状況は別々の情報。"
            "一覧の表示は取得や利用の許可ではない。"
        )
        notice.setWordWrap(True)
        muted(notice)
        layout.addWidget(notice)

        layout.addWidget(QLabel("<b>同梱の宣言（取得は CLI の宣言とアダプターで決まる）</b>"))
        declared_split = QSplitter(Qt.Orientation.Horizontal)
        self.declared_table = _table(["収集元", "経路", "取得", "判定", "対象範囲"])
        _set_widths(self.declared_table, [240, 70, 140, 100, None])
        self.declared_table.itemSelectionChanged.connect(self._declared_selected)
        declared_split.addWidget(self.declared_table)

        self.declared_detail_scroll = QScrollArea()
        self.declared_detail_scroll.setWidgetResizable(True)
        self.declared_detail_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.declared_detail = QWidget()
        self.declared_detail_layout = QVBoxLayout(self.declared_detail)
        self.declared_detail_layout.setContentsMargins(8, 8, 8, 8)
        self.declared_detail_scroll.setWidget(self.declared_detail)
        declared_split.addWidget(self.declared_detail_scroll)
        declared_split.setSizes([760, 520])
        layout.addWidget(declared_split, 3)
        self.declared_sources: list[dict[str, Any]] = []

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("<b>ローカル記録（候補メモ。取得は有効化されない）</b>"))
        self.local_note = QLabel("")
        self.local_note.setWordWrap(True)
        muted(self.local_note)
        left_layout.addWidget(self.local_note)
        self.local_table = _table(["ID", "名称", "経路", "状態", "URL・メモ"])
        _set_widths(self.local_table, [130, 150, 70, 80, None])
        self.local_table.itemSelectionChanged.connect(self._local_selected)
        left_layout.addWidget(self.local_table, 1)
        buttons = QHBoxLayout()
        self.delete_button = QPushButton("選択した記録を削除")
        self.delete_button.clicked.connect(self._delete_local)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        left_layout.addLayout(buttons)
        splitter.addWidget(left)

        form_box = QGroupBox("記録を追加・更新")
        form = QGridLayout(form_box)
        self.local_id = QLineEdit()
        self.local_id.setPlaceholderText("英小文字・数字・-_. （例: jx-nmm-pdf）")
        self.local_name = QLineEdit()
        self.local_kind = QComboBox()
        for value, text in KIND_LABELS:
            self.local_kind.addItem(text, value)
        self.local_status = QComboBox()
        for value, text in STATUS_LABELS:
            self.local_status.addItem(text, value)
        self.local_url = QLineEdit()
        self.local_url.setPlaceholderText("https://…（任意）")
        self.local_license = QLineEdit()
        self.local_license.setPlaceholderText("確認した内容を書く（任意）")
        self.local_notes = QPlainTextEdit()
        self.local_notes.setPlaceholderText("1 行 1 件（最大 20 件）")
        self.local_notes.setMaximumHeight(90)
        form.addWidget(QLabel("ID"), 0, 0)
        form.addWidget(self.local_id, 0, 1)
        form.addWidget(QLabel("名称"), 1, 0)
        form.addWidget(self.local_name, 1, 1)
        form.addWidget(QLabel("経路"), 2, 0)
        form.addWidget(self.local_kind, 2, 1)
        form.addWidget(QLabel("状態"), 3, 0)
        form.addWidget(self.local_status, 3, 1)
        form.addWidget(QLabel("URL"), 4, 0)
        form.addWidget(self.local_url, 4, 1)
        form.addWidget(QLabel("ライセンス"), 5, 0)
        form.addWidget(self.local_license, 5, 1)
        form.addWidget(QLabel("メモ"), 6, 0)
        form.addWidget(self.local_notes, 6, 1)
        self.save_button = QPushButton("保存")
        self.save_button.clicked.connect(self._save_local)
        self.reset_button = QPushButton("クリア")
        self.reset_button.clicked.connect(self._reset_form)
        button_row = QHBoxLayout()
        button_row.addWidget(self.save_button)
        button_row.addWidget(self.reset_button)
        button_row.addStretch(1)
        form.addLayout(button_row, 7, 0, 1, 2)
        splitter.addWidget(form_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 2)
        self.records: list[dict[str, Any]] = []

    def reload(self) -> None:
        data = self.window.workspace.sources()
        self.local_note.setText(data.get("local_note", ""))
        if data.get("local_unreadable"):
            self.local_note.setText(
                f"{data['local_note']} / 読み取り不可: {data['local_unreadable']}"
            )

        self.declared_sources = data["declared"]
        rows = [
            [
                f"{source.get('name')}\n{source.get('id')}",
                source.get("route") or "other",
                ("取得可（実装済み）" if source.get("fetch_enabled") else "取得不可（未実装）"),
                SOURCE_STATUS_TEXT.get(source.get("status") or "", source.get("status") or "—"),
                source.get("coverage") or "—",
            ]
            for source in self.declared_sources
        ]
        _fill(self.declared_table, rows)
        if self.declared_sources:
            self.declared_table.selectRow(0)
        else:
            self._show_declared(None)

        self.records = data.get("local") or []
        local_rows = [
            [
                record.get("id", ""),
                record.get("name", ""),
                KIND_TEXT.get(record.get("kind", ""), record.get("kind", "")),
                STATUS_TEXT.get(record.get("status", ""), record.get("status", "")),
                "\n".join(
                    filter(
                        None,
                        [
                            record.get("url"),
                            (f"ライセンス: {record['license']}" if record.get("license") else None),
                            *(record.get("notes") or []),
                        ],
                    )
                ),
            ]
            for record in self.records
        ]
        if local_rows:
            _fill(self.local_table, local_rows)
        else:
            _fill(
                self.local_table,
                [["まだ記録が無い（右のフォームから候補を追加できる）", "", "", "", ""]],
            )

    def _declared_selected(self) -> None:
        rows = self.declared_table.selectionModel().selectedRows()
        if not rows:
            return
        index = rows[0].row()
        if index >= len(self.declared_sources):
            return
        self._show_declared(self.declared_sources[index])

    def _show_declared(self, source: dict[str, Any] | None) -> None:
        while self.declared_detail_layout.count():
            item = self.declared_detail_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if source is None:
            message = QLabel("左の一覧から収集元を選ぶ")
            muted(message)
            self.declared_detail_layout.addWidget(message)
            self.declared_detail_layout.addStretch(1)
            return

        title = QLabel(source.get("name") or source.get("id") or "")
        font = title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        title.setFont(font)
        title.setWordWrap(True)
        self.declared_detail_layout.addWidget(title)

        license_info = source.get("license") or {}
        decision = source.get("decision") or {}
        requirements = (source.get("requirements") or {}).get("env") or []
        pairs = [
            ("ID", source.get("id")),
            ("経路", source.get("route")),
            ("取得", "可（実装済み）" if source.get("fetch_enabled") else "不可（未実装）"),
            ("判定", source.get("status")),
            ("対象範囲", source.get("coverage")),
            ("ライセンス", license_info.get("id")),
            ("帰属", license_info.get("attribution")),
            ("再配布", license_info.get("redistribution")),
            ("利用条件", source.get("terms_url")),
            ("必要", ", ".join(requirements) if requirements else None),
            ("判定日", decision.get("date")),
        ]
        for name, value in pairs:
            if value in (None, ""):
                continue
            label = QLabel(name)
            label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
            field = QLabel(breakable(value))
            field.setWordWrap(True)
            field.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
            self.declared_detail_layout.addWidget(label)
            self.declared_detail_layout.addWidget(field)

        if decision.get("verdict"):
            heading = QLabel("判定理由")
            heading.setForegroundRole(QPalette.ColorRole.PlaceholderText)
            self.declared_detail_layout.addWidget(heading)
            verdict = QLabel(decision["verdict"])
            verdict.setWordWrap(True)
            self.declared_detail_layout.addWidget(verdict)
            for reason in decision.get("reasons") or []:
                line = QLabel(f"・{reason}")
                line.setWordWrap(True)
                self.declared_detail_layout.addWidget(line)
        if decision.get("evidence"):
            heading = QLabel("根拠")
            heading.setForegroundRole(QPalette.ColorRole.PlaceholderText)
            self.declared_detail_layout.addWidget(heading)
            for evidence in decision["evidence"]:
                line = QLabel(breakable(evidence))
                line.setWordWrap(True)
                line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.declared_detail_layout.addWidget(line)
        note = QLabel("一覧の表示は取得や利用の許可ではない。")
        muted(note)
        note.setWordWrap(True)
        self.declared_detail_layout.addWidget(note)
        self.declared_detail_layout.addStretch(1)

    def _local_selected(self) -> None:
        rows = self.local_table.selectionModel().selectedRows()
        if not rows or not self.records:
            return
        index = rows[0].row()
        if index >= len(self.records):
            return
        record = self.records[index]
        self.local_id.setText(record.get("id", ""))
        self.local_name.setText(record.get("name", ""))
        self.local_kind.setCurrentIndex(max(0, self.local_kind.findData(record.get("kind", "url"))))
        self.local_status.setCurrentIndex(
            max(0, self.local_status.findData(record.get("status", "candidate")))
        )
        self.local_url.setText(record.get("url") or "")
        self.local_license.setText(record.get("license") or "")
        self.local_notes.setPlainText("\n".join(record.get("notes") or []))

    def _reset_form(self) -> None:
        for widget in (self.local_id, self.local_name, self.local_url, self.local_license):
            widget.clear()
        self.local_notes.clear()

    def _save_local(self) -> None:
        body = {
            "schema_version": "0.1.0-draft",
            "id": self.local_id.text().strip(),
            "name": self.local_name.text().strip(),
            "kind": self.local_kind.currentData(),
            "status": self.local_status.currentData(),
            "url": self.local_url.text().strip() or None,
            "license": self.local_license.text().strip() or None,
            "notes": [
                line.strip() for line in self.local_notes.toPlainText().splitlines() if line.strip()
            ],
        }
        try:
            result = self.window.workspace.save_local_source(body)
        except WorkspaceError as exc:
            QMessageBox.warning(
                self,
                "保存できなかった",
                f"{exc.message}" + (f"\n\n{exc.hint}" if exc.hint else ""),
            )
            return
        QMessageBox.information(self, "保存した", result["note"])
        self._reset_form()
        self.reload()

    def _delete_local(self) -> None:
        rows = self.local_table.selectionModel().selectedRows()
        if not rows or not self.records:
            QMessageBox.information(self, "削除", "先に記録を選ぶ")
            return
        index = rows[0].row()
        if index >= len(self.records):
            return
        record_id = self.records[index].get("id", "")
        answer = QMessageBox.question(
            self, "削除", f"ローカル記録 {record_id} を削除する？（原本や材料文書は消えない）"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.window.workspace.delete_local_source(record_id)
        except WorkspaceError as exc:
            QMessageBox.warning(self, "削除できなかった", exc.message)
            return
        self.reload()


class RequirementRow(QWidget):
    """必要物性 1 行分の入力。"""

    def __init__(self, requirement: dict[str, Any] | None = None) -> None:
        super().__init__()
        requirement = requirement or {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.property_combo = QComboBox()
        self.property_combo.setEditable(True)
        for key in PROPERTY_LABELS:
            self.property_combo.addItem(f"{label_for(key)} ({key})", key)
        if requirement.get("property"):
            index = self.property_combo.findData(requirement["property"])
            if index >= 0:
                self.property_combo.setCurrentIndex(index)
            else:
                self.property_combo.setEditText(requirement["property"])
        layout.addWidget(self.property_combo, 2)

        self.kind_combo = QComboBox()
        for value, text in (("none", "温度指定なし"), ("point", "点"), ("range", "範囲")):
            self.kind_combo.addItem(text, value)
        temperature = requirement.get("temperature") or {"kind": "none"}
        self.kind_combo.setCurrentIndex(
            max(0, self.kind_combo.findData(temperature.get("kind", "none")))
        )
        layout.addWidget(self.kind_combo)

        self.value_edit = QLineEdit(temperature.get("value") or "")
        self.value_edit.setPlaceholderText("例: 20")
        self.low_edit = QLineEdit(temperature.get("low") or "")
        self.low_edit.setPlaceholderText("下限")
        self.high_edit = QLineEdit(temperature.get("high") or "")
        self.high_edit.setPlaceholderText("上限")
        for widget in (self.value_edit, self.low_edit, self.high_edit):
            widget.setMaximumWidth(80)
            layout.addWidget(widget)
        self.unit_edit = QLineEdit(temperature.get("unit") or "")
        self.unit_edit.setPlaceholderText("°C / K")
        self.unit_edit.setMaximumWidth(70)
        layout.addWidget(self.unit_edit)

        self.basis_boxes: dict[str, QCheckBox] = {}
        allowed = requirement.get("allowed_value_basis") or ["measured"]
        basis_layout = QHBoxLayout()
        basis_layout.setSpacing(4)
        for value, text in VALUE_BASIS:
            box = QCheckBox(text)
            box.setChecked(value in allowed)
            self.basis_boxes[value] = box
            basis_layout.addWidget(box)
        layout.addLayout(basis_layout)

        self.remove_button = QPushButton("削除")
        self.remove_button.setMaximumWidth(60)
        layout.addWidget(self.remove_button)

        self.kind_combo.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        kind = self.kind_combo.currentData()
        self.value_edit.setVisible(kind == "point")
        self.low_edit.setVisible(kind == "range")
        self.high_edit.setVisible(kind == "range")
        self.unit_edit.setVisible(kind != "none")

    def payload(self) -> dict[str, Any]:
        kind = self.kind_combo.currentData()
        temperature: dict[str, Any] = {"kind": kind}
        if kind == "point":
            temperature["value"] = self.value_edit.text().strip()
            temperature["unit"] = self.unit_edit.text().strip()
        elif kind == "range":
            temperature["low"] = self.low_edit.text().strip()
            temperature["high"] = self.high_edit.text().strip()
            temperature["unit"] = self.unit_edit.text().strip()
        return {
            "property": self.property_combo.currentData()
            or self.property_combo.currentText().strip(),
            "temperature": temperature,
            "allowed_value_basis": [
                value for value, box in self.basis_boxes.items() if box.isChecked()
            ],
        }


class ProfileTab(QWidget):
    """調査設定: 要求プロファイルの保存（Coverage は未実装）。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        self.current: dict[str, Any] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        notice = QLabel(
            "要求条件（材料・温度・許容する値種別）を保存する。"
            "Coverage の算定と比較は未実装のため、保存しても適合判定は行われない。"
        )
        notice.setWordWrap(True)
        muted(notice)
        layout.addWidget(notice)

        top = QHBoxLayout()
        top.addWidget(QLabel("既存のプロファイル"))
        self.profile_combo = QComboBox()
        self.profile_combo.currentIndexChanged.connect(self._profile_changed)
        top.addWidget(self.profile_combo, 1)
        new_button = QPushButton("新規")
        new_button.clicked.connect(lambda: self.load_profile(None))
        top.addWidget(new_button)
        layout.addLayout(top)

        form = QFormLayout()
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("英小文字・数字・-")
        self.title_edit = QLineEdit()
        self.material_key = QLineEdit()
        self.material_key.setPlaceholderText("copper")
        self.standard_edit = QLineEdit()
        self.standard_edit.setPlaceholderText("UNS")
        self.grade_edit = QLineEdit()
        self.grade_edit.setPlaceholderText("C10100")
        form.addRow("プロファイル ID", self.id_edit)
        form.addRow("表示名", self.title_edit)
        material_row = QHBoxLayout()
        material_row.addWidget(self.material_key)
        material_row.addWidget(self.standard_edit)
        material_row.addWidget(self.grade_edit)
        form.addRow("材料キー / 規格 / グレード", material_row)
        layout.addLayout(form)

        layout.addWidget(QLabel("<b>必要物性</b>"))
        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.rows_container)
        layout.addWidget(scroll, 1)

        actions = QHBoxLayout()
        add_button = QPushButton("物性を追加")
        add_button.clicked.connect(lambda: self._add_row())
        self.save_button = QPushButton("保存")
        self.save_button.clicked.connect(self._save)
        self.revision_label = QLabel("新規（revision 1）")
        muted(self.revision_label)
        actions.addWidget(add_button)
        actions.addWidget(self.save_button)
        actions.addWidget(self.revision_label)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.rows: list[RequirementRow] = []

    def reload(self) -> None:
        descriptors = self.window.workspace.profiles()
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem("新規プロファイル", None)
        for descriptor in descriptors:
            if descriptor.get("invalid"):
                text = f"{descriptor.get('profile_id')}（読み込み不可）"
            else:
                text = (
                    f"{descriptor.get('title') or descriptor['profile_id']} "
                    f"(revision {descriptor['revision']})"
                )
            self.profile_combo.addItem(text, descriptor.get("profile_id"))
        self.profile_combo.blockSignals(False)
        self.load_profile(None)

    def _profile_changed(self, index: int) -> None:
        profile_id = self.profile_combo.itemData(index)
        self.load_profile(profile_id)

    def _add_row(self, requirement: dict[str, Any] | None = None) -> RequirementRow:
        row = RequirementRow(requirement)
        row.remove_button.clicked.connect(lambda: self._remove_row(row))
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
        self.rows.append(row)
        return row

    def _remove_row(self, row: RequirementRow) -> None:
        if row in self.rows:
            self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def load_profile(self, profile_id: str | None) -> None:
        try:
            profile = self.window.workspace.profile(profile_id) if profile_id else None
        except WorkspaceError as exc:
            QMessageBox.warning(self, "読み込めなかった", exc.message)
            return
        self.current = profile
        material = (profile or {}).get("material") or {}
        self.id_edit.setText(profile["profile_id"] if profile else "")
        self.id_edit.setReadOnly(bool(profile))
        self.title_edit.setText((profile or {}).get("title") or "")
        self.material_key.setText(material.get("key") or "")
        self.standard_edit.setText(material.get("standard") or "")
        self.grade_edit.setText(material.get("grade") or "")
        for row in list(self.rows):
            self._remove_row(row)
        for requirement in (profile or {}).get("requirements") or []:
            self._add_row(requirement)
        revision = (profile or {}).get("revision", 0)
        self.revision_label.setText(
            f"revision {revision}（保存すると {revision + 1}）" if profile else "新規（revision 1）"
        )

    def _save(self) -> None:
        revision = (self.current or {}).get("revision", 0) + 1
        body = {
            "schema_version": "0.1.0-draft",
            "profile_id": self.id_edit.text().strip(),
            "revision": revision,
            "title": self.title_edit.text().strip() or None,
            "material": {
                "key": self.material_key.text().strip() or None,
                "standard": self.standard_edit.text().strip() or None,
                "grade": self.grade_edit.text().strip() or None,
            },
            "requirements": [row.payload() for row in self.rows],
        }
        try:
            result = self.window.workspace.save_profile(body)
        except WorkspaceError as exc:
            QMessageBox.warning(
                self, "保存できなかった", f"{exc.message}" + (f"\n\n{exc.hint}" if exc.hint else "")
            )
            return
        QMessageBox.information(
            self,
            "保存した",
            f"revision {result['profile']['revision']}\n{result['path']}",
        )
        self.reload()
        index = self.profile_combo.findData(result["profile"]["profile_id"])
        if index >= 0:
            self.profile_combo.setCurrentIndex(index)


class AgentsTab(QWidget):
    """AI エージェント: 現状の棚卸し（読み取り専用）。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        notice = QLabel(
            "エージェント連携の現状を表示する。この画面から LLM を呼ばず、資料も送信しない。"
            "エージェントは採用や利用許諾を確定しない。"
        )
        notice.setWordWrap(True)
        muted(notice)
        layout.addWidget(notice)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("<b>操作手順（Agent Skill）</b>"))
        self.skill_table = _table(["名前", "説明", "パス"])
        _set_widths(self.skill_table, [190, None, 260])
        left_layout.addWidget(self.skill_table, 2)
        left_layout.addWidget(QLabel("<b>この画面の文書で使われた抽出器</b>"))
        self.extractor_table = _table(["抽出器 ID", "文書", "値・相関式"])
        _set_widths(self.extractor_table, [320, 70, 90])
        left_layout.addWidget(self.extractor_table, 2)
        left_layout.addWidget(QLabel("<b>CLI 契約</b>"))
        self.commands_label = QLabel("")
        self.commands_label.setWordWrap(True)
        left_layout.addWidget(self.commands_label)
        self.exit_table = _table(["終了コード", "意味"])
        _set_widths(self.exit_table, [100, None])
        left_layout.addWidget(self.exit_table, 2)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(QLabel("<b>実装状況</b>"))
        self.implemented_table = _table(["機能", "状態"])
        _set_widths(self.implemented_table, [120, None])
        right_layout.addWidget(self.implemented_table, 1)
        right_layout.addWidget(QLabel("<b>制約</b>"))
        self.limits_list = QListWidget()
        right_layout.addWidget(self.limits_list, 2)
        note = QLabel(
            "レビュー記録（人による原本照合と採用）は未実装。エージェントの提案は候補として扱う。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #5c6672;")
        right_layout.addWidget(note)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def reload(self) -> None:
        data = self.window.workspace.agents()
        _fill(
            self.skill_table,
            [
                [skill.get("name", ""), skill.get("description") or "—", skill.get("path", "")]
                for skill in data.get("skills", [])
            ]
            or [["同梱の手順書が見つからない", "", ""]],
        )
        self.skill_table.resizeRowsToContents()
        _fill(
            self.extractor_table,
            [
                [item["id"], str(item["documents"]), str(item["records"])]
                for item in data.get("extractors", [])
            ]
            or [["まだ抽出結果が無い", "", ""]],
        )
        cli = data.get("cli", {})
        self.commands_label.setText(
            " / ".join(f"matkit {command}" for command in cli.get("commands", []))
        )
        _fill(
            self.exit_table,
            [[str(item["code"]), item["meaning"]] for item in cli.get("exit_codes", [])],
        )
        _fill(
            self.implemented_table,
            [
                [key, "あり" if value else "未実装"]
                for key, value in (data.get("implemented") or {}).items()
            ],
        )
        self.limits_list.clear()
        for limit in data.get("limits", []):
            self.limits_list.addItem(limit)


class EnvTab(QWidget):
    """環境設定: 実効値と適用元の表示（変更は未実装）。"""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.window = window
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        notice = QLabel("現行の GUI は表示のみ。変更は CLI の環境変数と引数で行う。")
        notice.setWordWrap(True)
        muted(notice)
        layout.addWidget(notice)
        self.table = _table(["項目", "実効値", "適用元"])
        _set_widths(self.table, [120, 380, None])
        layout.addWidget(self.table, 2)

        actions = QHBoxLayout()
        self.unit_button = QPushButton("unit の接続確認")
        self.unit_button.clicked.connect(self._check_unit)
        actions.addWidget(self.unit_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.unit_output = QPlainTextEdit()
        self.unit_output.setReadOnly(True)
        self.unit_output.setMaximumHeight(220)
        layout.addWidget(self.unit_output, 1)

    def reload(self) -> None:
        data = self.window.workspace.settings_view()
        sources = data.get("sources") or {}
        rows = [
            ["ストア", data["store_root"], sources.get("store", "")],
            ["オフライン設定", "on" if data["offline"] else "off", sources.get("offline", "")],
            ["GUI の通信", "行わない（常時）", "実装"],
            ["unit", data.get("unit_binary") or "（PATH から自動）", sources.get("unit", "")],
            ["連絡先", data.get("contact") or "（未設定）", sources.get("contact", "")],
            ["タイムアウト", f"{data['timeout_s']}s", "既定値"],
            ["変更", "可" if data.get("editable") else "不可（表示のみ）", "—"],
            ["注記", data.get("note") or "", "—"],
        ]
        _fill(self.table, rows)
        self.unit_output.setPlainText("")

    def _check_unit(self) -> None:
        result = self.window.workspace.unit_check()
        if not result.get("ok"):
            error = result.get("error") or {}
            self.unit_output.setPlainText(
                f"未確認: {error.get('code')}: {error.get('message')}"
                + (f"\n{error.get('hint')}" if error.get("hint") else "")
            )
            self.window.update_status(unit_text="unit: 利用不可")
            return
        self.window.update_status(unit_text=f"unit: {len(result['properties'])} 物性")
        lines = [f"path: {result['path']}", f"catalog_sha256: {result['catalog_sha256']}", ""]
        lines.extend(f"{item.get('key')}: {item.get('unit')}" for item in result["properties"])
        self.unit_output.setPlainText("\n".join(lines))


class MainWindow(QMainWindow):
    """6 つの画面（調査 / 材料 / 収集元 / 調査設定 / AI エージェント / 環境設定）。"""

    def __init__(self, workspace: Workspace) -> None:
        super().__init__()
        self.workspace = workspace
        self.setWindowTitle("matkit — 材料物性値の調査（読み取り専用）")
        self.resize(1280, 860)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(8, 8, 8, 8)
        self.status_label = QLabel("")
        muted(self.status_label)
        layout.addWidget(self.status_label)

        self.tabs = QTabWidget()
        self.study_tab = StudyTab(self)
        self.materials_tab = MaterialsTab(self)
        self.sources_tab = SourcesTab(self)
        self.profile_tab = ProfileTab(self)
        self.agents_tab = AgentsTab(self)
        self.env_tab = EnvTab(self)
        self.tabs.addTab(self.study_tab, "調査")
        self.tabs.addTab(self.materials_tab, "材料")
        self.tabs.addTab(self.sources_tab, "収集元")
        self.tabs.addTab(self.profile_tab, "調査設定")
        self.tabs.addTab(self.agents_tab, "AI エージェント")
        self.tabs.addTab(self.env_tab, "環境設定")
        self.tabs.currentChanged.connect(self._tab_changed)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        meta = self.workspace.meta()
        self.update_status(
            store_text=f"store: {meta['store_root']}",
            offline_text="offline: 常時（通信しない）",
            unit_text="unit: 未確認",
        )
        document_menu = self.menuBar().addMenu("文書")
        open_action = document_menu.addAction("材料文書を追加で開く…")
        open_action.triggered.connect(self._open_documents)
        reload_action = document_menu.addAction("再読み込み")
        reload_action.triggered.connect(self.reload_all)

        self.study_tab.reload()

    # --- 状態表示 ---
    def update_status(
        self,
        *,
        store_text: str | None = None,
        offline_text: str | None = None,
        unit_text: str | None = None,
    ) -> None:
        parts = [
            getattr(self, "_store_text", ""),
            getattr(self, "_offline_text", ""),
            getattr(self, "_unit_text", ""),
        ]
        if store_text is not None:
            self._store_text = store_text
            parts[0] = store_text
        if offline_text is not None:
            self._offline_text = offline_text
            parts[1] = offline_text
        if unit_text is not None:
            self._unit_text = unit_text
            parts[2] = unit_text
        self.status_label.setText("   |   ".join(part for part in parts if part))

    def _tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        reload = getattr(widget, "reload", None)
        if callable(reload):
            reload()

    def reload_all(self) -> None:
        self._tab_changed(self.tabs.currentIndex())

    def _open_documents(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "材料文書を開く", "", "JSON (*.json)")
        if not paths:
            return
        self.workspace.documents_paths.extend(Path(path) for path in paths)
        self.study_tab.reload()
        self.materials_tab.reload()


def create_window(settings: Settings, documents: list[Path] | None = None) -> MainWindow:
    """テストと CLI の共通入口。QApplication は呼び出し側が用意する。"""
    workspace = Workspace(settings=settings, documents_paths=documents or [])
    return MainWindow(workspace)


def run(settings: Settings, documents: list[Path] | None = None) -> int:
    """アプリを起動する（CLI から呼ぶ）。"""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("matkit")
    window = create_window(settings, documents)
    window.show()
    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        geometry = window.frameGeometry()
        geometry.moveCenter(screen.availableGeometry().center())
        window.move(geometry.topLeft())
    return app.exec()
