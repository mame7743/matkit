# matkit

工学・CAE 向けの材料物性値を、**人と AI エージェントが同じ CLI で調査・収集・検証する**ための Python ツールキット。特定のデータベースで網羅することより、どの資料・条件から得た値か、何がまだ足りないかを説明できることを重視する。主要処理は Python API からも使える。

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
```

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
| [docs/10-gui-design.md](docs/10-gui-design.md) | ローカルの調査・設定 GUI の画面、保存、実行、段階導入の設計（未実装） |
| [schemas/](schemas/) | JSON Schema（材料文書・原本メタデータ） |
| [skills/matkit-material-research/](skills/matkit-material-research/SKILL.md) | AI エージェント向けの操作手順 |

## 現状と次の開発

- **実装済み**: 銅の Wikipedia／NIST 取得、ローカル HTML/CSV 抽出、NIST 相関式の評価、正規化・検査・出典表示。Agent Skill から操作できる。`check` は人による原本照合や採用を意味しない。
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
