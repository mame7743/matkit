"""Qt GUI のスモークテスト（offscreen。PySide6 が無ければ skip）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="PySide6 is an optional dependency (matkit[qt])")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from matkit.config import Settings  # noqa: E402
from matkit.demo import build  # noqa: E402
from matkit.qt.app import RequirementRow, create_window  # noqa: E402


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    application = QApplication.instance() or QApplication([])
    return application


@pytest.fixture(scope="module")
def demo_settings(tmp_path_factory) -> Settings:
    root = tmp_path_factory.mktemp("qt") / "store"
    build(root, verbose=False)
    return Settings(store_root=root, offline=True)


@pytest.fixture()
def window(qapp: QApplication, demo_settings: Settings):
    win = create_window(demo_settings)
    yield win
    win.close()
    win.deleteLater()
    qapp.processEvents()


def _row_texts(table, row: int) -> list[str]:
    return [
        table.item(row, column).text() if table.item(row, column) else ""
        for column in range(table.columnCount())
    ]


def test_tabs_and_status(window) -> None:
    labels = [window.tabs.tabText(index) for index in range(window.tabs.count())]
    assert labels == ["文書", "材料", "収集元", "調査設定", "AI エージェント", "環境設定"]
    assert "store:" in window.status_label.text()
    assert "通信しない" in window.status_label.text()


def test_study_tab_loads_documents_and_details(window) -> None:
    assert window.study_tab.document_combo.count() == 4
    assert window.study_tab.property_table.rowCount() > 0

    # 相関式（導出値）を持つ文書を開き、行選択で根拠パネルが埋まる
    index = next(
        i
        for i, entry in enumerate(window.study_tab.entries)
        if entry.document and entry.document.correlations
    )
    window.study_tab.document_combo.setCurrentIndex(index)
    assert window.study_tab.correlation_table.rowCount() == 7
    window.study_tab.property_table.selectRow(0)
    detail_texts = [
        child.text() for child in window.study_tab.detail.findChildren(QLabel) if child.text()
    ]
    joined = "\n".join(detail_texts)
    assert "原本 SHA-256" in joined or "抽出箇所" in joined
    assert "導出" in joined or "測定値ではない" in joined


def test_materials_tab_lists_all_materials_and_filters(window) -> None:
    window.tabs.setCurrentWidget(window.materials_tab)
    table = window.materials_tab.table
    assert table.rowCount() == 3
    joined = "\n".join(_row_texts(table, row)[0] for row in range(table.rowCount()))
    assert "copper" in joined and "stainless-304" in joined and "aluminum-6061-t6" in joined
    assert any("文書なし" in _row_texts(table, row)[2] for row in range(table.rowCount()))

    window.materials_tab.filter_edit.setText("aluminum")
    hidden = [table.isRowHidden(row) for row in range(table.rowCount())]
    assert hidden.count(True) == 2
    window.materials_tab.filter_edit.clear()


def test_material_filter_narrows_study_tab(window) -> None:
    window.study_tab.set_material_filter("aluminum-6061-t6")
    assert window.study_tab.document_combo.count() == 1
    assert "まだ無い" in window.study_tab.document_combo.itemText(0)
    window.study_tab.set_material_filter("copper")
    assert window.study_tab.document_combo.count() == 3
    window.study_tab.set_material_filter(None)
    assert window.study_tab.document_combo.count() == 4


def test_sources_tab_shows_declarations_and_local_records(window) -> None:
    window.tabs.setCurrentWidget(window.sources_tab)
    table = window.sources_tab.declared_table
    assert table.rowCount() == 12
    rows = [_row_texts(table, row) for row in range(table.rowCount())]
    matweb = next(row for row in rows if "matweb" in row[0])
    assert matweb[3] == "不採用"
    assert "取得不可" in matweb[2]
    wikipedia = next(row for row in rows if "wikipedia" in row[0])
    assert wikipedia[2].startswith("取得可")
    assert "同梱の宣言だけ" in window.sources_tab.local_note.text()


def test_profile_tab_loads_requirements_and_builds_payload(window) -> None:
    window.tabs.setCurrentWidget(window.profile_tab)
    window.profile_tab.load_profile("copper-study")
    assert window.profile_tab.id_edit.isReadOnly()
    assert len(window.profile_tab.rows) == 4
    assert "revision" in window.profile_tab.revision_label.text()

    row = RequirementRow(
        {
            "property": "thermal_conductivity",
            "temperature": {"kind": "range", "low": "77.35", "high": "300", "unit": "K"},
            "allowed_value_basis": ["measured", "calculated"],
        }
    )
    payload = row.payload()
    assert payload["property"] == "thermal_conductivity"
    assert payload["temperature"]["low"] == "77.35"
    assert payload["allowed_value_basis"] == ["measured", "calculated"]
    row.deleteLater()


def test_agents_and_env_tabs(window) -> None:
    window.tabs.setCurrentWidget(window.agents_tab)
    assert window.agents_tab.skill_table.rowCount() == 1
    assert window.agents_tab.limits_list.count() >= 4
    implemented = [
        _row_texts(window.agents_tab.implemented_table, row)[1]
        for row in range(window.agents_tab.implemented_table.rowCount())
    ]
    assert "未実装" in implemented

    window.tabs.setCurrentWidget(window.env_tab)
    assert window.env_tab.table.rowCount() >= 5
    assert window.env_tab.unit_output.isReadOnly()


def test_qt_command_guards_missing_documents(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from matkit.cli import app

    result = CliRunner().invoke(
        app,
        [
            "qt",
            "--document",
            str(tmp_path / "missing.json"),
            "--json",
            "--store",
            str(tmp_path / "store"),
        ],
    )
    assert result.exit_code == 3
    assert "document not found" in result.stdout


# --- A1: Run 画面 ---


def test_window_has_run_and_studio_modes(window) -> None:
    assert window.stack.count() == 2
    assert window.stack.currentIndex() == 0, "起動時は Run"
    labels = [window.tabs.tabText(index) for index in range(window.tabs.count())]
    assert labels[0] == "文書"
    assert "収集元" in labels

    window.show_mode(1)
    assert window.stack.currentIndex() == 1
    assert window.studio_mode_button.isChecked()
    window.show_mode(0)
    assert window.run_mode_button.isChecked()


def test_run_view_runs_a_profile_and_shows_artifacts(window) -> None:
    run_view = window.run_view
    assert run_view.profile_combo.count() >= 1
    index = run_view.profile_combo.findData("copper-study")
    assert index >= 0
    run_view.profile_combo.setCurrentIndex(index)
    run_view.approval_combo.setCurrentIndex(run_view.approval_combo.findData("auto"))
    assert "copper" in run_view.goal_summary.text()

    run_view.start_run_now()
    run = run_view.engine.run

    assert run.status == "succeeded"
    assert run_view.step_table.rowCount() == 6
    assert run_view.value_table.rowCount() > 0
    assert "要求物性ごとの件数" in run_view.report_view.toPlainText()
    assert run_view.log_view.toPlainText().strip()
    assert run_view.document_table.rowCount() >= 1
    assert run_view.inbox.isHidden()

    # 値の行を選ぶと根拠（原値・出典）が出る
    run_view.value_table.selectRow(0)
    texts = [label.text() for label in run_view.detail.findChildren(QLabel) if label.text()]
    assert any("原値" in text or "出典" in text or "抽出箇所" in text for text in texts)


def test_run_view_approval_inbox(window) -> None:
    run_view = window.run_view
    run_view.profile_combo.setCurrentIndex(run_view.profile_combo.findData("copper-study"))
    run_view.approval_combo.setCurrentIndex(run_view.approval_combo.findData("human"))
    run_view.start_run_now()

    assert run_view.engine.run.status == "awaiting_human"
    assert not run_view.inbox.isHidden()
    assert window.pending_label.text() == "承認待ち 1"

    # 理由なしでは記録できない
    from matkit.agent.run import RunError

    run_view.reason_edit.setText("")
    with pytest.raises(RunError):
        run_view.engine.resolve_approval(True, reason="")

    run_view.reason_edit.setText("内容を確認した")
    run_view._decide(True)
    assert run_view.engine.run.status == "succeeded"
    assert run_view.inbox.isHidden()
    assert window.pending_label.text() == ""
    assert run_view.engine.run.decisions[0].verdict == "approved"


def test_run_view_pause_and_abort(window) -> None:
    run_view = window.run_view
    run_view.profile_combo.setCurrentIndex(run_view.profile_combo.findData("copper-study"))
    run_view.approval_combo.setCurrentIndex(run_view.approval_combo.findData("auto"))

    # 一時停止 → 再開で最後まで進む
    assert run_view.prepare_run() is not None
    run_view.engine.request_pause()
    run_view.run_now()
    assert run_view.engine.run.status == "paused"
    run_view.engine.resume()
    run_view.run_now()
    assert run_view.engine.run.status == "succeeded"
    types = [event["type"] for event in run_view.engine.events()]
    assert "run.paused" in types and "run.resumed" in types

    # 中止は次のステップ境界で効く
    assert run_view.prepare_run() is not None
    run_view.engine.request_abort()
    run_view.run_now()
    assert run_view.engine.run.status == "aborted"
