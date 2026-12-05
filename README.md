# matkit

工学・CAE 向けの材料物性値を、**人と AI エージェントが同じ CLI で調査・収集・検証する**ための Python ツールキット。エージェントの調査実行を「Run」として記録・監督し、根拠を確認して採否を人が決める（[設計](docs/12-agent-first-design.md)）。特定のデータベースで網羅することより、どの資料・条件から得た値か、何がまだ足りないかを説明できることを重視する。主要処理は Python API からも使える。

許諾済みソースからの自動収集、手元の資料の持ち込み、AI による調査支援を同じ作業の入口とする。利用条件は取得・保存・共有・LLM への入力で別に確認する。単位の正規化・次元は Go 製 [`unit`](https://github.com/mame7743/unit) に委譲する。不明な条件や単位は推測せず、既存の処理は LLM なしで動作する。

## 現行 CLI の例

```
matkit sources
matkit search "Cu"
matkit fetch --source wikipedia --material Cu        # 常温の物性値（infobox）
matkit fetch --source nist_trc  --material Cu        # 低温物性の曲線フィット係数
matkit extract raw-<id> --out copper.json
matkit evaluate copper.json --temperature 300 --in-place   # 相関式がある場合だけ
matkit normalize copper.json --in-place
matkit check copper.json --in-place
matkit inspect copper.json --raw
matkit qt                              # Qt デスクトップの調査画面
matkit run start --profile copper-study # エージェント実行（Run。LLM 不要・既定はオフライン）
matkit batch plan                       # 要件とストアの差分を出し、必要な操作を決める
```

## 必要環境

- Python 3.11 以上、[uv](https://docs.astral.sh/uv/)
- `unit`（正規化に必須）: `go install github.com/mame7743/unit/cmd/unit@latest`
  古い `unit` は `matkit unit-properties` が終了コード 6 で知らせる

## セットアップ

```bash
uv sync
uv run matkit --version
uv run matkit sources          # 収集元とライセンス・利用条件
uv sync --extra qt             # Qt GUI（PySide6）
uv run matkit qt               # 調査 GUI（--document で開く文書を指定）
```

## GUI を試す（デモデータ）

保存済みの原本からデモ用ストアを作り、そのまま画面で確認できる（ネットワーク不要）。

```bash
uv run python -m matkit.demo --out .demo   # 4 文書・3 材料・調査プロファイル 2 件
uv run matkit qt --store .demo
```

デモの中身: Wikipedia の銅（21 行・warning 17 件）、NIST の曲線フィットを
300 K / 77.35 K で評価した導出値（14 件・error/warning 0）、304 鋼（評価できない式と
解釈できない単位を含む）、手元 CSV（6 行・warning 7 件）、要求プロファイル 2 件。
`unit` が無い環境では正規化と評価を飛ばし、抽出結果だけを保存する。

## 現行の保存形式

```
.matkit/
├── raw/raw-<sha256先頭16>.<ext>        原本（内容アドレス、無改変）
├── raw/raw-<sha256先頭16>.meta.json   出典・取得日時・robots 判定・ライセンス
├── extract/raw-<…>.json               抽出結果
└── cache/robots/<host>.txt            robots.txt のキャッシュ
```

CLI では `--out copper.json` 等で材料文書を保存する。材料文書には物性値ごとに「原文の値」「`unit` が変換した値」「測定条件」
「出典・原本ハッシュ・抽出箇所」「検証結果」が入る。曲線フィットは物性値ではなく
`correlations` として保存し、`matkit evaluate` で計算した値には `derivation`
（相関式 ID・温度・適合誤差）を付けて測定値と区別する。

## ドキュメント

| 文書 | 内容 |
| --- | --- |
| [docs/00-investigation.md](docs/00-investigation.md) | 既存リポジトリと `unit` の調査結果、収集元の確認結果 |
| [docs/01-requirements.md](docs/01-requirements.md) | ユースケース、機能要件、MVP 完成条件との対応 |
| [docs/02-architecture.md](docs/02-architecture.md) | 構成、拡張ポイント（LLM 抽出・MCP）、設計判断 |
| [docs/03-data-schema.md](docs/03-data-schema.md) | データモデル、ストア、検証コード一覧 |
| [docs/04-cli.md](docs/04-cli.md) | CLI 仕様、JSON エンベロープ、終了コード |
| [docs/05-sources.md](docs/05-sources.md) | 収集元の候補とライセンス・robots.txt の実測結果 |
| [docs/06-testing.md](docs/06-testing.md) | テスト戦略、フィクスチャの更新方法 |
| [docs/07-plan.md](docs/07-plan.md) | 現状との差分、改訂 P0–P2、未決定事項と技術リスク |
| [docs/08-source-registry.md](docs/08-source-registry.md) | 到達性・利用条件・収録・実装・採用を分離する Registry 設計と再評価 |
| [docs/09-coverage.md](docs/09-coverage.md) | 不足物性の管理、比較、人による確認と出典付き出力の設計 |
| [docs/10-gui-design.md](docs/10-gui-design.md) | 調査・設定 GUI（Qt）の画面、保存、実行、段階導入の設計と実装状況 |
| [docs/11-ui-refactor-plan.md](docs/11-ui-refactor-plan.md) | 現行 UI の画面分析とリファクタリング計画（U0–U5） |
| [docs/12-agent-first-design.md](docs/12-agent-first-design.md) | AI エージェント中心の設計（Run・ツール・承認ゲート・Run UI・段階計画 A0–A4） |
| [docs/13-ai-assets-design.md](docs/13-ai-assets-design.md) | AI 資産管理（データソースの実行ポリシー・プロンプト・スキル・出力）の設計（B0–B4。索引は持たず、RAG は範囲外） |
| [docs/14-batch-plan.md](docs/14-batch-plan.md) | 差分駆動バッチ（`matkit batch`）の設計。要件差分→必要操作の選択→Run×N→ダイジェスト |
| [schemas/](schemas/) | JSON Schema（材料文書・原本メタデータ） |
| [skills/matkit-material-research/](skills/matkit-material-research/SKILL.md) | AI エージェント向けの操作手順 |

## 現状と次の開発

- **実装済み**: 銅の Wikipedia／NIST 取得、ローカル HTML/CSV 抽出、NIST 相関式の評価、正規化・検査・出典表示。Agent Skill から操作できる。`check` は人による原本照合や採用を意味しない。
- **差分バッチ（B-0/B-1・実装済み）**: `matkit batch plan` が要件（プロファイル）とストアの
  差分を出し、`matkit batch run` がローカルで埋められる操作だけを実行する。夜間クロールや
  変更検知は持たない（物性値は時間で変わらないため）。
- **エージェント実行（A0/A1・実装済み）**: `matkit run start --profile <id>` が Run を作り、
  内蔵の決定論的エージェントで「確認→抽出→評価→正規化→検査→報告案」まで進める。行動と観測は
  `runs/<id>/events.jsonl` に追記され、`run status --json` が状態を再計算する。
  `matkit qt` は Run 画面（計画・ログ・根拠・承認、`Ctrl+2` で Studio）を中心に据える。
  Coverage と採用の判断は未実装。
- **GUI（実装済み）**: `matkit qt` のデスクトップ画面（PySide6・任意依存・オフライン）。物性値・条件・出典・抽出箇所の閲覧、**全材料の一覧**、**収集元の管理**（同梱宣言の内訳と、URL/API/PDF/Excel のローカル記録。記録は取得を有効化しない）、**AI エージェントの現状**（手順書・抽出器・CLI 契約・制約）、調査条件（要求プロファイル）の保存ができる。Coverage と比較は未実装。
- **改訂 MVP（計画）**: P0 は Source Registry、原本の利用条件と証拠、限定 PDF 抽出。P1 は不足の特定、収集元検索、出典比較、人による確認、AI の操作手順、出典付き JSON / Markdown 出力。すべての物性値を埋める必要はない。
- **後続**: Excel、追加 API、LLM による構造化抽出、グラフ数値化、可視化、モデル同定、MCP/RAG。未実装のコマンドは現在の CLI からは利用できない。

段階計画と完了基準は [docs/07-plan.md](docs/07-plan.md) と [docs/01-requirements.md](docs/01-requirements.md)。

## テスト

```bash
uv run pytest                    # ネットワーク不要（保存済み原本を使用）
uv run ruff check src tests
```

## ライセンス

MIT（[LICENSE](LICENSE)）。取得した原本のライセンスは `RawRecord.license` に
記録され、matkit のライセンスとは独立している（例: Wikipedia は CC BY-SA 4.0）。
