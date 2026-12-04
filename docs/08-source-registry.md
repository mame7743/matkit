# 08 Source Registry 設計

**設計案・未実装**。現行の収集元定義 `src/matkit/data/sources.json` と調査記録 [05](05-sources.md) は今回変更しない。Registry は「どこを調べたか」「その経路を利用してよいか」「matkit で実行できるか」を別々に答える。資料ごとの利用判断を収集元の名前だけで下さない。

## 1. データの分離

| 区分 | 管理する情報 |
| --- | --- |
| `identity` | 現行の `id` を維持。名称、公式 URL、運営組織、種別（不明は `null`）。`file` / `url` は提供組織ではなく汎用経路 |
| `routes[]` | 対象 URL・パスと操作の範囲（公開ページ、公式 API、手動ダウンロード、持ち込み等）、アクセス方式 `public / api_key / restricted / unknown`（ローカルは `not_applicable`）、必要な認証・用途・頻度。秘密値は保持しない |
| `observations[]` | 調査日時（UTC、日付しかなければ日付精度）、対象経路・条件、根拠 URL、HTTP ステータス・タイムアウト・観測メモ。到達性 `reachable / unreachable / unknown` は観測時点・経路に限定。401・404・429・504 は応答の事実であり、対象データ取得成功ではない |
| `robots` | 観測参照と、対象 URL・User-Agent に対する `allowed / disallowed / not_declared / unknown / not_applicable`。404 は `not_declared` でありデータ利用の許諾ではない |
| `permissions` | 操作別に自動取得、手動取得、ローカル解析、原本保存、データ再利用、再配布、商用利用、LLM への入力を分ける。各操作は `allowed / denied / conditional / unknown / not_applicable`、適用範囲（提供元・経路・資料・用途）、条件、根拠参照を持つ。`conditional` は条件が確認できた場合だけ実行可 |
| `coverage_claims[]` | 材料・規格・グレード、物性キー、条件・範囲、データ生成種別、値か相関式か、根拠。`observed / documented / not_found_in_scope / unknown` を区別し、検索語や対象エンドポイントも残す |
| `implementation` | 経路ごとに `available / planned / not_implemented`。取得アダプター、対応形式・抽出器を区別する。登録や実装は利用許諾を意味しない |
| `decisions[]` | 経路・用途ごとの `adopted / candidate / deferred / rejected / unassessed`、判定理由、根拠 URL／観測 ID、判断日時、再調査条件。旧判定も履歴として残す |

同一サービスでも API の仕様、データ本体、規約、robots.txt は別の対象。例: AIST の組織サイトの HTTP 200 と TPDS の TCP タイムアウトを一つの状態にまとめない。API スキーマ上の弾性定数は `documented` な項目であり、銅の実レスポンスで確認した値ではない。

AIST TPDS を移行する場合の関連付けの例（部分表現。日付は現行 JSON の記録日であり、精密な観測時刻は補わない）:

```json
{
  "identity": {"id": "aist_tpds", "name": "AIST TPDS-web", "homepage": "https://tpds.db.aist.go.jp/"},
  "routes": [{"id": "tpds_web", "access_method": "unknown", "implementation": "not_implemented"}],
  "observations": [{"id": "o1", "route_id": "tpds_web", "recorded_date": "2026-12-05", "target": "https://tpds.db.aist.go.jp/robots.txt", "result": "tcp_timeout", "reachability": "unreachable"}],
  "coverage_claims": [],
  "permissions": [{"route_id": "tpds_web", "action": "automated_fetch", "state": "unknown"}],
  "decisions": [{"route_id": "tpds_web", "scope": "automated_fetch", "state": "deferred", "evidence_refs": ["o1"], "reason": "接続できず利用条件を確認できない", "recheck_when": "公式入口から到達可能になったとき"}]
}
```

空の `coverage_claims` は収録なしではなく記録なし。`deferred` と `unknown` から自動経路は有効にならない。旧 `rejected` とその理由は、この例からは省略したが移行時に別の履歴として残す。

## 2. 実行時の利用判断（計画）

- **Discover** は収集元の候補や公開メタデータを利用判断と区別して表示する。Registry の閲覧・検索はローカル。`probe` は別の明示操作で、許可された確認先と頻度に限る。自動で採用判定を書き換えない。
- **Fetch** の自動経路では、対象 URL・操作の許諾、robots、用途・認証、アダプターをそれぞれ確認する。未知・条件未充足の新規経路は有効化しない。汎用 `url` やリダイレクトを既知の取得制限の迂回に使わない。規約の不明・変更は再調査に戻す。
- **ローカル取り込み**はネットワークの採用判定に依存しない。利用者が適法に入手し解析可能な資料を対象とし、出典 ID の指定だけでは解析・保存・公開の許可にならない。資料ごとの条件と根拠を記録する。原本を複製できない場合は複製せず、許される範囲の参照・ハッシュだけを保存する（参照モードの設計は [03](03-data-schema.md#6-evidence-management-の拡張設計未実装)）。
- **下流の利用**でも目的別に判断する。取得可から保存可・再配布可・商用可・LLM 入力可を導かない。規約と資料のライセンスの両方を確認し、条件が矛盾する場合は自動で許可に倒さない。LLM への入力は利用先・送る情報の範囲・保存条件を確認し、未確認の場合は送信しない。原文・抜粋・派生データにも個別の条件があり得る。

## 3. 再評価と再調査条件

下表は既存の観測を読み直した**設計上の扱い**であり、今回は HTTP の再調査も新規採用も行っていない。URL・HTTP 観測・旧判定は [05](05-sources.md) と現行 JSON に保持する。

| 収集元 | 既存観測と見直し後の扱い | 再調査の入口・条件 |
| --- | --- | --- |
| Wikipedia | 許可された通常記事 HTML の既存経路・出典表示を維持。記事にある数値を一次測定とはみなさない | 文書形式・利用規約・robots の変更、資料ごとの帰属と継承 |
| NIST TRC | HTML 取得・既知式の評価を維持。robots 404 は許諾の根拠にしない | [NIST 著作権・免責](https://www.nist.gov/copyrights-and-disclaimers)と個別ページの第三者資料の扱い、公式 API の有無（未確認）、式・単位・温度範囲・RRR・適合誤差を確認 |
| Materials Project | OpenAPI 200、データ本体 401。`api_key` の候補。収録候補は計算値で、銅の対象レコードや適用温度は未確認 | 正規の認証が利用できるとき、実レスポンス・計算条件・資料単位ライセンス・頻度と利用条件を確認 |
| NIMS MDR | 既存の物性値ソースとしての不採用を保持。調査範囲の検索では対象の銅バルク物性を特定できず。教育・R&D の個人を対象とする規約、調査中の 504 を保持 | 対象データセットの DOI・権利・利用目的が確認できた場合。メタデータ用途は別判定 |
| NIMS Kinzoku | MDR と独立した調査候補（運営組織の公式入口・URL・形式・利用条件は今後確認）。旧 MDR の判定を継承しない | 公式資料を特定し、提供範囲・アクセス方式・資料の権利を確認 |
| AIST TPDS | `unreachable`（調査時の TCP タイムアウト）・権利と収録は `unknown`。新設計では `deferred`（再調査待ち）。旧 `rejected` は当時の自動経路判定として残す | 公式入口から到達できたら、対象資料・検索経路・利用条件と robots を確認 |
| AFLOW | AFLUX で計算密度を観測。弾性照会は HTTP 200 でも `DB Fail!null`。ライセンス未確認のため自動経路の不採用を維持 | 公式のデータ利用条件、弾性データの公式取得経路 |
| OQMD | 確認した OPTIMADE 応答は構造。対象物性の取得は確認できず、当該経路では不採用を保持 | 値を返す公式エンドポイントとその条件 |
| JARVIS | 調査した API パスは 404。接続不能や値の不存在とはしない。新規取得は保留 | 正式な配布経路、対象データセット・版・ライセンス |
| メーカー PDF | 調査した範囲で自動取得の明示許諾を確認できず。JX 金属の著作権表示を保持。持ち込み抽出はフォーマット対応と資料ごとの権利を別判定 | 許諾済み資料ごとの取り込み・保存・抽出データ利用条件。サイト単位の自動許可に展開しない |
| MatWeb | 調査時の robots に基づく自動取得制限を維持。汎用 URL・別経路で迂回しない | 明示的な提供契約や公式に提示された許可経路がある場合のみ見直す |

追加候補は **Mendeleev**（元素データと出典・版・ライセンス）、**公開論文の付属データセット**（DOI、版、表・データ単位の権利）、**公開 CAE 材料ライブラリ**（ソフトウェアと材料データの別ライセンス、用途・グレード）、**公的材料データリポジトリ**（個別データセット権利・メタデータ・取得方法）。いずれも未調査の採用候補であり、名称だけで URL・収録・許諾を補わない。

## 3.1 GUI のローカル記録（実装済みの暫定手段）

`matkit gui` の「収集元」画面は、URL・API・PDF・Excel などの候補を
`<store>/sources.local.json` に記録できる。これは §1 の `observations` /
`decisions` の代替ではなく、**調査の下書き**として扱う。

- `status` は `candidate` / `deferred` / `rejected` のみで、`adopted` を持たない。
- `fetch_enabled` は常に false。CLI の `get_source()` はローカル記録を参照しない。
- 規約・権利・到達性の観測、判定の根拠は Registry（同梱 `sources.json`）側にのみ書く。

## 4. 移行計画

1. 新しい Registry の型・版・読み取り機能を追加し、現行カタログと ID を維持する。旧 `status` / `decision` / メモを欠落させず履歴として取り込む。調査メモの構造化は根拠を確認できたものから行い、時刻・組織・権利などを補作しない。
2. 旧 CLI に `status` と `decision` の互換ビューを残す（旧 `status` は現行の取得ゲート向けで、到達性や権利を表すものではない）。新 CLI で独立軸と履歴を公開する。旧 `adopted` から権利欄の一括許可は生成しない。
3. 新しい取得経路への適用後、既存経路について現行の制約を保ちながら段階的にポリシー評価へ切り替える。許可済み Wikipedia/NIST の回帰と既知ブロックの拒否を同時にテストする。変更が必要なら利用者向けの移行手順を先に示す。
