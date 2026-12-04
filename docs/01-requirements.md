# 01 ユースケースと要件

## 1. ユースケース

### U1 技術者が銅の物性値を 1 コマンドで揃える

```bash
matkit search "Cu"
matkit fetch --source wikipedia --material Cu
matkit extract raw-b26395e10c545cf4 --out copper.json
matkit normalize copper.json --in-place
matkit check copper.json --in-place
matkit inspect copper.json --raw
```

得られるもの: 出典・取得日時・原本ハッシュ・抽出箇所付きの JSON。
`copper.json` は単位を SI に正規化済みで、`N-mm-t-s` 系が必要なら
`matkit normalize copper.json --to-unit N/mm^2` で作り直せる。

### U2 AI エージェントが調査を代行する

エージェントは `--json` と終了コードだけを見て次の操作を決める。人間向けの文章整形や
ログ解析は不要。手順と知識は `skills/matkit-material-research/SKILL.md` に書く。

### U3 保存済み原本から再処理する（ネットワーク無し）

`store/raw/<sha256>.html` が原本。抽出ロジックを直したら
`matkit extract raw-… --json` を再実行するだけで、同じ入力から同じ出力が得られる。
テストも同じ経路を使う。

### U4 データの妥当性を説明する

`matkit check` は「どの項目が、なぜ、error か warning か」をコード付きで返す。
`--strict` で CI に組み込める。

### U5 新しい収集元を足す

`matkit/sources/` に `Source` を実装し、`data/sources.json` に利用条件とライセンスを
宣言する。抽出は既存の HTML/CSV 抽出器を再利用できる。

## 2. 機能要件

| ID | 要件 | 実装 |
| --- | --- | --- |
| F1 | 材料名・規格・物性名から収集先を検索できる。検索プロバイダーは交換可能 | `matkit search`、`Source.search` |
| F2 | 公開 DB・メーカーサイト・外部 API・PDF・CSV/Excel から取得できる | アダプター方式。MVP は HTML/CSV。PDF・API は Phase 3 |
| F3 | 利用規約・ライセンス・robots.txt・アクセス頻度を考慮する | `sources.json` に宣言、robots.txt 判定と結果を `RawRecord.access` に保存、ホスト毎の間隔制御 |
| F4 | 材料名・規格・物性名・数値・単位・測定条件・適用範囲・出典を抽出する | `extract/`（infobox・HTML テーブル・CSV） |
| F5 | 定型データは通常のプログラムで抽出する | lxml + csv（LLM 不使用） |
| F6 | 非定型文書の抽出は LLM アダプターを後から追加できる | `Extractor` Protocol（[02](02-architecture.md)） |
| F7 | 取得できない情報を推測で補完しない | 単位・条件・物性キーが不明なら `null` のまま保存し、check が指摘する |
| F8 | `unit` で単位変換・正規化する。変換前後を両方保持 | `normalize/`、`PropertyRecord.value` と `.normalized` |
| F9 | スキーマ・必須項目・物理次元・数値・妥当性・出典・条件を検証する | `validate.py`（error / warning を区別） |
| F10 | 原本・出典・抽出結果・検証結果を確認できる | `matkit inspect`（`--raw`、`--list-store`） |
| F11 | CLI と Python API の両方から使える | CLI は薄い層。ロジックは `matkit.*` の関数 |
| F12 | LLM を使わなくても基本機能が動く | 依存に LLM SDK を入れない |
| F13 | 公開された曲線フィット（相関式）を係数として取得・保存できる | `Correlation`、`extract/nist.py` |
| F14 | 相関式から指定温度の値を計算し、測定値と区別できる | `matkit evaluate`、`PropertyRecord.derivation` |

## 3. 非機能要件

- **決定論**: 同じ原本 + 同じ `unit` から同じ出力。抽出順序・JSON キー順は固定。
  数値は十進文字列で持ち、float 経由の丸めをしない。
- **追跡可能性**: すべての物性値に出典 URL・取得日時・原本 sha256・抽出箇所・抽出器 ID。
- **再現性**: 原本は内容アドレス（sha256）で保存。raw_id は内容から決まる。
- **オフライン**: `MATKIT_OFFLINE=1` / `--offline` でネットワークを使わない。
  テストは保存済み原本のみで動く。
- **機械可読性**: 全コマンドが `--json` で `{schema_version, command, ok, data, warnings, errors}`。
  終了コードは[固定](04-cli.md)。
- **依存の小ささ**: typer / pydantic / httpx / lxml のみ。PDF・LLM は必要になってから。
- **外部ツール境界**: 単位換算は `unit` プロセスのみ。matkit 内に換算表を持たない。

## 4. MVP の完成条件との対応

| 完成条件 | 状態 | 根拠 |
| --- | --- | --- |
| 1. 許可された情報源から金属材料の物性値を取得 | 達成 | Wikipedia（CC BY-SA）から銅の 9 物性を取得 |
| 2. 原本と出典を保存 | 達成 | `store/raw/<sha256>.{html,csv}` + `.meta.json` |
| 3. 共通 JSON に抽出 | 達成 | `MaterialDocument`（`schemas/material.schema.json`） |
| 4. `unit` で正規化 | 達成 | `unit normalize --batch` 経由、変換前後を保持 |
| 5. 整合性を検証 | 達成 | `matkit check`、error/warning 分離、終了コード |
| 6. 人間と AI エージェントの両方が CLI を使える | 達成 | `--json`、終了コード、非対話、stdin、SKILL.md |
| 7. 保存済み原本でネットワーク無しに再処理・テスト | 達成 | `tests/fixtures/raw/`、`--offline` |

## 4.1 P2（収集元の拡張）で追加した要件

- 低温物性（4–300 K）を曲線フィット係数として取り込めること。
- 係数は**物性値ではない**ため、値として扱わないこと。値は `evaluate` で計算し、
  相関式 ID・温度・適合誤差・丸めを `derivation` に残すこと。
- 式が一意に決まらない・未対応の形のときは、係数だけ保存して**評価を拒否**すること。

## 5. スコープ外（MVP では実装しない）

`compare` `plot` `digit` `fit` `report` `export` `MCP` `matdb` `RAG`。
PDF 本文抽出、Excel 直接読み込み、LLM API 統合、暗号化ストア、
材料グレード体系の整備。

未実装の機能は CLI に「空のコマンド」として置かない（存在しない機能を装わない）。
