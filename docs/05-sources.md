# 05 収集元の候補と利用条件

旧計画での調査記録（Registry の記録日: 2026-12-05）。以下の扱いは調査時のもので、現在も同じ応答・利用条件であるという確認ではない。**新しい評価軸・再評価方針は [08-source-registry.md](08-source-registry.md)**。今回は再取得や採用の変更を行っていない。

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

原本 HTML の保存記録に対して `MaterialDocument.raws[].license` に帰属を保持し、`matkit inspect` が引用文を出す。これだけで派生物・共有時の利用条件の審査はできない。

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

初回調査では保留（robots とデータセット別ライセンスを予備確認）。その後の実測・物性値ソースとしての判定は §3 に記録。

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
改訂計画では、許可された資料を `--source file` 等で持ち込む経路を優先する（PDF 抽出は新 P0、現行は未対応）。自動取得とローカル解析・保存の可否を別にする。

## 3. 採用候補と不採用の判定（旧 P2 で実測）

判定は `src/matkit/data/sources.json` の `status` と `decision`（理由・根拠 URL・日付）に
機械可読で残している。`matkit sources` はこれを表示し、**採用していない収集元の
`fetch` / `search` はその理由を添えて失敗する**（ネットワークには出ない）。

### materials_project — Materials Project（採用候補）

| 項目 | 内容 |
| --- | --- |
| 取得方法 | `GET https://api.materialsproject.org/materials/summary/?formula=Cu&_fields=…`（`X-API-KEY` 必須） |
| 実測 | `/openapi.json` 200（v0.88.3、`security: ApiKeyAuth`）。データ本体は **401** `No API key found in request` |
| ライセンス | 旧調査では CC BY 4.0 / CC BY-NC 4.0 が候補。OpenAPI の `license` クエリに `BY-C` / `BY-NC` / `All`。個別レスポンスのライセンスは未確認 |
| 値の種類 | **第一原理計算値**（測定値ではない）。`density` g/cm³、`bulk_modulus`/`shear_modulus` GPa |
| 判定 | 採用候補。`MATKIT_MP_API_KEY` がある環境でのみ有効化する。**実レスポンスは未検証**（キーが無いため） |

OpenAPI の対象項目は計算された弾性定数などの**候補**で、銅の実レコードや室温での適用性は未確認。Wikipedia には銅一般のヤング率範囲があるが、特定グレードの試験値の代わりにはならない。アダプター開発前にキー・権利・実際の収録を確認し、計算条件と値の種別を記録する。NC 等の資料の利用範囲は資料単位で確認する。

### nims_mdr — NIMS Materials Data Repository（不採用：物性値ソースとして）

| 項目 | 内容 |
| --- | --- |
| robots.txt | `/contacts/` `/dashboard/` `/links/` `/users/` のみ拒否。`/catalog` `/downloads` `/files` は**コメントアウト**（許可） |
| API | `GET /api/v1/datasets?q=copper` 200（JSON:API、20 件/ページ、`total 159`）。旧 `/catalog?q=copper` は 410。`meta.links.next` は `page[page]` 付き。試した `resource_type`、`per_page` は結果に反映されなかった |
| OAI-PMH | `/oai`（`/catalog/oai` は **404**）。全件 `ListIdentifiers` は **504**、`from/until` で分割すれば 200 |
| 銅のデータ | **調査範囲で対象の銅バルク物性を特定できず**。観測したのは XAFS スペクトル、格子熱伝導率計算、誘電関数等 |
| ライセンス | データセット単位（`rights[].identifier` で CC0 / CC BY 4.0 / InC を実測） |
| 利用規約 | 第3条「**教育又は研究開発目的で利用する個人に限り**」提供。第5条「Right Statement に従い出典明示」 |
| 安定性 | 30 リクエスト中 6 回が 504 |
| 判定 | **不採用**（物性値ソースとして）。メタデータ（DOI・ライセンス・md5）専用なら別途判断。用途ゲートが必須 |

### aist_tpds — AIST（旧判定: 不採用／新設計: 接続不能・再調査待ち）

- `www.aist.go.jp` は 200。しかし `tpds.db.aist.go.jp` / `sdbs.db.aist.go.jp` は
  **TCP 443 でタイムアウト**（Azure Japan East の IP）。
- robots.txt・利用規約・API 仕様のいずれも観測できないため、「AIST に公開 API がある」とは言えない。
- プロンプトの例にあった `matkit fetch --source aist` は**実装しない**（未確認の収集元を装わない）。
  TPDS-web に到達でき、規約を確認できた時点で再評価する。

### その他（実測に基づく不採用）

| 収集元 | 判定と根拠 |
| --- | --- |
| AFLOW (AFLUX) | 調べたドキュメントではライセンス文を確認できず。`elastic_tensor_voigt` 等は HTTP 200 で `DB Fail!null`、試した経路で計算密度を確認 |
| OQMD (OPTIMADE) | 試した `/structures` は 200 で結晶構造を返した。対象物性は取得できず |
| JARVIS (NIST) | robots.txt は確認できたが `/optimade/v1/info`・`/jarvisdft/api/` が 404。対象データの取得経路を確認できず |
| 銅合金メーカー PDF | 調べたサイトで自動取得の明示許諾を確認できず。JX金属は著作権留保を明記。資料の持ち込み可否・抽出対応は別判定 |

## 4. 不採用

| 収集元 | 理由（確認した事実） |
| --- | --- |
| MatWeb (`www.matweb.com`) | robots.txt が `User-agent: *` に対して `Disallow: /`。`Content-Signal: search=yes, ai-train=no, use=reference`。`sources.json` に `status: rejected` として判定理由付きで宣言 | 
| MakeItFrom (`www.makeitfrom.com`) | robots.txt が 404 で実質無制限だが、利用条件を確認できていない（商用データベース）。確認まで使わない |
| Engineering ToolBox ほか | 同上（利用条件未確認） |

robots.txt に拒否が書かれていなくても、**利用条件を確認できなければ自動収集に採用しない**。カタログに登録しないことはカタログ経由の取得を防ぐだけであり、汎用 URL の権利確認にはならない。取得制限の迂回には使わない。

## 5. 現行実装での収集元登録手順

ここは旧宣言形式の手順。追加・再評価の判断は [08](08-source-registry.md) を参照する。

1. ライセンス・利用条件・robots.txt・レート制限を確認する（この文書に追記する）。
   確認できた事実（HTTP ステータス・引用）を残し、確認できないものは採用しない。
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
   `status` を `adopted` にし、`decision`（判定・理由・根拠 URL・日付）を書く。
   採用しない場合は `status: rejected`/`candidate` と `decision` だけを宣言する
   （アダプターは作らない。`fetch` は理由付きで失敗する）。
4. `src/matkit/data/catalog.json` に材料と取得先を追加（`verified: true` は
   実際に取得・抽出を確認したものだけ）。
5. `tests/fixtures/raw/` に原本を保存し、`tests/fixtures/raw/README.md` に
   取得日時・URL・sha256・ライセンスを記録する。テストはネットワークを使わない。
