# 04 CLI 仕様

§1–4 は現行仕様。追加コマンドと互換方針は §5 に分ける。

## 1. 共通仕様

- 非対話。標準入力・標準出力・標準エラーを使う。プロンプトを出さない。
- `--json` は原則エンベロープ形式。`catalog` / `schema` は例外で JSON 本体を出す。
- `normalize` / `evaluate` / `check` / `inspect` は `-` で標準入力の材料文書 JSON を読む。エンベロープは直接読めない（`data.document` を抽出する）。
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

`command` `code` `severity` は機械可読な語彙。`message` は人向け。`check` で検査結果が得られた場合はエラーがあっても `ok: true` と `data.document.report` を返し、終了コード 1 を使う。引数の解析段階等ではエンベロープを返せないことがある。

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
| 130 | 中断（Ctrl-C） |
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
| `--source` | `wikipedia` / `nist_trc` / `file` / `url`（省略時は URL から推定） |
| `--material` | 材料名・別名（カタログ照合。未登録なら終了コード 4） |
| `--url` | 取得対象。`--source file` ならパス |
| `--license` `--license-url` | ライセンスを明示（宣言値と違えば note に残す） |
| `--source-url` `--label` | 元資料の URL・表示名 |
| `--offline` | ネットワークを使わず保存済み原本を返す |

出力: `RawRecord`（`data.raw`）と `data.created`。

### `matkit extract TARGET [options] [--json]`

`TARGET` は保存済み `raw_id`（前方一致可）または手元のパス。パスなら file 収集元として
取り込んでから抽出する。定型データ（HTML の infobox / 縦長テーブル、CSV、対象 NIST HTML の相関式）のみ対応。PDF / Excel は未対応。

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

### `matkit qt [--document PATH]... [--json]`

Qt デスクトップ GUI（**推奨**）を起動する。読み取り専用の閲覧と調査設定のみで、
ネットワークを使わない。PySide6 は任意依存（`uv sync --extra qt`）。

| オプション | 説明 |
| --- | --- |
| `--document` | 追加で開く材料文書（省略時は `documents/*.json` と `materials/*/material.json`） |
| `--json` | 起動情報（`store`・`documents`・`scope`）を出してから GUI を開く |
| `--store` | ストア（既定 `.matkit` / `MATKIT_STORE`） |

PySide6 が無い場合は終了コード 6 と導入方法（`uv sync --extra qt`）を返す。
データ操作は `matkit.workspace.Workspace` を経由する。

### `matkit run start --profile ID [options]`

調査プロファイル（`studies/<id>/profile.json`）から **Run** を作り、内蔵エージェント
（`scripted`・LLM なし）で実行する。計画・行動・観測・結果は
`runs/<run_id>/{run.json,events.jsonl,report.json,report.md}` に残る。

| オプション | 説明 |
| --- | --- |
| `--profile` | プロファイル ID（`matkit qt` の調査設定で作る） |
| `--network` | `deny`（既定。ネットワークを使わない）/ `adopted-only`（宣言済みの収集元だけ） |
| `--budget-fetches` | 取得の上限回数（既定 0）。`adopted-only` でも上限に達すると `budget_exhausted` で拒否 |
| `--report-approval` | `auto`（既定。そのまま完了）/ `human`（結果案の確認待ちにする） |
| `--run-id` | Run ID（省略時は日時＋プロファイル名） |

実行するステップ（固定・決定論）:

1. `s1` 収集元と保存済み文書を確認
2. `s2` 原本から抽出（文書が無い場合だけ）
3. `s3` 相関式の評価（要求に温度があり、未評価の式がある場合だけ）
4. `s4` 正規化（`unit`）
5. `s5` 検査
6. `s6` 要求物性ごとの件数を数え、`report.json` / `report.md` を書く

**Coverage（未取得／検証済み／採用済み）は判定しない。** `s6` は件数のみを出し、
`coverage_states: null` と制限書きを併記する。不足は成果として返す（終了コード 0）。

終了コード: 0 = 完了 / 3 = 入力の誤り（未知プロファイル・原本も文書も無い・文書が読めない）/
4 = ネットワーク方針で拒否 / 5 = 抽出の失敗 / 6 = `unit` の問題。

### `matkit run decide RUN_ID (--approve | --reject) --reason TEXT`

承認待ち（`awaiting_human`）の Run に人の判断を記録する。`--reason` は必須。
承認で `succeeded`、却下で `aborted` になり、判断は `run.json` の `decisions` と
`events.jsonl`（`decision.recorded`）に残る。**採用の判断ではない**（A2 で扱う）。

### `matkit run status RUN_ID [--json]`

Run の状態・ステップ・アクションを表示する。`--json` は `data.recomputed_status`
（イベントから再計算した状態）も返す。`run.json` と一致しない場合は監査上の異常。

### `matkit run list [--json]` / `matkit run events RUN_ID [--json]`

Run の一覧（新しい順）と、追記のみのイベントログ（`seq` は 1 から連番）。

### `matkit coverage [--profile ID]... [--property KEY]... [--json]`

要求プロファイルに対する Coverage（[09](09-coverage.md)）を読み取りだけで算定する。ネットワーク・
書き込みはしない。`--profile` 省略時は保存済みの全プロファイル、`--property` 省略時は要求の全物性。

- 状態は `missing` / `candidate` / `acquired_unverified` まで。`verified` / `accepted` は
  原本照合・用途別採用の記録が未実装なので返らない（`source_not_verified` を理由に出す）。
- 要求温度は K/°C/°F を厳密換算して比較し、値側に温度が無ければ `condition_unknown`。
- 要求に無い条件（RRR など）は絞り込みに使わず、候補ごとに列挙する。
- 不足は調査結果であり失敗ではない（終了コード 0）。未知プロファイルは 2、プロファイルの
  内容が不正（未知の版・温度単位の誤りなど）は 3。

### `matkit acquisitions [RAW_ID] [--json]`

取得イベントを表示する。`fetch`（ネットワーク）と `extract`（ローカルファイル）の保存時に
1 件ずつ追記する。同じバイト列を別の日・別の URL から取得しても `raw_id` は同じだが、
`acquisition_id` は別になる。版・URL・ライセンス・robots の判断は取得時点の値を残す。

### `matkit db [--material NAME] [--grade G] [--property KEY] [--temperature T --temperature-unit U] [--state all|verified|adopted] [--profile ID] [--json]`

保存済みの観測を検索する（[08](08-source-registry.md)・[09](09-coverage.md)）。読み取りのみ。

- `--state adopted` は用途（プロファイル）が要る。`--state verified` は機械検査がエラーなしで
  原本照合の記録がある値。既定は `all`（条件・値種別・検査・照合・採否を隠さない）。
- `--temperature` は K/°C/°F を厳密換算して比較し、温度が無い値は除外して件数に出す
  （温度不明を「一致」とみなさない）。`--temperature-unit` の既定は K。
- 材料はキーまたは名称の完全一致。曖昧な部分一致で別材料を混ぜない。
- `counts` には走査・一致と除外理由（material / property / temperature / state / review_stale）を出す。

### `matkit export --profile ID [--property KEY]... [--format markdown|json] [--out PATH] [--json]`

要求・Coverage・採用値・根拠・不足理由を調査結果として出力する（[09](09-coverage.md) §4）。
`--format json` は成果物（`kind=investigation_report`）、`--json` は CLI エンベロープで、
両者は別物。

- 値を出せるのは `license.redistribution` が `allowed` / `allowed-with-attribution` の観測だけ。
  それ以外は値を出さず、参照・ライセンス・locator と `rights_unconfirmed` の除外理由を残す。
- `shortfalls` には不足と未採用を残す（採用の記録が無い値を充足として出さない）。
- Markdown と JSON は同じ内容。出力は調査成果物であり、公開・再配布の許可ではない。

### `matkit review verify|decide|list`

原本照合と用途別採用を追記する（[09](09-coverage.md) §3）。**元の文書は変更しない**。

```
matkit review verify RECORD_ID [--document DOC] [--outcome matches|partially_matches|does_not_match]
                     [--method human|deterministic_quote_match] --actor NAME [--note TEXT]
matkit review decide RECORD_ID --profile ID --decision adopt|reject|hold
                     [--purpose TEXT] [--rights-basis TEXT] --reason TEXT --actor NAME [--note TEXT]
matkit review list [--record RECORD_ID]
```

- 記録は `reviews/verifications.jsonl` / `reviews/decisions.jsonl` に追記する。上書き・削除はしない。
- `adopt` は照合済み（`outcome=matches`）の観測でだけ作れる。`--purpose` と `--rights-basis` は必須。
- 記録は観測の内容指紋（値・条件・正規化結果・出典）とプロファイル `revision` に結び付く。
  変われば Coverage は `review_stale` として失効させ、`verified` / `accepted` に数えない。
- 未知レコード・未照合の採用・必須引数の欠落は終了コード 3。

### `matkit batch plan|run|list|status|digest`

差分駆動バッチ（[14](14-batch-plan.md)）。**plan** は Target（プロファイル）とストアの差分を
出すだけで、取得も書き込みもしない。**run** は差分のうちローカルで埋められる操作だけを
Run として実行する。

| コマンド | 説明 |
| --- | --- |
| `batch plan [--profile ID] [--property KEY] [--network deny\|adopted-only] [--json]` | 差分と操作の一覧（実行しない） |
| `batch run […] [--budget-fetches N] [--report-approval auto\|human] [--stop-on-error] [--json]` | 差分を実行し、`batches/<id>/` に記録 |
| `batch list` / `batch status ID` / `batch digest ID` | 保存済みバッチの確認 |

差分の種類: `missing_value`（値が無い）/ `basis_mismatch`（必要な値種別が無い）/
`unevaluated`（未評価の相関式）/ `unnormalized` / `unchecked` / `no_source`（出典が無い）。
`condition_unknown`（条件不明）は Coverage（A2）まで判定しない。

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
4. 失敗は終了コードとエラー種別で判断する。4 にはアクセス拒否だけでなくオフラインや通信失敗も含まれる。取得制限は迂回しない。6 は `unit` の環境問題。
5. `check` の warning は条件を推測して消さない。`check` の成功を採用と同一視しない。

## 5. 改訂 MVP の CLI 案（未実装）

| コマンド | フェーズ・意味 |
| --- | --- |
| `matkit sources list [--json]` | P0。Registry の一覧。旧 `matkit sources [--json]` は現行表示・JSON を維持 |
| `matkit sources inspect SOURCE [--json]` | P0。経路、観測、利用条件、実装状況、判定履歴・再調査条件。通信なし |
| `matkit sources probe SOURCE [--offline] [--json]` | P1。許可された URL への明示的な最小限の到達確認。オフラインでは通信せず終了コード 4。観測と採用を区別し、データ本体・認証情報を取得・送信しない |
| `matkit sources search --property KEY [--material NAME] [--json]` | P1。Registry の対象範囲を検索。候補・収録未確認も明示。トップレベル `search QUERY` は既存カタログのまま |
| `matkit extract DATASHEET.pdf --out DOC [--json]` | P0。許諾済み・テキスト層のあるローカル PDF の限定抽出。未対応の資料／表は理由を返す。自動取得しない |
| `matkit coverage` | **v1 実装済み**（上記）。`--material` / `--grade` / `--document` による指定は未対応で、プロファイルが要求の入力 |
| `matkit db` / `matkit export` | **実装済み**（上記）。`--material` / `--grade` で探し、`export --profile` で出典付き結果を出す |
| `matkit compare DOC [DOC ...] [--json]` | P1。明示された文書の比較（シェルで展開した `properties/*.json` も可）。材料や条件を勝手に同一視・統合しない |
| Review | P1。人による確認記録を非対話で取り込む。手書きの採否を検査して保存できるようにする。サブコマンド名と引数は未決定 |
| `matkit export --profile ID [--format markdown\|json]` | **実装済み**（上記）。`--material` / `--document` による直接指定は未対応 |

互換方針:

- `sources` のサブコマンド化で裸の `sources`、`sources --json`、`--store` の既存用法・`command: "sources"`・`data.sources` / `data.declared` を壊さない。新しい詳細表現は新サブコマンドから出す。既存 ID `nist_trc` は維持し、`nist-trc` を導入する場合も入力別名に留め、保存・JSON の正規 ID は変えない。
- `fetch` / `extract` / `evaluate` / `normalize` / `check` / `inspect` の引数・安定した終了コードは流用する。`--source` の拒否やネットワーク制約を緩和しない。未実装のコマンドを空のまま公開しない。
- 新規コマンドは非対話。`--json` の標準出力は JSON 1 件のみ（ログは標準エラー）。文書入力を取るコマンドでは `-` を最大 1 入力の標準入力として扱う。`--out` の成果物と stdout のエンベロープを混ぜない。既存の `--out -` は裸の文書 JSON を指定するものではない。
- 調査結果が空・不足・比較不能でも処理成功なら 0 と理由を返す。入力不正は 2 / 3、アクセス・通信失敗は 4、抽出失敗は 5、`unit` 不具合は 6 とする。新規・変更対象では入力スキーマ違反を 3 の構造化エラーに揃える（現行の一部で 70 に落ちる箇所は互換テストを伴う小修正）。
