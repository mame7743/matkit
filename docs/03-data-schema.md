# 03 データスキーマとストア

**現行のモデル版は 0.2.0**（`check` は 0.1.0 文書も受け付ける）。以下の §1–5 は現行仕様。Evidence Management の追加案は §6 に分ける。CLI エンベロープの版は別。
JSON Schema は `schemas/material.schema.json`（材料文書）と `schemas/raw.schema.json`
（原本メタデータ）。どちらも Pydantic モデルから生成しており、
`tests/test_schemas.py` がドリフトを検出する。生成方法:

```bash
matkit schema --kind material > schemas/material.schema.json
matkit schema --kind raw      > schemas/raw.schema.json
```

## 1. ストアのレイアウト

```
.matkit/                                  （MATKIT_STORE / --store で変更可）
├── raw/
│   ├── raw-b26395e10c545cf4.html         原本（内容アドレス、無改変）
│   └── raw-b26395e10c545cf4.meta.json    RawRecord
├── extract/
│   └── raw-b26395e10c545cf4.json         抽出結果（再処理の記録）
├── materials/
│   └── copper/material.json              材料文書（GUI が自動で一覧する）
├── documents/
│   └── copper-nist.json                  材料文書（`--out` の出力先の例。GUI も一覧する）
├── studies/
│   └── copper-study/profile.json         調査プロファイル（要求条件・草案版 0.1.0-draft）
├── acquisitions/
│   └── raw-b26395e10c545cf4.jsonl        取得イベント（いつ・どこから・どの利用条件で得たか）
├── reviews/
│   ├── verifications.jsonl               原本照合の記録（追記のみ・内容指紋つき）
│   └── decisions.jsonl                   用途別の採否（追記のみ・指紋とプロファイル版つき）
├── sources.local.json                    利用者が記録した収集元の候補（取得は有効化しない）
└── cache/
    └── robots/en.wikipedia.org.txt       robots.txt のキャッシュ（24 時間）
```

- 原本は **sha256 の先頭 16 桁**で名前を決める（`raw_id = "raw-" + sha256[:16]`）。
  同じ内容・拡張子ならバイト列を再利用し、raw_id は同じ。
- **内容の識別（`raw_id`）と取得の識別（`acquisition_id`）は別。** `RawRecord`（`raw/*.meta.json`）は
  内容に付くメタデータで、再取得では上書きされ得る。取得の履歴は `acquisitions/<raw_id>.jsonl`
  に 1 行ずつ追記し、同時刻・同条件の重複だけを除く。`matkit acquisitions [RAW_ID]` で読める。
- 読み出し時に sha256 を再計算して照合する。改変されていれば `DataError`。
- `Store` の書き込みは一時ファイル + `os.replace`。CLI の `--out` / `--in-place` の文書保存は別経路。JSON はキー順固定・末尾改行あり。

### 調査プロファイル（`StudyProfile`、草案）

GUI の「調査設定」と `matkit coverage` / `matkit batch` が使う要求条件。値の適合判定は
`matkit coverage`（[09](09-coverage.md)）が行う。`profile_id` は slug、`revision` は 1 から単調増加。
GUI の更新は `revision` の一致を要求し、不一致は 409 として上書きしない。

```json
{
  "schema_version": "0.1.0-draft",
  "profile_id": "copper-study",
  "revision": 2,
  "title": "銅の調査",
  "material": {"key": "copper", "name": null, "standard": "UNS", "grade": "C10100", "state": null},
  "requirements": [
    {
      "property": "thermal_conductivity",
      "temperature": {"kind": "point", "value": "20", "low": null, "high": null, "unit": "°C"},
      "allowed_value_basis": ["measured"],
      "conditions": {"rrr": "100"},
      "note": null
    }
  ]
}
```

`temperature.kind` は `none`（温度で絞り込まない）／`point`／`range`。数値は十進文字列で、
`range` は `low ≤ high` を検査する。`allowed_value_basis` は
`measured` / `calculated` / `estimated` / `unknown` で、空・重複は不可。
`conditions` は物性キー以外の要求条件（例: RRR・熱処理）で、キーは英小文字・数字・
アンダースコア。値側にその条件が無ければ `condition_unknown` として充足に数えない。
未知の `schema_version` は保存も上書きもしない（`src/matkit/profiles.py`）。

### ローカル記録の収集元（`LocalSourceRecord`、草案）

GUI の「収集元」画面が書く候補メモ。**取得・保存の許可ではない**。matkit の取得経路は
同梱の `data/sources.json`（と `get_source()` のゲート）だけを見るため、ここに URL を
書いても `fetch --source` は有効にならない（テストで固定）。

```json
{
  "schema_version": "0.1.0-draft",
  "sources": [
    {
      "schema_version": "0.1.0-draft",
      "id": "jx-nmm-pdf",
      "name": "JX金属 技術資料",
      "kind": "pdf",
      "url": "https://www.jx-nmm.com/guide/",
      "license": null,
      "status": "candidate",
      "notes": ["手元に PDF がある。自動取得の許諾は未確認"],
      "updated_at": "2026-12-05T03:40:00Z"
    }
  ]
}
```

`kind` は `url` / `html` / `api` / `pdf` / `excel` / `csv` / `file` / `other`、
`status` は `candidate` / `deferred` / `rejected`（`adopted` は持たない — 採用は同梱宣言と
アダプターの話であり、GUI から付与できない）。未知版・壊れたファイルは読み取り時に
理由を返し、GUI は保存を 409 で拒否して上書きしない。

## 2. 材料文書（`MaterialDocument`）

```json
{
  "schema_version": "0.2.0",
  "material": {
    "name": "Copper",
    "key": "copper",
    "aliases": ["copper", "cu", "純銅", "銅"],
    "symbol": "Cu",
    "grade": null,
    "standard": null,
    "uns": null,
    "form": null,
    "state": null,
    "notes": []
  },
  "properties": [
    {
      "id": "copper:density:b26395e10c545cf4:05",
      "property": "density",
      "name_raw": "Density (at 20° C)",
      "value": {
        "qualifier": "exact",
        "values": ["8.935"],
        "unit": "g/cm^3",
        "unit_raw": "g/cm^3"
      },
      "raw_text": "8.935 g/cm^3",
      "conditions": [
        {
          "name": "temperature",
          "quantity": {"qualifier": "exact", "values": ["20"], "unit": "°C", "unit_raw": "°C"},
          "text": "at 20° C"
        }
      ],
      "applicability": {},
      "status": "validated",
      "normalized": {
        "qualifier": "exact",
        "values": ["8935"],
        "unit": "kg/m^3",
        "target_unit": "kg/m^3",
        "tool": {
          "name": "unit",
          "path": "/Users/…/bin/unit",
          "catalog_sha256": "…",
          "properties_url": null
        },
        "request": {"id": "copper:density:b26395e10c545cf4:05", "value": "8.935 g/cm^3", "property": "density"}
      },
      "normalization_error": null,
      "validation": {"checked_at": "2026-12-05T01:00:00Z", "issues": []},
      "provenance": {
        "raw_id": "raw-b26395e10c545cf4",
        "raw_sha256": "b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205",
        "source_id": "wikipedia",
        "url": "https://en.wikipedia.org/wiki/Copper",
        "record": "Copper",
        "retrieved_at": "2026-12-04T16:49:12Z",
        "license": {
          "id": "CC-BY-SA-4.0",
          "url": "https://creativecommons.org/licenses/by-sa/4.0/",
          "attribution": "Wikipedia contributors",
          "redistribution": "allowed-with-attribution",
          "notes": null
        },
        "extractor": "html-infobox+table/0.1.0",
        "locator": {
          "kind": "html-infobox-row",
          "detail": {"table": 0, "row": 20, "value_cell": 0, "label": "Density (at 20° C)", "value_text": "8.935 g/cm^3"},
          "excerpt": "Density (at 20° C): 8.935 g/cm^3"
        },
        "citation": "Wikipedia (English) - Copper, https://en.wikipedia.org/wiki/Copper"
      },
      "notes": []
    }
  ],
  "raws": [
    {
      "raw_id": "raw-b26395e10c545cf4",
      "sha256": "b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205",
      "source_id": "wikipedia",
      "url": "https://en.wikipedia.org/wiki/Copper",
      "record": "Copper",
      "retrieved_at": "2026-12-04T16:49:12Z",
      "license": {"id": "CC-BY-SA-4.0", "attribution": "Wikipedia contributors"}
    }
  ],
  "created_at": "2026-12-04T16:50:00Z",
  "updated_at": "2026-12-04T16:51:00Z",
  "generator": {"name": "matkit", "version": "0.1.0", "schema_version": "0.1.0"},
  "report": {
    "checked_at": "2026-12-04T16:51:00Z",
    "strict": false,
    "errors": 0,
    "warnings": 17,
    "infos": 0,
    "issues": [
      {
        "severity": "warning",
        "code": "condition_missing",
        "message": "thermal_conductivity depends on temperature but no measurement temperature is recorded",
        "field": null,
        "hint": "条件が原文に無い場合は補完せず、そのまま記録する"
      }
    ]
  },
  "notes": ["extracted 21 rows from the infobox"]
}
```

### 相関式（`correlations`）

曲線フィットは物性値ではないので、`properties` とは別の配列に置く。

```json
{
  "id": "copper:thermal_conductivity:corr2:9a48cf905eb44658",
  "property": "thermal_conductivity",
  "name_raw": "Thermal Conductivity RRR = 100",
  "variant": {"RRR": "100"},
  "unit": "W/(m*K)",
  "unit_raw": "W/(m-K)",
  "coefficient_scale": null,
  "coefficients": [
    {"symbol": "a", "value": "2.2154", "numeric": true},
    {"symbol": "i", "value": "0.003207", "numeric": true}
  ],
  "data_range": {"low": "4", "high": "300", "raw": "4K-300K"},
  "equation_range": {"low": "4", "high": "300", "raw": "4K-300K"},
  "curve_fit_error": "1",
  "equation_text": "For Thermal Conductivity only: Curve fit equation of the form: log 10 k = (a + c T 0.5 + …",
  "form": "log10_rational_sqrt",
  "form_reason": null,
  "provenance": {"…": "…"},
  "notes": []
}
```

| フィールド | 意味 |
| --- | --- |
| `variant` | 列見出しに書かれた条件（`RRR=100`、`UNS` など）。物性キーとは別に保持する |
| `unit` / `unit_raw` | 解釈できた単位式 / 原文の表記。解釈できなければ `unit: null` |
| `coefficient_scale` | 式の値に掛ける係数（`10^-6/K` なら `1e-6`）。**換算ではなく表記の分解** |
| `data_range` / `equation_range` | 資料が保証する温度範囲（K） |
| `curve_fit_error` | 原文の適合誤差（`"10 (T < 15K); 5 (T ≥ 15K)"` のような文字列も保持） |
| `equation_text` | 式の原文（切り詰めない） |
| `form` | **matkit が評価できる形だけ**（`log10_polynomial` / `log10_rational_sqrt`）。それ以外は `null` |
| `form_reason` | `form` が `null` の理由（式が見つからない / 曖昧 / 未対応の形 / 単位が読めない） |

### 導出値（`derivation`）

相関式から計算した値を `PropertyRecord` として追加するとき、必ず `derivation` を付ける。

```json
{
  "property": "thermal_conductivity",
  "value": {"qualifier": "exact", "values": ["396.323959"], "unit": "W/(m*K)"},
  "conditions": [
    {"name": "temperature", "quantity": {"values": ["300"], "unit": "K"}, "text": "T = 300 K"}
  ],
  "applicability": {
    "basis": "published curve fit (not a measurement)",
    "correlation_id": "copper:thermal_conductivity:corr2:…",
    "data_range": "4K-300K",
    "curve_fit_error_percent": "1",
    "rrr": "100"
  },
  "derivation": {
    "kind": "correlation",
    "correlation_id": "copper:thermal_conductivity:corr2:…",
    "form": "log10_rational_sqrt",
    "temperature_k": "300",
    "curve_fit_error": "1",
    "coefficient_scale": null,
    "rounding": "10 significant digits"
  },
  "notes": ["derived value: computed from the published curve fit at the stated temperature", "not a measured value; report the fit error together with this number"]
}
```

`derivation` がある値は**測定値ではない**。レポートや比較では、適合誤差と温度を必ず添える。

### 不変条件

| 対象 | 不変条件 |
| --- | --- |
| `value` | **原文の値**。`unit` の出力ではない。`values` は十進文字列、範囲なら 2 要素 |
| `normalized` | `unit` の出力そのまま。`request` に `unit` へ渡した JSON を保存 |
| `value` と `normalized` | 両方保持する。どちらか一方を消さない |
| `normalization_error` | `unit` が拒否した理由（`code` は `unit` のエラーコード） |
| `property` | `unit` の物性キー、または `null`（未対応）。**推測で埋めない** |
| `values` が空 | 数値として切り出せなかった。`check` が `value_missing` error にする |
| `conditions` | 原文にある条件のみ。温度依存物性で条件が無ければ `condition_missing` warning |
| `provenance` | 全物性値に必須。空にできない（`check` が error） |
| `locator.excerpt` | 原本の該当箇所のテキスト（最大 400 文字） |
| `status` | `extracted` → `normalized` → `validated`。現行の `validated` は検査済みの印で、エラーなし・原本照合済み・採用済みを意味しない |
| `id` | `{material_key}:{property|slug}:{raw の sha 先頭8}:{連番}` で決定的 |
| `correlations[].coefficients` | 原文の十進表記のまま。`---` などのプレースホルダは `numeric: false` |
| `correlations[].form` | 評価できる形のみ。`null` は「評価しない」の意味（失敗ではない） |
| `derivation` | 相関式からの導出値に必須。無いレコードを実測値とはみなせない |

### 数値を文字列で持つ理由

`unit` は `math/big.Rat` で倍率を計算し、`FormatRat` で正確な十進文字列を返す。
float に変換すると `7.85e-9` `1.2e-5` のような値が往復で壊れる。
matkit は文字列のまま保存し、必要な解釈は `unit` と `decimal.Decimal` に任せる。

## 3. 原本メタデータ（`RawRecord`）

```json
{
  "schema_version": "0.1.0",
  "raw_id": "raw-b26395e10c545cf4",
  "sha256": "b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205",
  "path": "raw/raw-b26395e10c545cf4.html",
  "byte_size": 1192088,
  "content_type": "text/html; charset=UTF-8",
  "source_id": "wikipedia",
  "source_label": "Wikipedia (English)",
  "record": "Copper",
  "url": "https://en.wikipedia.org/wiki/Copper",
  "retrieved_at": "2026-12-04T16:49:12Z",
  "http_status": 200,
  "license": {
    "id": "CC-BY-SA-4.0",
    "url": "https://creativecommons.org/licenses/by-sa/4.0/",
    "attribution": "Wikipedia contributors",
    "redistribution": "allowed-with-attribution",
    "notes": null
  },
  "access": {
    "min_interval_s": 1.0,
    "user_agent": "matkit/0.1.0 (+https://github.com/mame7743/matkit; material-property research)",
    "robots_checked": true,
    "robots_allowed": true,
    "robots_rule": "https://en.wikipedia.org/robots.txt: allow https://en.wikipedia.org/wiki/Copper",
    "notes": ["robots.txt is empty …"]
  },
  "request": {"method": "GET", "url": "https://en.wikipedia.org/wiki/Copper", "user_agent": "…", "accept": null},
  "material_key": "copper",
  "material_hint": "Copper",
  "notes": ["infobox rows skipped (not material property values): Atomic number (Z), Group, …"]
}
```

`extract/` に保存する抽出結果ファイルは次の形（raw ID ごとに最新の、マージ前の抽出結果。同一 raw の再処理履歴ではない）:

```json
{"raw_id": "raw-…", "extractor": "html-infobox+table/0.1.0",
 "notes": ["extracted 21 rows from the infobox"], "document": { …MaterialDocument… }}
```

## 4. スキーマのバージョン方針

- 現行の `Open` 基底クラスは未知フィールドを無視し、再保存で失う。新版を旧版で書き戻しても拡張情報が保存される保証はない。
- `schema_version` が未知なら `check` が
  `schema_version_unsupported` error を出す。黙って解釈しない。
- 変換が必要になったら `matkit-migrate` 相当を別途用意する（未実装）。

## 5. 検証コード一覧

| severity | code | 意味 |
| --- | --- | --- |
| error | `schema_version_unsupported` | 未知のスキーマ版 |
| error | `material_name_missing` | 材料名が空 |
| error | `missing_property_records` | 物性値が 1 件も無い |
| error | `provenance_missing` | 出典・原本・抽出箇所の欠落 |
| error | `value_missing` | 数値を切り出せなかった |
| error | `unknown_property_key` | `unit` が知らない物性キー |
| error | `not_normalized` | 正規化前 |
| error | `unit_<code>` | `unit` が拒否（`dimension_mismatch` など） |
| error | `qualifier_values_mismatch` | range なのに 2 値でない等 |
| error | `invalid_number` | 十進数として読めない／非有限 |
| warning | `license_unknown` | ライセンス不明 |
| warning | `source_locator_missing` | URL も資料名も無い |
| warning | `unmapped_property` | 物性キー未対応（保存はする） |
| warning | `non_canonical_unit` | 保存単位以外で保持 |
| warning | `condition_missing` | 温度依存物性なのに温度条件が無い |
| warning | `plausibility_range` | 工学的妥当範囲の外 |
| warning | `duplicate_property` | 同じ条件で同じ物性が重複 |
| warning | `conflicting_values` | 同じ条件・適用範囲で異なる値（平均にしない） |
| error | `correlation_unit_missing` | 相関式の単位が読めない（次元を保証できない） |
| error | `correlation_coefficients_missing` | 数値の係数が 1 つも無い |
| error | `derivation_unknown_correlation` | 導出値が文書内に無い相関式を指している |
| warning | `correlation_not_evaluable` | 式を一意に決められない・未対応（係数は保存済み） |
| warning | `correlation_range_missing` | 適用温度範囲が無い |
| warning | `derivation_outside_range` | 評価温度が資料の範囲外（外挿） |
| info | `correlations_only` | 相関式だけの文書（`evaluate` 前） |

## 6. Evidence Management の拡張設計（未実装）

既存 `MaterialDocument` / `PropertyRecord` / `RawRecord` を再利用する。下記は追加項目・型の案で、`schemas/` は現行実装のまま。材料文書・原本・CLI エンベロープ・Registry の版は個別に管理する。旧文書を読むテストを維持し、追加項目の初期値は未知／未確認。新しい型で書き出す前に版検査と変換方針を決め、旧 CLI で新版を書き戻す運用を推奨しない。

| 対象 | 保持・追加する情報 |
| --- | --- |
| 材料／物性 | `MaterialInfo` の材料名、規格、グレード、状態。レコードの採取対象と結び付ける（混在グレードを文書の材料属性で上書きしない）。物性キーと原ラベルを併記 |
| 値・条件 | 原値・原単位・raw text と `unit` の正規化結果を保持。試験温度・方向・熱処理・適用温度範囲などを原文と構造化値で保持し、読めない項目は不明。`Correlation` と `derivation` は維持 |
| 値の性質 | `value_basis`（案）: `measured / calculated / estimated / unknown`。別軸の `source_role`: `primary / literature / unknown`。文献値は資料の由来であり文献に実測／計算のどちらも載る。既存の相関評価は `calculated` + `derivation`、その他は根拠なしに実測へ移行しない |
| 資料と取得来歴 | URL または DOI・資料番号・版等の識別子、取得日時、実際の原本の SHA-256、source ID と利用条件の根拠。内容 ID はバイト列の識別に使い、同じバイト列でも取得元・利用条件の異なる取得イベントを別 ID で記録する |
| 抽出根拠 | `Provenance` と `Locator` を拡張。抽出方法（定型・手動・LLM）と実行器・版、CSV の行・列、PDF の物理ページ（1 始まり）と判明した表番号／セル／ページ上の位置。抜粋は許されるときのみ保存し、代わりに資料 ID・ページ等で参照できるようにする |
| 検査と採用 | 既存の処理 `status` を再利用し、機械検査結果・原本照合・採否は別の記録。見直し対象のレコード ID と内容指紋を持ち、材料・値・条件・根拠・正規化結果が変われば以後の確認を失効させる。原本照合は人の記録または対応する決定論的照合で残し、単なる locator の存在と区別 |

### 保存と再実行の境界

- 許諾済み資料は既存の内容アドレスの原本ストアへ保存する。複製不可でもローカル解析と参照記録が許される場合は、永続コピーなしの参照モードで扱う（案）。ハッシュは実際に読んだバイト列からのみ計算し、読めない資料では未確認のままとする。再実行時は利用者が資料を再提示し、ハッシュを照合する。原本の自動ダウンロードで補わない。
- 取得イベント、処理結果の入力参照・版、レビューと出力が結び付くようにする。時刻や出力先が異なっても、入力の内容・設定を特定できるようにする。既存 `raw_id` だけを監査上の取得 ID にしない。
- `check` は現行では出典の項目を確認するが、原本を開き直して抜粋まで証明しない。新しい原本照合は `raw_sha256`（原本が再読できる場合）、取得来歴と locator、該当する値・単位・条件の根拠を確認する。原本を読めない場合は「未照合」とする。
- PDF から手作業で CSV に転記する場合は転記方法を明示し、CSV 自体の locator と元資料の識別子・ページ・表を区別する。転記後の CSV のハッシュを PDF 原本のハッシュとはみなさない。
- LLM 候補の入口は別の外部入力スキーマを想定する。`accepted`・検査成功等は入力から信用せず、型・数値と根拠を決定論的に検査する。照合できないものは理由付きの候補に留め、正式な採用データとは混ぜない。
