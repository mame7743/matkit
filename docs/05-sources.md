# 05 収集元の候補と利用条件

2026-12-05 に実際に `robots.txt` とレスポンスを取得して確認した内容。
**確認できていない利用条件を「大丈夫」と書かない**のがこの文書の方針。

## 1. 採用

### wikipedia — Wikipedia 英語版（記事 HTML）

| 項目 | 内容 |
| --- | --- |
| URL | `https://en.wikipedia.org/wiki/<Title>`（銅は `/wiki/Copper`） |
| ライセンス | **CC BY-SA 4.0**（表示・継承が必要）。帰属: Wikipedia contributors |
| robots.txt | `User-agent: *` が `Disallow: /w/` と `Disallow: /api/`。`/wiki/` の通常記事は許可（`Special:` と管理系のみ拒否） |
| アクセス方針 | 1 記事 1 リクエスト、`min_interval_s: 1.0`、429 は即中断して `Retry-After` を報告 |
| User-Agent | `matkit/<version> (+https://github.com/mame7743/matkit; material-property research)`。`MATKIT_CONTACT` で連絡先を追記 |
| 取得対象 | 記事冒頭の `table.infobox` の `th.infobox-label` / `td.infobox-data` 行 |
| 実測 | 200, 1,192,088 bytes, `text/html; charset=UTF-8` |
| 注意 | API（`/w/api.php`, `/api/rest_v1/`）は robots.txt が拒否しているため使わない。HTML の記事 URL のみ |

銅の記事から取れる物性（infobox）: 密度 8.935 g/cm³（20 °C）、融点 1357.77 K、
線膨張率 16.64×10⁻⁶ /K（20 °C）、熱伝導率 401 W/(m·K)、ポアソン比 0.34、
ヤング率 110–128 GPa、せん断弾性率 48 GPa、体積弾性率 140 GPa、比熱 384.603 J/(kg·K)。

保存物（原本 HTML）は CC BY-SA の派生物なので、`MaterialDocument.raws[].license` に
帰属を保持し、`matkit inspect` が引用文を出す。

### nist_trc — NIST Cryogenic Technologies (TRC)

| 項目 | 内容 |
| --- | --- |
| 一覧 | `https://trc.nist.gov/cryogenics/materials/materialproperties.htm`（41 材料） |
| 銅 | `https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm` |
| ライセンス | 米国政府の著作物（`public-domain-us-government`）。帰属: NIST Cryogenic Technologies (TRC) |
| 免責 | NIST はデータの正確性を保証しない（原文の免責事項）。matkit は注意書きを `license.notes` に保持 |
| robots.txt | **404（制限の宣言なし）**。実測して「empty (no restrictions declared)」として記録 |
| アクセス方針 | `min_interval_s: 2.0`、UA は wikipedia と同じ形式 |
| 内容 | **曲線フィット係数**（`a`–`i`、適用温度範囲、適合誤差）。物性値そのものではない |
| 取得対象 | OFHC Copper（RRR=50/100/150/300/500 の熱伝導率、比熱、線膨張率）、304 Stainless、Aluminum 6061-T6 ほか |
| 注意 | ページはバイト安定ではない（Cloudflare の nonce が毎回変わる）。同じ URL でも raw_id が変わりうる |

`matkit evaluate` で計算した値は導出値として扱う（`derivation`）。実測値と混ぜない。

### file — 手元の CSV / HTML

| 項目 | 内容 |
| --- | --- |
| ライセンス | `unknown`（`--license` で明示した場合のみ記録） |
| アクセス | ネットワークを使わない |
| 用途 | 保存済み原本の再処理、テスト、利用者がダウンロードした資料 |
| ヘッダー | `property` と `value` が必須。`unit` `condition` `grade` `notes` は任意 |

### url — 利用者が指定した URL

| 項目 | 内容 |
| --- | --- |
| ライセンス | `unknown`（`--license` で明示） |
| robots.txt | 取得して拒否なら**取得しない**（終了コード 4） |
| アクセス | `min_interval_s: 2.0`、429 で中断 |
| 用途 | 利用者が「この URL は使ってよい」と判断した資料 |

## 2. 保留（調査継続）

### NIMS Materials Data Repository（`mdr.nims.go.jp`）

- robots.txt: `/contacts/` `/dashboard/` `/links/` のみ拒否。概ね許可。
- データセット単位でライセンスが異なる（CC0 / CC BY など）。API（OAI-PMH / REST）の
  仕様確認が未完。**データセットを特定してから**アダプターを作る。

### Wikidata（`wikidata.org`）

- ライセンス CC0 で魅力的。`Special:EntityData/Q753.json` で銅の構造化データが取れる。
- 実際に確認した課題:
  - 単位が QID（`kg/m³`→`Q13147228` など）で与えられ、`unit` の単位式への対応表が要る。
  - 熱伝導率に 386 / 384.1 / 395 / 401 / 413 と**矛盾する複数値**が並ぶ（条件なし）。
  - 融点が °F と °C で二重登録されている。
- これは `compare`（将来）と `check` の `conflicting_values` の良い題材。
  MVP では採用しない。

### メーカー技術資料（PDF）

銅合金メーカーのデータシート PDF は有用だが、配布条件が資料ごとに異なる。
`--source file` で利用者が持ち込む形を先に成立させ、PDF 抽出（Phase 3）と
利用条件の記録方法を決めてから自動取得を検討する。

## 3. 不採用

| 収集元 | 理由（確認した事実） |
| --- | --- |
| MatWeb (`www.matweb.com`) | robots.txt が `User-agent: *` に対して `Disallow: /`。`Content-Signal: search=yes, ai-train=no, use=reference` | 
| MakeItFrom (`www.makeitfrom.com`) | robots.txt が 404 で実質無制限だが、利用条件を確認できていない（商用データベース）。確認まで使わない |
| Engineering ToolBox ほか | 同上（利用条件未確認） |

robots.txt に拒否が書かれていなくても、**利用条件を確認できなければ採用しない**。
`data/catalog.json` に URL を登録しないことで、matkit からは到達できなくなる。

## 4. 収集元を追加する手順

1. ライセンス・利用条件・robots.txt・レート制限を確認する（この文書に追記する）。
2. `src/matkit/data/sources.json` に宣言を追加する。

```json
{
  "id": "example",
  "name": "Example Materials DB",
  "kind": "api",
  "homepage": "https://example.org/",
  "requires_network": true,
  "license": {
    "id": "CC-BY-4.0",
    "url": "https://creativecommons.org/licenses/by/4.0/",
    "attribution": "Example Org",
    "redistribution": "allowed-with-attribution",
    "notes": "出典表示が必要"
  },
  "terms_url": "https://example.org/terms",
  "access": {
    "min_interval_s": 2.0,
    "user_agent": "matkit/{version} (+https://github.com/mame7743/matkit)",
    "notes": ["robots.txt: …", "API のレート制限: 60 req/h"]
  },
  "coverage": "銅合金の常温物性"
}
```

3. `src/matkit/sources/example.py` に `Source` を実装し `_REGISTRY` へ登録。
4. `src/matkit/data/catalog.json` に材料と取得先を追加（`verified: true` は
   実際に取得・抽出を確認したものだけ）。
5. `tests/fixtures/raw/` に原本を保存し、`tests/fixtures/raw/README.md` に
   取得日時・URL・sha256・ライセンスを記録する。テストはネットワークを使わない。
