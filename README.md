# matkit

工学・CAE 向けの材料物性値を、**人と AI エージェントが同じ CLI で調査・収集・検証する**ための Python ツールキット。v2 では、要求条件に合う値を複数の経路から集め、根拠を追える物性 DB を構築する（[全体設計](docs/15-architecture-v2.md)）。エージェントの調査は「Run」として記録し、採否は人が判断する設計。主要処理は Python API からも使える。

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
matkit coverage --profile copper-study  # 要求に対して何が足りないか（読み取りのみ）
matkit acquisitions                     # 取得イベント（いつ・どこから得たか）
matkit db --property thermal_conductivity --temperature 300        # 温度を含む観測の検索
matkit export --profile copper-study --out report.md               # 出典・不足理由つき調査結果
matkit review verify <record-id> --actor "..." --outcome matches   # 原本照合の記録
matkit review decide <record-id> --profile copper-study --decision adopt \
    --purpose "CAE 熱伝導" --rights-basis "NIST public domain" --reason "..." --actor "..."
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
| [docs/15-architecture-v2.md](docs/15-architecture-v2.md) | **全体設計 v2**（要求駆動の収集・物性 DB、構成要素・ライブラリ・クラス図・リリース計画） |
| [docs/16-tui-design.md](docs/16-tui-design.md) | **TUI 設計案**（要求・収集・根拠レビュー・DB 検索。Qt は維持） |
| [schemas/](schemas/) | JSON Schema（材料文書・原本メタデータ） |
| [skills/matkit-material-research/](skills/matkit-material-research/SKILL.md) | AI エージェント向けの操作手順 |

## 現状と次の開発

- **実装済み**: 銅の Wikipedia／NIST 取得、ローカル HTML/CSV 抽出、NIST 相関式の評価、正規化・検査・出典表示。Agent Skill から操作できる。`check` は人による原本照合や採用を意味しない。
- **差分バッチ（B-0/B-1・実装済み）**: `matkit batch plan` が要件（プロファイル）とストアの
  差分を出し、`matkit batch run` は既定でネットワーク取得せず、保存済み資料から埋められる操作を実行する。定期クロールや変更監視は対象外。
- **Coverage（v1・実装済み）**: `matkit coverage` が要求プロファイル（材料・規格/グレード・温度・
  値種別・RRR などの条件）と保存済み文書を突き合わせ、物性ごとに `missing` / `candidate` /
  `acquired_unverified` と理由を返す。温度は K/°C/°F を厳密換算し、グレードや条件が不明な値を
  充足に数えない。`matkit review verify` で原本照合、`matkit review decide` で用途別採用を
  追記すると `verified` / `accepted` に進む。記録は内容指紋とプロファイル版に結び付き、
  値や要求が変われば失効する（追記のみ・元の文書は変更しない）。
- **観測 DB と出力（実装済み）**: `matkit db` が材料・規格/グレード・物性・温度・状態で観測を検索する
  （温度は厳密換算し、温度不明の値は除外）。`matkit export` が要求・Coverage・採用値・根拠・
  不足理由を JSON/Markdown で出し、再配布の権利を確認できない値は値を出さず参照だけを残す。
- **取得イベント（実装済み）**: 原本は内容アドレス（`raw_id`）で 1 つにまとまるため、取得の履歴は
  `acquisitions/<raw_id>.jsonl` に別に追記する（`matkit acquisitions`）。同じバイト列を別の日・
  別の URL から得ても、取得条件とライセンスは上書きしない。
- **エージェント実行（A0/A1・実装済み）**: `matkit run start --profile <id>` が Run を作り、
  内蔵の決定論的エージェントで「確認→抽出→評価→正規化→検査→報告案」まで進める。行動と観測は
  `runs/<id>/events.jsonl` に追記され、`run status --json` が状態を再計算する。
  `matkit qt` は Run 画面（計画・ログ・根拠・承認、`Ctrl+2` で Studio）を中心に据える。
  Coverage と採用の判断は未実装。
- **GUI（実装済み）**: `matkit qt` のデスクトップ画面（PySide6・任意依存・オフライン）。物性値・条件・出典・抽出箇所の閲覧、**全材料の一覧**、**収集元の管理**（同梱宣言の内訳と、URL/API/PDF/Excel のローカル記録。記録は取得を有効化しない）、**AI エージェントの現状**（手順書・抽出器・CLI 契約・制約）、調査条件（要求プロファイル）の保存ができる。Coverage と比較は未実装。
- **v2 計画**: 既存の Web／CSV 経路で「要求・不足判定 → 収集 → 根拠付き DB → 採用・検索」を通し、PDF の画像＋VLM 抽出を AI ハーネス経由で追加する。内製 `units` は適合検証と並行して進める。
- **後続**: 不足に応じた公式 API／Excel 等の経路、版付きデータセットの外部提供 API。外部 API の一体運用と TUI 移行は未決定。Qt は維持する。

v2 の段階計画と完了基準は [docs/15-architecture-v2.md](docs/15-architecture-v2.md#8-リリース計画と受け入れ条件)。

## テスト

```bash
uv run pytest                    # ネットワーク不要（保存済み原本を使用）
uv run ruff check src tests
```

## ライセンス

MIT（[LICENSE](LICENSE)）。取得した原本のライセンスは `RawRecord.license` に
記録され、matkit のライセンスとは独立している（例: Wikipedia は CC BY-SA 4.0）。
