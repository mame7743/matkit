"""Qt の共通部品（Run / Studio の両画面で使う）。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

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


def set_widths(table: QTableWidget, widths: list[int | None]) -> None:
    header = table.horizontalHeader()
    for column, width in enumerate(widths):
        if width is None:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        else:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            table.setColumnWidth(column, width)


def make_table(headers: list[str]) -> QTableWidget:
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


def fill_rows(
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
