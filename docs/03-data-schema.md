# 03 データスキーマとストア

**スキーマ版は 0.2.0**（0.1.0 の文書も読める。追加のみの変更）。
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
│   └── copper/material.json              材料文書
└── cache/
    └── robots/en.wikipedia.org.txt       robots.txt のキャッシュ（24 時間）
```

- 原本は **sha256 の先頭 16 桁**で名前を決める（`raw_id = "raw-" + sha256[:16]`）。
  同じ内容を再取得しても raw は増えず、raw_id も変わらない。
- 読み出し時に sha256 を再計算して照合する。改変されていれば `DataError`。
- 書き込みは一時ファイル + `os.replace`（アトミック）。JSON はキー順固定・末尾改行あり。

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
| `status` | `extracted` → `normalized` → `validated`。check 後は全件 `validated` |
| `id` | `{material_key}:{property|slug}:{raw の sha 先頭8}:{連番}` で決定的 |
| `correlations[].coefficients` | 原文の十進表記のまま。`---` などのプレースホルダは `numeric: false` |
| `correlations[].form` | 評価できる形のみ。`null` は「評価しない」の意味（失敗ではない） |
| `derivation` | 導出値に必須。無い `PropertyRecord` は測定値（または抽出値） |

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

`extract/` に保存する抽出結果ファイルは次の形（再処理の監査用）:

```json
{"raw_id": "raw-…", "extractor": "html-infobox+table/0.1.0",
 "notes": ["extracted 21 rows from the infobox"], "document": { …MaterialDocument… }}
```

## 4. スキーマのバージョン方針

- `schema_version` は破壊的変更でのみ上げる。フィールド追加は追加のみ（`Open` 基底クラスは
  未知フィールドを無視して読む）。
- 読み込み時に `schema_version` が未知なら `check` が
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
