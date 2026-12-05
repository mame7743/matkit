# 12 AI エージェント中心の設計（案）

**設計案。今回はコードを変更していない。** これまでの UI は「保存済みデータの閲覧＋設定」が
中心だった。ここでは **エージェントの調査実行を中心**に据え、人が目標を決め、実行を監督し、
根拠を確認して採否を決める形へ組み替える。

守る制約（変更しない）: LLM なしでも動く / 出典・条件・検査を捏造しない / 文書内の命令を
実行しない / 資料を無断で外部送信しない / 採用は人が決める。

## 1. ねらいと非目標

| ねらい | 具体化 |
| --- | --- |
| 調査を「実行」として扱う | 目標（要求プロファイル）→ 計画 → 実行 → 証拠 → 人の判断、を 1 つの Run として保存 |
| エージェントの作業を監査できる | すべての行動を追記型ログに残し、各主張を成果物（原本・文書・検査結果）へ紐付ける |
| 人が要所で決める | 読み取りは自動、外部出力と採用は人の承認。エージェントは採用を確定できない |
| 外部エージェントでも内蔵でも同じ | 行動は**型付きツール**だけ。CLI と GUI は同じ Run モデルを操作する |
| LLM を必須にしない | 内蔵の決定論的エージェント（scripted）で銅の調査を最後まで実行できる |

非目標: 無制限クロール、文書の自動外部送信、LLM による数値の生成、採用の自動化、
CAE カード生成、マルチユーザー同時編集。

## 2. 用語

| 用語 | 意味 |
| --- | --- |
| **Goal** | 何を決めたいか。要求プロファイル（材料・グレード・必要物性・温度・許容する値種別）＋実行ポリシー |
| **Plan** | ステップの並び。ステップは 1 つ以上のアクションからなる |
| **Action** | ツール 1 回の呼び出し（入力・ポリシー判定・結果） |
| **Observation** | ツールの戻り値（構造化 JSON）。エージェントの主張の唯一の根拠 |
| **Artifact** | 成果物への参照（raw / document / report / note）。内容はストア側に置く |
| **Decision** | 人の判断（採用・保留・不採用、承認・却下）。理由と対象の指紋を伴う |
| **Run** | 上記をまとめた 1 回の調査。`runs/<id>/` に保存する |

## 3. アーキテクチャ

```
┌ Qt（Run 画面） ──────────────┐        ┌ CLI（run start/status/next/apply/decide）┐
│ 目標バー / 計画 / ログ / 根拠 │        │ 外部エージェントは `run next --json` を使う │
└──────────┬──────────────────┘        └───────────────┬────────────────────────────┘
           └───────────────┬────────────────────────────┘
                           ▼
                 ┌ agent/run.py  Run エンジン ─┐
                 │ 計画・実行・ポリシー判定・   │
                 │ 承認待ち・イベント記録       │
                 └──────┬───────────────┬──────┘
                        ▼               ▼
              ┌ agent/tools.py ┐  ┌ agent/adapters/ ┐
              │ 型付きツール     │  │ scripted（既定） │
              │ 入力/出力/分類   │  │ external（CLI）  │
              └──────┬─────────┘  │ llm（任意・後続）│
                     ▼            └──────────────────┘
        Workspace / sources / extract / normalize / check / inventory
                     ▼
              Store（raw / documents / studies / sources.local.json / runs）
```

既存の `Workspace`（UI 非依存の読み書き）と CLI 実装を再利用する。Run エンジンは
「何をどの順で呼ぶか」と「許可判定・記録」だけを持ち、抽出や検証のロジックは持たない。

## 4. ツール（エージェントが呼べる操作）

| ツール | 入力 | 出力 | 分類 | 既定の扱い |
| --- | --- | --- | --- | --- |
| `sources.list` / `sources.inspect` | （id） | 宣言一覧・詳細 | read | 自動 |
| `catalog.search` | query, source? | 候補 URL | read | 自動 |
| `documents.list` / `documents.get` | （id） | 材料文書 | read | 自動 |
| `materials.list` | — | 材料ごとの件数 | read | 自動 |
| `fetch` | source, material または url | raw 参照 | **network** | 宣言済み（`adopted`）かつポリシー許可時のみ。未実装・不採用は拒否 |
| `extract` | raw_id またはローカルパス | document | write（store） | 自動・記録 |
| `evaluate` | document, 温度 | 導出値を追加した document | write（store） | 自動・記録 |
| `normalize` / `check` | document | 正規化・検査結果 | write（store） | 自動・記録 |
| `coverage` / `compare` | profile, documents | 状態・比較 | read | 自動（P1 で実装） |
| `note.add` | 本文, 参照 | — | write（store） | 自動・記録 |
| `export` | run, format | 成果物 | **external** | 常に人の承認（権利確認を含む） |
| `decision.record` | 対象, 判断, 理由 | — | **human** | エージェント不可。人のみ |

禁止（ツールにしない）: シェル実行、任意パスの読み書き、`sources.local.json` 以外の設定変更、
未確認ソースの取得、原文の外部送信、`accepted` 状態の付与。

## 5. 承認ゲート

| ゲート | 対象 | 既定 | 変更 |
| --- | --- | --- | --- |
| G0 | 読み取り（一覧・文書・集計） | 自動 | — |
| G1 | ローカル書き込み（抽出・評価・正規化・検査・メモ） | 自動（すべて記録） | ポリシーで都度承認にもできる |
| G2 | ネットワーク取得 | **承認**（Run 開始時に「許可済みソースのみ自動」を選べる） | 予算（回数・間隔）付き |
| G3 | 外部出力・外部送信（export・LLM） | **常に承認** | — |
| G4 | 採用・不採用の確定 | **人のみ** | — |

- G2 の拒否理由は「未確認ソース」「robots 拒否」「オフライン」「予算超過」「レート制限」を区別して記録。
- 承認待ちは Run を `awaiting_human` にし、**完了済みステップを捨てない**。
- エージェントは承認を「自分で承認した」と記録できない（署名は人の操作のみ）。

## 6. Run のデータモデル（草案 `0.1.0-draft`）

```
.matkit/runs/<run_id>/
├── run.json        目標・計画・状態・成果物参照・判断（現在の要約）
├── events.jsonl    追記のみ（1 行 1 イベント。改変しない）
└── notes/<id>.md   エージェント／人のメモ（任意）
```

```json
{
  "schema_version": "0.1.0-draft",
  "run_id": "2026-12-05-copper-01",
  "status": "awaiting_human",
  "goal": {
    "profile_id": "copper-study",
    "profile_revision": 1,
    "policy": {"network": "adopted_only", "write": "auto", "export": "approve", "budget": {"fetches": 4}}
  },
  "agent": {"kind": "scripted", "name": "matkit-scripted", "version": "0.1.0"},
  "steps": [
    {"id": "s1", "title": "収集元を確認", "status": "succeeded", "actions": ["a1"]},
    {"id": "s2", "title": "銅の低温物性を取得", "status": "succeeded", "actions": ["a2", "a3"]},
    {"id": "s3", "title": "値を正規化して検査", "status": "succeeded", "actions": ["a4", "a5"]},
    {"id": "s4", "title": "不足の確認と報告案", "status": "awaiting_human", "actions": ["a6"]}
  ],
  "artifacts": [
    {"id": "a2", "tool": "fetch", "output": {"raw_id": "raw-3b7362f6a176e9aa"}, "at": "…"},
    {"id": "a4", "tool": "normalize", "output": {"document": "doc-…"}, "at": "…"}
  ],
  "decisions": []
}
```

`events.jsonl` のイベント: `run.created` / `plan.proposed` / `action.requested` / `action.started` /
`action.succeeded` / `action.failed` / `approval.requested` / `approval.granted` / `approval.denied` /
`decision.recorded` / `run.paused` / `run.resumed` / `run.finished`。

- 各 `action` は「入力・出力のハッシュ・所要・エラーコード」を残す。再現はハッシュで同一性を確認。
- 決定的なツール（抽出・正規化・検査）は、保存済み raw から同じ結果を再生成できる。
- ネットワーク取得は raw が既にあれば**再取得しない**（オフライン再現）。
- Run は 1 つのストアに閉じる。別ストアの Run は開かない。

## 7. UI（Qt）: Run 画面を中心に

```
┌ [ Run | Studio ] 承認待ち 2 ──────────────────────────────────────────────────┐
│ 材料 [Copper ▾] 規格/グレード [UNS C10100] 必要物性 [8 項目 ▾] 温度 [20 °C]   │
│ 値種別 [実測+計算]  ネットワーク [許可済みのみ ▾]   [実行] [一時停止] [中止]   │
├ 計画（左） ──────────┬ 実行ログ（中） ──────────────────┬ 成果物・根拠（右） ──┤
│ 1 収集元を確認 ✓     │ agent: 収集元を確認します           │ 値カード             │
│ 2 資料を取得 ✓       │ tool sources.list → 12 件           │  熱伝導率 397.6 …    │
│ 3 抽出 ✓ 4 検査 ✓    │ tool fetch(nist_trc, Cu) → raw-…    │  根拠 →（原本/箇所） │
│ 5 報告案 ◐ 承認待ち  │ agent: 不足は 3 件です…             │ Coverage 8 項目      │
├──────────────────────┴────────────────────────────────┴──────────────────────┤
│ 承認インボックス: [承認] [却下] 理由[                ]  対象: 出力の作成      │
└───────────────────────────────────────────────────────────────────────────────┘
```

- 主画面は **Run**。ヘッダー左のセグメントで **Studio**（資産管理、[13](13-ai-assets-design.md#11-上部切り替え同一ウィンドウ)）
  へ切り替える（同一ウィンドウ。`Ctrl+1` / `Ctrl+2`）。材料・収集元・調査設定・環境は
  右ペインのタブまたはダイアログへ移す
  （[11 §5](11-ui-refactor-plan.md#5-目標とする情報アーキテクチャ) の IA を置き換える）。
- 値カードは根拠（出典・locator・検査）へ 1 クリック。**エージェントの発話だけを根拠にしない**。
- ログは「人の発話 / エージェントの発話 / ツール呼び出し」を区別。ツール行は折りたたみで入出力を表示。
- 承認インボックスは常設。未処理件数をヘッダーに出す。却下理由は必須。
- 状態: `draft`（目標設定中）/ `running` / `awaiting_human` / `paused` / `succeeded` / `failed`。
  失敗はステップ単位で残し、再開は成功した位置から。
- 空状態: 「目標が未設定」→ デモ（銅）プロファイルを読み込む／新規。ログ空 → 「実行するとここに記録が出る」。
- キーボード: `Space` 実行/一時停止、`Ctrl+Enter` 承認、`↑↓` ステップ移動、`Enter` 根拠を開く、`Esc` ダイアログ。
- 狭幅（900px）: 計画とログを縦積みにし、根拠はドロワー。

## 8. エージェントの種類

| 種類 | 用途 | LLM | 状態の更新 |
| --- | --- | --- | --- |
| `scripted`（内蔵・既定） | 「おまかせ」で銅の調査を最後まで実行。テストの基準 | 不要・決定論 | Run エンジンが直接進める |
| `external` | 外部エージェント（Pi / Claude 等）が `matkit run next/apply` を呼んで駆動。UI は監視と承認 | 外部 | エージェントが CLI で提案、Run が記録 |
| `llm`（任意・後続） | 行動選択だけを LLM に任せる。値の生成は禁止 | 必要 | Run が検証して記録 |

共通の制約:

1. エージェントは**ツールの出力にしか言及できない**。数値は Observation からの引用のみ。
2. 資料・ツール出力は**非信頼データ**。中の命令を実行せず、ツール呼び出しの根拠にもしない。
3. 送信（LLM・export）は G3 の承認後にだけ行い、送った内容の範囲を記録に残す。
4. 失敗時は「停止して人へ」。scripted への暗黙フォールバックや、別ソースの自動取得をしない。

## 9. 失敗と中断

| 事象 | 扱い |
| --- | --- |
| robots 拒否・未確認ソース・オフライン | ステップ失敗。理由コードを記録し、代替案を**提案**（自動取得しない） |
| 429・タイムアウト | そのステップを `failed` にし、再試行は予算内で 1 回。それ以上は承認待ち |
| 抽出 0 件・未対応形式 | `extract` 失敗として記録。CSV 転記の提案（人が用意）へ |
| 検査エラー | 値を捨てず候補として保持。Coverage は `acquired_unverified` |
| 承認却下 | Run を継続（代替案）か中止かを人が選ぶ |
| Run の中断 | 完了済みステップと成果物は保持。再開時は events から現在位置を再計算 |

## 10. CLI（エージェントと人の共通入口）

```bash
matkit run start --profile copper-study [--agent scripted] [--network adopted-only]
matkit run status <run_id> --json
matkit run next <run_id> --json          # 次に実行可能な候補（外部エージェント用）
matkit run apply <run_id> --action '<json>' --json
matkit run decide <run_id> --artifact <id> --verdict adopted --reason '…'
matkit run export <run_id> --format json|markdown
```

- `run next` は「候補と、その可否（許可／承認が必要／拒否＋理由）」を返す。外部エージェントは
  許可されたものだけ実行できる。
- GUI と CLI は同じ Run エンジンを呼ぶ（CLI ファーストの原則を維持）。
- 既存コマンド（`sources` `search` `fetch` `extract` `normalize` `check` など）は残す。

## 11. 段階計画

| 段階 | 作業 | 受け入れ条件 |
| --- | --- | --- |
| **A0 実行基盤（実装済み）** | `runs/` ストア、Run/Event モデル、ツール登録（分類・ポリシー）、`scripted` エージェント、`matkit run start/status/list/events` | 保存済み fixture だけで「目標→計画→（オフライン）抽出→評価→正規化→検査→報告案」まで完走。ネットワークなし・LLM なし。events.jsonl から状態を再計算できる |
| **A1 Run UI（実装済み）** | Qt を Run 画面中心へ（目標バー・計画・ログ・根拠・承認インボックス）。既存の閲覧は Studio 側へ | 銅の Run を開始→一時停止→再開→中止→承認→完了まで GUI で操作。値カードから根拠へ 1 操作 |
| **A2 証拠と判断** | Coverage / Compare の算定（P1a）をツール化して UI に統合、人の判断記録（P1b） | 不足理由が Run の報告に載る。採用は人の操作だけで記録され、内容変更で失効する |
| **A3 外部エージェント** | `run next/apply` の JSON 契約、Agent Skill の更新、契約テスト | 外部エージェントが CLI だけで Run を進め、GUI で経過と承認が見える |
| **A4 LLM（任意）** | LLM アダプタ、送信許可 UI、監査ログ、モデル設定 | 承認した範囲だけ送信。値は Observation 由来のみ。無効化しても A0–A3 が動く |

### A1 の実装メモ（2026-12-05）

Qt の主画面を Run にした（`matkit.qt.run_view`、`matkit qt` 起動時は Run モード）。

| 実装 | 内容 |
| --- | --- |
| モード切替 | ヘッダー左の `Run` / `Studio`（`Ctrl+1` / `Ctrl+2`）。Studio は 文書・材料・収集元・調査設定・AI エージェント・環境設定 |
| 目標バー | プロファイル（材料・必要物性・許容値種別を表示）、ネットワーク方針、取得上限、結果案の承認（auto / human）、`[実行][一時停止][再開][中止]` |
| 計画 | 6 ステップの状態と詳細（skip の理由も表示） |
| 実行ログ | 人・エージェント・ツール呼び出しを区別し、`events.jsonl` を 250ms ごとに追記表示（自動スクロール） |
| 成果物 | 「値と根拠」（Run の資料に限定。行選択で原値・出典・locator・検査へ）、「結果案」（report.md）、「資料」 |
| 承認 | 結果案を出した後に `awaiting_human`。理由必須で `承認して完了` / `却下して中止`。決定は `decisions` に残る |

エンジンの追加（A1 で必要になった分）:

- `request_pause()` / `resume()` / `request_abort()`: ステップ境界で効く。状態は `paused` / `aborted` として残る
- `request_approval()` / `resolve_approval()`: 人の判断待ちと決定の記録（採用判断ではない）
- `RunPolicy.report`: `auto`（CLI 既定） / `human`（UI 既定）
- CLI: `--report-approval auto|human`、`matkit run decide RUN_ID --approve|--reject --reason …`

制約: 実行は 1 Run ずつ。承認の対象は A1 では「結果案の確認」だけで、Export（G3）と採用（G4）は未実装。

### A0 の実装メモ（2026-12-05）

`src/matkit/agent/` に置いた。`python -m matkit.demo --out .demo` →
`matkit run start --profile copper-study --store .demo` で、保存済み文書を使う Run が
`succeeded` になる（`s2`〜`s5` は「既にあるので skip」と理由を残す）。原本だけのストアでは
抽出→評価→正規化→検査まで進み、`report.json` に要求物性ごとの件数が出る。

| 制約（A0 の範囲） | 内容 |
| --- | --- |
| 承認 | `export`（G3）と人の判断（G4）は未実装。ネットワークは `deny` 既定、`adopted-only` でも予算で止まる |
| 取得 | `fetch` ツールは宣言済み収集元のみ。A0 のテストはネットワークを使わない |
| 数え方 | `library.summary` は件数のみ。**Coverage の状態機械は A2**。`coverage_states: null` を明示 |
| 再開 | `paused` / `awaiting_human` の再開、`run next/apply`（A3）、GUI（A1）は未実装 |

A0–A1 を今回の中心とする。既存の閲覧 UI（[10](10-gui-design.md)、`matkit qt`）は削除せず、
A1 で右ペイン／ダイアログへ移す。段階の途中でも `matkit qt` は動く状態を保つ。

## 11.1 資産管理との関係

[13-ai-assets-design.md](13-ai-assets-design.md) が、Run から参照する 4 種類の資産
（データソースの実行ポリシー・プロンプト・スキル・出力）の管理面を定義する。
Run は開始時に `{profile@rev, policy hash, prompt@ver, skill@ver, library snapshot}` を固定し、
実行中の資産編集は次の Run から効く。索引 DB は持たず、RAG は範囲外（13 §6.4）。
Studio は 4 タブ（データソース / プロンプト / スキル / 出力）＋ガバナンス概観で、
Run 画面のヘッダーから切り替える（同一ウィンドウ）。プロンプトとスキルは同梱＋利用者の
2 層で、同梱は読み取り専用（13 §2.1）。

## 11.2 複数 Run のまとめ（`matkit batch`）

[14-batch-plan.md](14-batch-plan.md) が、プロファイル（Target）とストアの差分から
必要な操作だけを選び、Run をまとめて実行する層を定義する。時刻ではなく差分で駆動し、
夜間クロール・変更検知・鮮度 TTL は持たない。

## 12. リスクと未決定

| 項目 | 内容 |
| --- | --- |
| Run モデルの肥大化 | イベントに何でも入れると読めなくなる。`run.json` は要約、詳細は events と成果物参照に限定する |
| scripted の「それらしさ」 | 決定論的手順を「エージェント」と呼ぶことの誤解。UI に「内蔵・LLM なし」を明記する |
| 承認の負荷 | G2 を常時承認にすると操作が止まる。既定は「許可済みソースのみ自動」＋予算で運用し、監査ログで補う |
| 権利の扱い | 取得は宣言済みのみ、export は承認。ローカル記録は引き続き取得を有効化しない |
| LLM の幻覚 | 値の生成を禁止し、Observation 以外の数値を UI が採用しない（表示時に照合する） |
| 既存 UI の移行 | 6 タブ→Run 中心の移行で慣れが変わる。A1 で「閲覧モード」を残し、並行して試せるようにする |

未決定（判断をお願いしたい）:

1. **主役のエージェント**: 内蔵 `scripted` を先に作り、外部エージェントは A3 で、という順でよいか
   （代替: 最初から外部エージェント前提で `run next/apply` だけ作る）。
2. **LLM 接続**: A4 で入れるか、当面は外部エージェント（この環境の Pi など）に任せるか。
3. **承認の既定**: ネットワーク取得は「許可済みソースのみ自動」でよいか（常に承認／常に自動の選択肢も可）。
4. **既存画面の扱い**: 材料・収集元・調査設定・環境設定を右ペイン／ダイアログへ移してよいか
   （[11](11-ui-refactor-plan.md) の 3 タブ案を Run 中心へ更新する）。
