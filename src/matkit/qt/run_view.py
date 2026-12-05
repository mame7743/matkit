"""Run 画面（Qt）: 目標 → 計画 → 実行ログ → 成果物・根拠 → 承認。

`docs/12` の A1。Run は `matkit.agent.RunEngine` をそのまま使い、UI は
「表示・入力・確認」だけを持つ。エージェントの主張ではなく、ツールの観測
（`events.jsonl` と成果物）を表示する。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from matkit.agent import RunEngine
from matkit.agent.scripted import run as run_scripted
from matkit.errors import MatkitError
from matkit.qt.widgets import (
    KeyValuePanel,
    breakable,
    make_table,
    muted,
    set_widths,
)
from matkit.workspace import Workspace

_table = make_table
_set_widths = set_widths

STATUS_TEXT = {
    "draft": "未実行",
    "running": "実行中",
    "awaiting_human": "承認待ち",
    "paused": "一時停止",
    "succeeded": "完了",
    "failed": "失敗",
    "aborted": "中止",
}

STEP_STATUS_TEXT = {
    "pending": "待機",
    "running": "実行中",
    "succeeded": "完了",
    "skipped": "省略",
    "failed": "失敗",
    "awaiting_human": "承認待ち",
}


class RunWorker(QThread):
    """エージェントを別スレッドで動かす（UI を止めない）。"""

    finished_run = Signal(str)

    def __init__(self, engine: RunEngine) -> None:
        super().__init__()
        self.engine = engine

    def run(self) -> None:  # noqa: D401 - QThread のエントリ
        try:
            run_scripted(self.engine)
        finally:
            self.finished_run.emit(self.engine.run.status)


class RunView(QWidget):
    """Run モードの画面。"""

    pending_changed = Signal(int)

    def __init__(self, workspace: Workspace) -> None:
        super().__init__()
        self.workspace = workspace
        self.engine: RunEngine | None = None
        self.worker: RunWorker | None = None
        self._seen_events = 0
        self._records: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._build_goal_bar(self))
        layout.addWidget(self._build_splitter(), 1)
        layout.addWidget(self._build_inbox())

        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._poll)
        self.refresh_profiles()

    # --- 構築 ---
    def _build_goal_bar(self, parent: QWidget) -> QWidget:
        box = QGroupBox("目標（要求プロファイル）")
        outer = QVBoxLayout(box)
        row = QHBoxLayout()
        row.addWidget(QLabel("プロファイル"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(260)
        self.profile_combo.currentIndexChanged.connect(self._profile_changed)
        row.addWidget(self.profile_combo, 2)
        row.addWidget(QLabel("ネットワーク"))
        self.network_combo = QComboBox()
        self.network_combo.addItem("使わない", "deny")
        self.network_combo.addItem("宣言済みのみ", "adopted_only")
        row.addWidget(self.network_combo)
        row.addWidget(QLabel("取得上限"))
        self.budget_spin = QSpinBox()
        self.budget_spin.setRange(0, 20)
        row.addWidget(self.budget_spin)
        row.addWidget(QLabel("結果案"))
        self.approval_combo = QComboBox()
        self.approval_combo.addItem("そのまま完了", "auto")
        self.approval_combo.addItem("人に確認", "human")
        self.approval_combo.setCurrentIndex(1)
        row.addWidget(self.approval_combo)
        outer.addLayout(row)

        self.goal_summary = QLabel("")
        self.goal_summary.setWordWrap(True)
        outer.addWidget(self.goal_summary)

        actions = QHBoxLayout()
        self.start_button = QPushButton("実行")
        self.start_button.clicked.connect(self.start_run)
        self.pause_button = QPushButton("一時停止")
        self.pause_button.clicked.connect(self.pause_run)
        self.resume_button = QPushButton("再開")
        self.resume_button.clicked.connect(self.resume_run)
        self.abort_button = QPushButton("中止")
        self.abort_button.clicked.connect(self.abort_run)
        for button in (self.start_button, self.pause_button, self.resume_button, self.abort_button):
            actions.addWidget(button)
        self.status_label = QLabel("未実行")
        self.status_label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        actions.addWidget(self.status_label)
        actions.addStretch(1)
        self.run_id_label = QLabel("")
        actions.addWidget(self.run_id_label)
        outer.addLayout(actions)
        self._update_buttons()
        return box

    def _build_splitter(self) -> QWidget:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        steps = QWidget()
        steps_layout = QVBoxLayout(steps)
        steps_layout.setContentsMargins(0, 0, 0, 0)
        steps_layout.addWidget(QLabel("<b>計画</b>"))
        self.step_table = _table(["#", "ステップ", "状態"])
        _set_widths(self.step_table, [30, None, 90])
        steps_layout.addWidget(self.step_table, 1)
        splitter.addWidget(steps)

        log = QWidget()
        log_layout = QVBoxLayout(log)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(QLabel("<b>実行ログ（人 / エージェント / ツール）</b>"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        log_layout.addWidget(self.log_view, 1)
        splitter.addWidget(log)

        self.artifacts = QTabWidget()
        self.value_table = _table(["物性", "値", "条件", "種別"])
        self.value_table.setWordWrap(False)
        _set_widths(self.value_table, [220, 190, None, 70])
        self.value_table.itemSelectionChanged.connect(self._value_selected)
        self.detail = KeyValuePanel()
        value_split = QSplitter(Qt.Orientation.Vertical)
        value_split.addWidget(self.value_table)
        detail_scroll = _scroll(self.detail)
        value_split.addWidget(detail_scroll)
        value_split.setSizes([260, 320])
        self.artifacts.addTab(value_split, "値と根拠")

        self.report_view = QPlainTextEdit()
        self.report_view.setReadOnly(True)
        self.artifacts.addTab(self.report_view, "結果案")

        self.document_table = _table(["資料", "値", "相関式", "検査"])
        _set_widths(self.document_table, [None, 60, 70, 110])
        self.artifacts.addTab(self.document_table, "資料")
        splitter.addWidget(self.artifacts)

        splitter.setSizes([300, 460, 480])
        return splitter

    def _build_inbox(self) -> QWidget:
        self.inbox = QGroupBox("承認インボックス（人の判断）")
        layout = QHBoxLayout(self.inbox)
        self.inbox_label = QLabel("")
        self.inbox_label.setWordWrap(True)
        layout.addWidget(self.inbox_label, 3)
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("理由（必須）")
        layout.addWidget(self.reason_edit, 2)
        self.approve_button = QPushButton("承認して完了")
        self.approve_button.clicked.connect(lambda: self._decide(True))
        self.reject_button = QPushButton("却下して中止")
        self.reject_button.clicked.connect(lambda: self._decide(False))
        layout.addWidget(self.approve_button)
        layout.addWidget(self.reject_button)
        self.inbox.setVisible(False)
        return self.inbox

    # --- プロファイル ---
    def refresh_profiles(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for descriptor in self.workspace.profiles():
            if descriptor.get("invalid"):
                continue
            title = descriptor.get("title") or descriptor["profile_id"]
            label = f"{title} (rev {descriptor['revision']})"
            self.profile_combo.addItem(label, descriptor["profile_id"])
        self.profile_combo.blockSignals(False)
        self._profile_changed()

    def _profile_changed(self) -> None:
        profile_id = self.profile_combo.currentData()
        if not profile_id:
            self.goal_summary.setText("調査設定でプロファイルを作る（Studio > 調査設定）")
            return
        try:
            profile = self.workspace.profile(profile_id)
        except MatkitError as exc:
            self.goal_summary.setText(exc.message)
            return
        material = (profile.get("material") or {}).get("key") or "—"
        requirements = [item.get("property") for item in profile.get("requirements", [])]
        basis: list[str] = []
        for item in profile.get("requirements", []):
            for value in item.get("allowed_value_basis") or []:
                if value not in basis:
                    basis.append(value)
        required = ", ".join(str(item) for item in requirements) or "—"
        self.goal_summary.setText(
            f"材料: {material} / 必要物性: {required} / 許容する値種別: {', '.join(basis) or '—'}"
        )

    # --- 実行 ---
    def start_run(self) -> None:
        """ボタンから: Run を作って別スレッドで実行する。"""
        if self.prepare_run() is None:
            return
        self._launch()

    def prepare_run(self) -> RunEngine | None:
        """Run を作るだけ（実行しない）。テストと一時停止の制御に使う。"""
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "実行", "実行中です（完了か中止を待つ）")
            return None
        profile_id = self.profile_combo.currentData()
        if not profile_id:
            QMessageBox.information(self, "実行", "先に調査設定でプロファイルを作る")
            return None
        try:
            engine = RunEngine.create(
                self.workspace.settings,
                profile_id=profile_id,
                network=str(self.network_combo.currentData()),
                budget_fetches=self.budget_spin.value(),
                report_approval=str(self.approval_combo.currentData()),
                run_id=self._new_run_id(profile_id),
            )
        except MatkitError as exc:
            QMessageBox.warning(self, "開始できなかった", exc.message)
            return None
        self.engine = engine
        self._seen_events = 0
        self.log_view.clear()
        self.run_id_label.setText(f"run: {engine.run.run_id}")
        self._refresh()
        return engine

    def start_run_now(self) -> None:
        """テスト・スクリプト用: スレッドを使わずに開始して最後まで進める。"""
        if self.prepare_run() is not None:
            self.run_now()

    def _new_run_id(self, profile_id: str) -> str:
        from datetime import datetime

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"{stamp}-{profile_id}"[:80]

    def _launch(self) -> None:
        if self.engine is None:
            return
        self.worker = RunWorker(self.engine)
        self.worker.finished_run.connect(self._worker_done)
        self.worker.start()
        self.timer.start()
        self._update_buttons()

    def _worker_done(self, _status: str) -> None:
        self.timer.stop()
        self._poll()
        self._refresh()
        self._update_buttons()

    def pause_run(self) -> None:
        if self.engine is not None:
            self.engine.request_pause()
            self.status_label.setText("一時停止を要求（次のステップ境界で止まる）")

    def resume_run(self) -> None:
        if self.engine is None:
            return
        self.engine.resume()
        self._refresh()
        if self.engine.run.status == "paused":
            return
        self._launch()

    def abort_run(self) -> None:
        if self.engine is not None:
            self.engine.request_abort()
            self.status_label.setText("中止を要求（次のステップ境界で止まる）")

    def _decide(self, approve: bool) -> None:
        if self.engine is None:
            return
        reason = self.reason_edit.text().strip()
        try:
            self.engine.resolve_approval(approve, reason=reason)
        except MatkitError as exc:
            QMessageBox.warning(self, "判断を記録できなかった", exc.message)
            return
        self.reason_edit.clear()
        self._poll()
        self._refresh()

    def run_now(self) -> None:
        """再開・承認解決のあと、スレッドを使わずに続きを進める（テスト用）。"""
        if self.engine is None:
            return
        run_scripted(self.engine)
        self._poll()
        self._refresh()
        self._update_buttons()

    # --- 反映 ---
    def _poll(self) -> None:
        if self.engine is None:
            return
        events = self.engine.events()
        for event in events[self._seen_events :]:
            self.log_view.appendPlainText(self._format_event(event))
        if len(events) > self._seen_events:
            bar = self.log_view.verticalScrollBar()
            bar.setValue(bar.maximum())
        self._seen_events = len(events)
        self._refresh(steps_only=True)

    def _format_event(self, event: dict[str, Any]) -> str:
        data = event.get("data") or {}
        kind = event.get("type")
        if kind == "action.requested":
            return f"tool    {data.get('tool')}({_compact(data.get('action'))}) を実行"
        if kind == "action.succeeded":
            keys = ", ".join(data.get("output_keys") or [])
            return f"        → ok ({data.get('duration_ms')}ms){'  ' + keys if keys else ''}"
        if kind == "action.denied":
            return f"        → 拒否: {data.get('code')}"
        if kind == "action.failed":
            return f"        → 失敗: {data.get('code')} {data.get('message')}"
        if kind == "step.started":
            return f"plan    {data.get('step')} を開始"
        if kind == "step.finished":
            detail = data.get("detail") or ""
            return f"        {data.get('status')}  {detail}"
        if kind == "run.created":
            return (
                "run     開始: "
                f"{data.get('goal', {}).get('profile_id')} / "
                f"{data.get('goal', {}).get('material_key') or '材料未指定'}"
            )
        if kind == "plan.proposed":
            return "agent   計画を立てました（固定手順・LLM なし）"
        if kind in {"run.paused", "run.resumed", "run.aborted"}:
            return f"run     {kind.split('.')[-1]}"
        if kind == "approval.requested":
            return f"confirm {data.get('summary')}"
        if kind == "decision.recorded":
            return f"human   {data.get('verdict')}: {data.get('reason')}"
        if kind == "run.finished":
            return f"run     {data.get('status')}"
        return f"{kind}"

    def _refresh(self, *, steps_only: bool = False) -> None:
        if self.engine is None:
            return
        run = self.engine.run
        self.status_label.setText(STATUS_TEXT.get(run.status, run.status))
        self.run_id_label.setText(f"run: {run.run_id}")
        self._fill_steps()
        self._update_buttons()
        self._refresh_inbox()
        if not steps_only:
            self._fill_artifacts()

    def _fill_steps(self) -> None:
        if self.engine is None:
            return
        rows = []
        for index, step in enumerate(self.engine.run.steps, start=1):
            rows.append(
                [
                    str(index),
                    f"{step.title}\n{step.detail}" if step.detail else step.title,
                    STEP_STATUS_TEXT.get(step.status, step.status),
                ]
            )
        _fill_rows(self.step_table, rows)

    def _fill_artifacts(self) -> None:
        if self.engine is None:
            return
        run = self.engine.run
        allowed = self._run_document_paths()
        self._records = []
        rows = []
        for entry in self.workspace.documents():
            if allowed and str(entry.path) not in allowed:
                continue
            document = entry.document
            if document is None:
                continue
            raws = self.workspace.raw_availability(document)
            for record in document.properties:
                self._records.append(
                    {
                        "record": record.model_dump(mode="json"),
                        "raws": raws,
                        "path": str(entry.path),
                    }
                )
                value = record.value
                rows.append(
                    [
                        record.name_raw,
                        " ".join(value.values) + (f" {value.unit}" if value.unit else ""),
                        " / ".join(item.text or "" for item in record.conditions) or "—",
                        "導出値" if record.derivation else "抽出値",
                    ]
                )
        _fill_rows(self.value_table, rows)
        if not rows:
            _fill_rows(self.value_table, [["（この Run の資料に値が無い）", "", "", ""]])

        report_path = run.artifacts.get("markdown")
        if report_path and Path(report_path).exists():
            self.report_view.setPlainText(Path(report_path).read_text(encoding="utf-8"))
        else:
            self.report_view.setPlainText("結果案はまだありません（ステップ 6 で作る）。")

        documents = []
        for entry in self.workspace.documents():
            if allowed and str(entry.path) not in allowed:
                continue
            document = entry.document
            if document is None:
                documents.append([str(entry.path), "—", "—", entry.error or "読めない"])
                continue
            report = document.report
            documents.append(
                [
                    str(entry.path),
                    str(len(document.properties)),
                    str(len(document.correlations)),
                    (f"{report.errors} error / {report.warnings} warning" if report else "未検査"),
                ]
            )
        _fill_rows(self.document_table, documents or [["（資料なし）", "", "", ""]])

    def _run_document_paths(self) -> set[str]:
        """Run の結果案に載っている資料のパス（無ければ空 = 絞らない）。"""
        if self.engine is None:
            return set()
        path = self.engine.run.artifacts.get("json")
        if not path or not Path(path).exists():
            return set()
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
        return {
            str(document.get("path"))
            for document in payload.get("documents", [])
            if document.get("path")
        }

    def _refresh_inbox(self) -> None:
        if self.engine is None:
            return
        pending = self.engine.run.pending
        self.inbox.setVisible(pending is not None)
        if pending is not None:
            self.inbox_label.setText(f"{pending.summary}\n対象: {pending.kind} / {pending.id}")
        self.pending_changed.emit(1 if pending else 0)

    def _update_buttons(self) -> None:
        status = self.engine.run.status if self.engine else "draft"
        running = status == "running"
        self.start_button.setEnabled(not running and status != "awaiting_human")
        self.pause_button.setEnabled(running)
        self.resume_button.setEnabled(status in {"paused", "failed", "aborted"})
        self.abort_button.setEnabled(running or status in {"paused", "awaiting_human"})

    def _value_selected(self) -> None:
        rows = self.value_table.selectionModel().selectedRows()
        if not rows:
            return
        index = rows[0].row()
        if index >= len(self._records):
            return
        payload = self._records[index]
        self.detail.show_property(payload["record"], payload["raws"])


def _scroll(widget: QWidget) -> QWidget:
    from PySide6.QtWidgets import QScrollArea

    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def _fill_rows(table: QTableWidget, rows: list[list[str]]) -> None:
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for row_index, values in enumerate(rows):
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            table.setItem(row_index, column, item)
    table.resizeRowsToContents()


def _compact(value: Any) -> str:
    if value is None:
        return ""
    text = breakable(str(value))
    return text if len(text) <= 24 else text[:24] + "…"


__all__ = ["RunView", "RunWorker"]


def _unused() -> None:  # pragma: no cover
    _ = (json, QFormLayout, QHeaderView, QAbstractItemView, muted)
