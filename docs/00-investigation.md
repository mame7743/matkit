# 00 既存資産の調査

作成日: 2026-12-05 / 調査対象: `matkit` リポジトリ、`github.com/mame7743/unit`

## 1. matkit リポジトリの状態（初回調査）

以下は履歴。現在の実装と改訂計画の差分は [07-plan.md](07-plan.md) を参照。

```
$ git log --oneline
25882b5 Initial commit

$ ls
.gitignore  LICENSE   # Python 用 .gitignore と MIT ライセンスのみ
```

コード・ドキュメントは未着手。Python 3.11.4 / uv 0.12.9 / Go 1.27.1 が利用可能。

## 2. `unit`（Go 製）の仕様

`~/ghq/github.com/mame7743/unit`（HEAD `aa65074 物性値の正規化とデータシート表記に対応`）。
matkit が依存する部分だけを実際にビルドして確認した。

### 2.1 正規化サブコマンド

```
$ unit normalize '210GPa' --property youngs_modulus
youngs_modulus = 210000000000 Pa

$ unit normalize --batch --json        # 標準入力: JSON Lines
{"id":"a","value":"8.935 g/cm^3","property":"density","from_unit":"…","to_unit":"…"}

$ unit properties --json               # 物性キー・次元・保存単位の一覧
```

バッチ入力（1 行 1 レコード）:

| フィールド | 必須 | 意味 |
| --- | --- | --- |
| `id` | 任意 | 結果の対応付け。matkit は物性レコード ID を渡す |
| `value` | 必須 | `"8.935 g/cm^3"`、`"≥ 250 MPa"`、`"190–210 GPa"`、`"0.34"` |
| `property` | 必須 | 物性キー（下記 13 種） |
| `from_unit` | 任意 | 表の見出しにだけ単位がある場合の補完 |
| `to_unit` | 任意 | 出力単位（`N/mm^2`、`t/mm^3` など） |

バッチ出力（必ず JSON Lines。失敗行は `error` を返して継続し、1 件でも失敗すれば終了コード 1）:

```json
{"id":"a","property":"density","name":"density","qualifier":"exact","values":["8935"],"unit":"kg/m^3","raw":"8.935 g/cm^3"}
{"id":"b","error":{"code":"dimension_mismatch","message":"..."}}
```

`values` は **十進文字列**（float を経由しない）。範囲は `qualifier:"range"` で 2 要素。
`qualifier` は `exact` `gt` `gte` `lt` `lte` `approx` `range`。

### 2.2 物性キー（`unit properties --json` の実出力）

| key | 保存単位 |
| --- | --- |
| `youngs_modulus` `shear_modulus` `bulk_modulus` `yield_strength` `tensile_strength` `proof_stress_0_2` | `Pa` |
| `poisson_ratio` | `1` |
| `density` | `kg/m^3` |
| `thermal_expansion` | `1/K` |
| `specific_heat` | `J/(kg*K)` |
| `thermal_conductivity` | `W/(m*K)` |
| `melting_point` `max_service_temperature` | `K` |

**この 13 種が matkit の正規化可能な物性の上限**である。沸点・硬さ・電気抵抗率などは
`unit` の表に無いので、matkit は「未対応（unmapped）」として保存し、正規化しない。

### 2.3 エラーコード

`unknown_unit` `syntax` `dimension_mismatch` `offset_unit` `temperature_mode`
`invalid_number` `out_of_range` `unknown_quantity` `unknown_constant`
`unknown_property` `conflicting_units` `error`

matkit はこのコードをそのまま検証結果（`unit_<code>`）に引き継ぐ。

### 2.4 実際に確認した挙動（matkit の設計に効いた点）

| 入力 | 結果 | 影響 |
| --- | --- | --- |
| `"0.34"`（単位なし） | 成功、`unit:"1"` | 無次元値は単位なしで渡せる |
| `"16.64e-6 /K"` | `syntax` エラー（先頭 `/` 不可） | 抽出時に `1/K` へ表記を補う必要がある |
| `"401 W/(m⋅K)"` | 成功（中黒・上付き・`×10⁻⁶` を吸収） | データシート表記の変換は `unit` 側の責務 |
| `"190–210 GPa"` | `range`、2 値 | 範囲を平均に潰さない |
| `"8.935 g/cm^3"` | `8935 kg/m^3`（十進文字列） | 丸めずに保存できる |
| 古い `unit`（`normalize` 無し） | `unit properties --json` が終了コード 2 | 能力検出に `unit properties --json` を使う |

### 2.5 matkit が実装しないこと

- 単位換算・次元判定・qualifier 解釈・範囲の解釈（すべて `unit`）
- 物性キーの語彙（`unit` の表が唯一の情報源）

matkit が行うのは「表記の書き換え」（`/K` → `1/K`、`×10⁻⁶` → `e-6`）だけで、
これは換算ではない。書き換えた場合は `PropertyRecord.notes` に残す。

## 3. 収集元の調査結果

詳細と利用条件は [05-sources.md](05-sources.md)。要点だけ:

| 収集元 | 判定 | 理由 |
| --- | --- | --- |
| Wikipedia 英語版 記事 HTML | **採用**（MVP の主系統） | CC BY-SA 4.0、robots.txt が `/wiki/` の通常記事を許可、infobox が定型 |
| 手元の CSV / HTML | **採用**（テストと再処理の土台） | ネットワーク不要、ライセンスは利用者が明示 |
| 任意 URL（利用者指定） | **採用**（ライセンスは unknown） | 利用者が明示した場合のみ。robots.txt を尊重 |
| NIST TRC 低温物性ページ | **採用**（P2 で実装） | robots.txt は 404（制限の宣言なし）。内容は**曲線フィット係数**なので、係数として保存し `matkit evaluate` で値を計算する |
| NIMS MDR | 不採用（物性値ソースとして） | 調査範囲で対象の銅バルク物性を特定できず。規約第3条が「教育又は研究開発目的の個人に限り」。調査中 30 件のリクエストのうち 6 件が 504 |
| Wikidata | 保留 | CC0 で魅力的だが、単位が QID で与えられ、同一物性に矛盾する複数値がある |
| Materials Project | 採用候補 | 仕様に計算値の項目あり。API キー必須（401）。銅のデータ本体・温度条件は未検証 |
| MatWeb | **不採用** | robots.txt が `User-agent: * / Disallow: /` |
| MakeItFrom / Engineering ToolBox | **不採用** | 利用条件を確認できていない（推測で使わない） |

## 3.1 NIST TRC ページの構造（P2 で確認・実装）

- 一覧ページ `cryogenics/materials/materialproperties.htm` に 41 材料（金属・高分子・複合材）。
- 各ページは `<h1>Material Properties: OFHC Copper (UNS C10100/C10200)</h1>` +
  `<table class="properties">`（列＝物性、行＝`UNITS` / 係数 `a`–`i` / 範囲 / 適合誤差）+
  `<table class="equation">`（式を文章で記述）。
- **表記の揺れが大きい**（実測）: `UNITS` / `. Units` / `units:W/(m•K)`（インライン）、
  `low range`+`high range` と `data range`+`equation range`、`data range (K)`、
  単位列の `W/(m-K)`（ハイフンが積）、`10 -6 /K`（値のスケール）、
  `[(L-L 293 )/L 293 ] x 10 5 unitless`（解釈不能）、`---`（値なし）。
- **式の形も複数**: `log10 y = a+b(log10 T)+…`（多項式）、
  `log10 k = (a+cT^0.5+…)/(1+bT^0.5+…)`（有理式）、`y = a+bT+…`（T の区分多項式）。
- **同じ材料でも 1 列あたりの範囲が違う**（304 のヤング率は 5–65 K と 48–293 K の 2 列）。
- **ページはバイト安定ではない**: 2 回取得すると Cloudflare のチャレンジスクリプト内の
  nonce（`r:'…'`, `t:'…'`）だけが変わり、sha256 が変わる（実測 diff は 6 行）。
  原本を書き換えずに保存する方針なので、同一 URL でも raw_id が変わりうる。

## 4. 未確認・未決定事項

1. AIST の `tpds.db.aist.go.jp` / `sdbs.db.aist.go.jp` は調査時の TCP 443 でタイムアウトし、robots.txt・規約・API を観測できなかった。`www.aist.go.jp` には到達。`aist` は未実装で、旧 `sources.json` の自動経路判定は `rejected`。改訂計画では接続不能・再調査待ちとして、到達できた時点で収録と規約を確認する。
2. `unit` のバージョン表記（`--version` が無い）。matkit は `unit properties --json` の
   内容のハッシュを「能力の指紋」として記録している。バージョン番号が入れば置き換える。
3. PDF 抽出（`pdfplumber`）の採否と、スキャン PDF の扱い。
4. 材料グレード（C10100 など UNS 規格）のカタログ化と、規格間の対応表
   （NIST の UNS はページ見出しから取得済み。規格間の対応は未着手）。
7. NIST の T の区分多項式（ヤング率・線膨張）の評価。`T low` と `f` の意味は
   ページに書かれているが、matkit はまだ評価しない（係数のみ保存）。
5. LLM 抽出の出力検証方法（JSON Schema 準拠の確認までは決めたが、原文照合の方式は未定）。
