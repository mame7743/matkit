# 04 CLI 仕様

## 1. 共通仕様

- 非対話。標準入力・標準出力・標準エラーを使う。プロンプトを出さない。
- `--json` で機械可読出力。付けなければ人が読む形式。
- 文書を受け取るコマンドは `-` で標準入力から JSON を読む。
- `--store DIR` でストアを指定（既定 `.matkit`、環境変数 `MATKIT_STORE`）。
- 環境変数: `MATKIT_STORE` `MATKIT_OFFLINE` `MATKIT_CONTACT` `MATKIT_UNIT`。
- `--offline` / `MATKIT_OFFLINE=1` でネットワークを使わない。

### JSON エンベロープ

成功:

```json
{
  "schema_version": "0.1.0",
  "command": "fetch",
  "ok": true,
  "data": { "...": "コマンド固有" },
  "warnings": [{"code": "raw_reused", "message": "identical bytes were already stored"}],
  "errors": []
}
```

失敗（`ok: false`、`data: null`、`errors` に 1 件）:

```json
{"schema_version":"0.1.0","command":"extract","ok":false,"data":null,"warnings":[],
 "errors":[{"code":"invalid_data","message":"…","hint":"…"}]}
```

`command` `code` `severity` は機械可読な語彙。`message` は人向け。

### 終了コード（公開インターフェース、変更しない）

| code | 意味 |
| --- | --- |
| 0 | 成功 |
| 1 | `check` が error を検出（`--strict` では warning も） |
| 2 | 引数・サブコマンドの誤り |
| 3 | 入力データの誤り（ファイルが無い、JSON が壊れている、スキーマ違反） |
| 4 | 収集元・ネットワーク・アクセス方針の問題（robots.txt 拒否、オフライン、429） |
| 5 | 抽出の失敗（対応形式でない、1 件も抽出できなかった） |
| 6 | 外部ツール `unit` が無い／呼び出し失敗／古い（`normalize` 非対応） |
| 70 | matkit 自身の想定外の不具合 |

## 2. コマンド

### `matkit sources [--json]`

収集元の ID・種別・ライセンス・利用条件・対象範囲と、カタログの材料一覧を表示する。
エージェントは最初にこれを読む。

あわせて **採用しなかった収集元の判定**（`status` / 理由 / 根拠 URL）を表示する。
`--json` では `data.sources`（実装済み）と `data.declared`（全宣言。`status` と
`decision` を含む）を返す。採用していない収集元を `--source` に指定すると、
終了コード 2 で理由を返す（ネットワークには出ない）。

### `matkit search QUERY [--source ID]... [--limit N] [--json]`

宣言済みカタログから収集先候補を返す（材料名・別名・キーで照合）。
**Web 全文検索はしない。** 一致しなければ空配列を返し、推測で URL を作らない。

```json
{"query":"Cu","hits":[{"source_id":"wikipedia","material_key":"copper",
  "material_name":"Copper","url":"https://en.wikipedia.org/wiki/Copper",
  "record":"Copper","kind":"html-article","license":"CC-BY-SA-4.0",
  "requires_network":true,"verified":true}]}
```

### `matkit fetch (--source ID --material NAME | --url URL) [options] [--json]`

原本を取得しストアへ保存する。同じ内容なら raw_id は変わらない（`created: false`）。

| オプション | 説明 |
| --- | --- |
| `--source` | `wikipedia` / `file` / `url`（省略時は URL から推定） |
| `--material` | 材料名・別名（カタログ照合。未登録なら終了コード 4） |
| `--url` | 取得対象。`--source file` ならパス |
| `--license` `--license-url` | ライセンスを明示（宣言値と違えば note に残す） |
| `--source-url` `--label` | 元資料の URL・表示名 |
| `--offline` | ネットワークを使わず保存済み原本を返す |

出力: `RawRecord`（`data.raw`）と `data.created`。

### `matkit extract TARGET [options] [--json]`

`TARGET` は保存済み `raw_id`（前方一致可）または手元のパス。パスなら file 収集元として
取り込んでから抽出する。定型データ（HTML の infobox / 縦長テーブル、CSV）のみ対応。

| オプション | 説明 |
| --- | --- |
| `--material` | 材料名（カタログ照合。省略時は原本のヒント） |
| `--source` | パスの出所を宣言する収集元 ID（既定 `file`）。指定すると、その収集元の宣言済みライセンスと表示名を来歴に使い、`"content was read from a local file"` を note に残す。**読み込みは常にローカル**（ネットワークを使わない） |
| `--license` `--license-url` `--source-url` `--label` | 出典情報 |
| `--out PATH` | 文書の書き出し先（`--json` と併用可） |
| `--merge PATH` | 既存文書へ統合 |
| `--in-place` | `--merge` の文書を上書き |

出力: `MaterialDocument`（`status: extracted`）。

### `matkit normalize TARGET [--to-unit U] [--out PATH | --in-place] [--json]`

`unit normalize --batch` を 1 回呼び、全物性を正規化する。**変換前の値は残る。**

- `--to-unit N/mm^2` のように CAE 系の単位を指定できる。
- `unit` が拒否した物性は `normalization_error` に理由を残し、値を書き換えない。
- 物性キーが未対応（`property: null`）のものは正規化しない。

### `matkit evaluate TARGET --temperature T [--temperature T]... [--property KEY]... [--out | --in-place] [--json]`

相関式（曲線フィット）から指定温度の値を計算し、物性値として追加する。
計算値は **導出値**（`derivation`）として記録し、測定値と区別する。

- 温度は `300` / `300K` / `20°C`。換算は `unit` に任せる（`20°C` → `293.15 K`）。
- `--property` で物性を絞り込める。省略すると評価可能な全相関式。
- 式が一意に決まらない・未対応の形の相関式は評価せず、`notes` に理由を残す。
- 1 件も評価できなければ終了コード 3（`evaluation_failed`）。

```console
$ matkit evaluate copper.json -t 300 -t 77.35 --property thermal_conductivity --in-place
  thermal_conductivity [Thermal Conductivity RRR = 50] (T = 300 K)
    extracted : 392.3682449 W/(m*K)
    note      : derived value: computed from the published curve fit at the stated temperature
```

### `matkit check TARGET [--strict] [--out PATH | --in-place] [--json]`

検証して `report` と各物性の `validation` を付ける。検証項目は
[03](03-data-schema.md#5-検証コード一覧)。error があれば終了コード 1。
`--strict` は warning も失敗にする。

### `matkit inspect TARGET [--raw] [--list-store] [--json]`

- `TARGET` が材料文書: 物性・正規化値・検証結果・引用文を表示。
- `TARGET` が raw_id: 原本メタデータ（取得日時・sha256・robots 判定・ライセンス）を表示。
- `--raw`: 抽出箇所（locator）と citation を各物性に表示。
- `--list-store`: ストア内の raw 一覧を追加表示。

### `matkit catalog [--json/--text]`

同梱カタログ（材料 → 取得先 URL）をそのまま出力する。

### `matkit unit-properties [--json/--text]`

`unit properties --json` を呼び、正規化できる物性キーを表示する。
`unit` が古い（`normalize` 非対応）場合は終了コード 6 と更新手順を返す。

### `matkit schema [--kind material|raw]`

JSON Schema を出力する（`schemas/` と同内容）。

## 3. 実行例（銅、実データ）

### 3.1 低温物性（NIST の曲線フィット）

```console
$ matkit search 304 --source nist_trc --json
$ matkit fetch --source nist_trc --material Cu
raw_id     : raw-9a48cf905eb44658
url        : https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm
license    : public-domain-us-government (attribution: NIST Cryogenic Technologies (TRC))
robots     : allowed (2.0s interval)

$ matkit extract raw-9a48cf905eb44658 --out copper-nist.json
Properties (0)

Correlations (7)  曲線フィット係数（物性値ではない）
  thermal_conductivity [Thermal Conductivity RRR = 50] (RRR=50)
    unit      : W/(m*K) (W/(m-K))
    coeffs    : a=1.8743, b=-0.41538, …
    range     : 4K-300K
    fit error : 2 %
    form      : log10_rational_sqrt

$ matkit evaluate copper-nist.json -t 300 -t 77.35 --in-place
$ matkit normalize copper-nist.json --in-place
$ matkit check copper-nist.json --in-place
Validation: 0 error(s), 0 warning(s), 0 info(s)
```

304 Stainless では、熱伝導率・比熱（log10 多項式）は評価でき、ヤング率・線膨張
（T の区分多項式）は `form: null` として係数だけ保存される。評価を試みると
`notes` に「区分多項式は未対応」と残る。

### 3.2 常温の物性（Wikipedia の infobox）

```bash
$ matkit fetch --source wikipedia --material Cu
raw_id     : raw-b26395e10c545cf4
source     : wikipedia (Wikipedia (English))
url        : https://en.wikipedia.org/wiki/Copper
retrieved  : 2026-12-04T16:49:12+00:00
http_status: 200
content    : text/html; charset=UTF-8 (1192088 bytes)
sha256     : b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205
path       : raw/raw-b26395e10c545cf4.html
license    : CC-BY-SA-4.0 (attribution: Wikipedia contributors)
robots     : allowed (1.0s interval)
material   : copper
next       : matkit extract raw-b26395e10c545cf4 --out material.json

$ matkit extract raw-b26395e10c545cf4 --out copper.json
$ matkit normalize copper.json --in-place
$ matkit check copper.json --in-place
…
Validation: 0 error(s), 17 warning(s), 0 info(s)
  [warning] condition_missing: specific_heat depends on temperature but no measurement temperature is recorded
  [warning] unmapped_property: property 'Boiling point' has no canonical key; it is stored as extracted and not normalized <property>
…
$ echo $?
0
```

`inspect --json` で `data.document.report`, `data.citation` が取れる。

## 4. エージェント向けの指針

1. `matkit sources --json` → `matkit search <name> --json` で取得先を決める。
2. `matkit fetch … --json` の `data.raw.raw_id` を控える。
3. 抽出以降は文書ファイルを渡して 1 段ずつ進める（途中結果を確認できる）。
4. 失敗は終了コードで判断する。4 は「その収集元を使ってはいけない」、
   6 は「環境（`unit`）の問題」で、データの問題ではない。
5. `check` の warning は**消そうとしない**。条件が原文に無いなら、無いまま記録する。
