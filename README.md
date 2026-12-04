# matkit

工学・CAE 用途の材料物性値を、**収集 → 抽出 → 正規化 → 検証 → 確認** の順に扱う
Python ツールキット。CLI ファーストで設計し、同じ機能を Python API からも使える。

- 単位換算・正規化は Go 製 [`unit`](https://github.com/mame7743/unit) に委譲する（再実装しない）
- 原本・出典・抽出箇所を保持し、ネットワーク無しで再処理できる
- 取得できない情報は**推測で補完しない**（`null` のまま保存し、検証が指摘する）
- 利用条件を確認できない収集元は**採用しない**（判定と根拠は `matkit sources` に出る）
- LLM を使わなくても全機能が動く。`--json` と終了コードで AI エージェントからも操作できる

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

## 何が作られるか

```
.matkit/
├── raw/raw-<sha256先頭16>.<ext>        原本（内容アドレス、無改変）
├── raw/raw-<sha256先頭16>.meta.json   出典・取得日時・robots 判定・ライセンス
├── extract/raw-<…>.json               抽出結果
├── materials/<材料>/material.json     材料文書
└── cache/robots/<host>.txt            robots.txt のキャッシュ
```

材料文書には物性値ごとに「原文の値」「`unit` が変換した値」「測定条件」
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
| [docs/07-plan.md](docs/07-plan.md) | 実装計画、既知の制限、未決定事項 |
| [schemas/](schemas/) | JSON Schema（材料文書・原本メタデータ） |
| [skills/matkit-material-research/](skills/matkit-material-research/SKILL.md) | AI エージェント向けの操作手順 |

## 現状と制限

MVP（銅の一連の処理）は動作する。PDF/Excel 抽出、全文検索、材料グレード、
LLM 抽出、比較・可視化は未実装。未実装の機能は CLI に置いていない。
詳細は [docs/07-plan.md](docs/07-plan.md)。

## テスト

```bash
uv run pytest                    # ネットワーク不要（保存済み原本を使用）
uv run ruff check src tests
```

## ライセンス

MIT（[LICENSE](LICENSE)）。取得した原本のライセンスは `RawRecord.license` に
記録され、matkit のライセンスとは独立している（例: Wikipedia は CC BY-SA 4.0）。
