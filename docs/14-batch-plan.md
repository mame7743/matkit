# 14 差分駆動バッチ（`matkit batch`）設計（案）

**B-0（plan）と B-1（ローカル実行）を実装済み**（`src/matkit/agent/batch.py`、`matkit batch`）。
B-2（取得）と B-3（Coverage 連携）は未実装。前提: 物性値は勝手に変わらない。変わるのは
**こちらの要件・実装・出典の提示**であり、バッチは時刻ではなく**差分**で駆動する
（[12](12-agent-first-design.md) の Run を複数まとめる層）。

夜間クロール、コンテンツの変更検知（ETag / 正規化ハッシュ）、鮮度 TTL は**作らない**。
要件の差分から必要な操作だけを選び、ローカルで済むなら取得しない。

## 1. 用語

| 用語 | 意味 |
| --- | --- |
| **Target** | 1 つの要求単位。材料・グレード・必要物性・条件・許容する値種別。実体は調査プロファイル（`studies/<id>/profile.json`） |
| **Need** | Target とストアの差分（値が無い、条件が不明、未評価…）。種類は §3 |
| **Action** | Need を埋める操作（`evaluate` / `extract` / `normalize` / `check` / `fetch` / handoff） |
| **Plan** | Target ごとの Need と Action の一覧（**実行前**に作る。実行はしない） |
| **Batch** | 複数 Target の Plan を順に実行し、ダイジェストを残す単位 |

## 2. 流れ

```
プロファイル（Target 群）
        │  1. plan（差分を出す。ネットワークも書き込みもしない）
        ▼
Need の一覧 ──→ Action の選択（ローカル優先。足りなければ fetch）
        │  2. run（Run を Target ごとに作り、Action を実行）
        ▼
runs/<run_id>/（Run の記録）＋ batches/<id>/digest.md（朝の確認用）
        │  3. 人はダイジェストと承認インボックスを見る
        ▼
不足理由の確認・採用（A2）・必要なら新しい資料の調査
```

- **plan と run を分ける**。plan は「何が足りないか」を出すだけで、副作用がない。
- run は Target ごとに既存の Run を作る（1 Run = 1 Target）。Batch はその入れ物。
- 冪等: 2 回目の plan は同じ差分、2 回目の run は「充足済み」で全 skip になる。

## 3. 差分（Need）の分類と判定時期

| Need | 意味 | 判定 | 実装時期 |
| --- | --- | --- | --- |
| `missing_value` | 要求物性の値が 1 件も無い | 件数（`library.summary`） | **B-0（済みの機能で可）** |
| `basis_mismatch` | 要求は実測のみだが計算値しか無い | 値種別の内訳 | **B-0** |
| `unevaluated` | 相関式があるのに要求温度で未評価 | 係数と `derivation` の有無 | **B-0** |
| `unnormalized` | `unit` による正規化が未実施 | `normalized` の有無 | **B-0** |
| `unchecked` | 検査が未実施、または文書が更新済み | `report` の有無と `updated_at` | **B-0** |
| `condition_unknown` | 温度・グレード・状態が原文に無い/不一致 | 条件の突き合わせ | B-3（A2 の Coverage） |
| `no_source` | カタログにリンクが無い | カタログ | **B-0**（人へ handoff） |
| `source_revision` | 出典が改訂された（規格の新版など） | 人が指定 | 将来（手動フラグ） |

差分は**充足（satisfied）を偽らない**。判定できないものは `unknown` として出し、
「適合している」とは書かない（Coverage が入るまで、状態機械は持たない）。

## 4. Need → Action

| Need | 第一の操作 | だめなとき | ネットワーク |
| --- | --- | --- | --- |
| `unevaluated` | `evaluate`（要求温度） | 式が未対応 → handoff | 不要 |
| `missing_value`（原本あり） | `extract` → `evaluate` | 抽出 0 件 → handoff | 不要 |
| `missing_value`（原本なし・リンクあり） | `fetch` → `extract` | 宣言外・予算超過 → 記録して skip | **必要**（adopted + 予算） |
| `missing_value`（リンクなし） | — | handoff（人が出典を探す） | 不要 |
| `basis_mismatch` | 取得では解決しない → handoff（実測の資料探し） | — | 不要 |
| `unnormalized` | `normalize` | `unit` 不在 → 失敗 | 不要 |
| `unchecked` | `check` | — | 不要 |
| `condition_unknown` | 何もしない（報告のみ） | 条件を確認できる資料探し | 不要 |

**ローカル優先**の順序を固定する: `evaluate`（保存済み係数）→ `extract`（保存済み原本）
→ `normalize` → `check` → それでも足りない場合だけ `fetch`。

## 5. Batch の入力と出力

### 入力

Target は**プロファイル**を使う（新しいファイル形式を作らない）。

```bash
# 全プロファイルを対象に差分だけ出す
matkit batch plan --store .demo --json

# 対象を絞る（プロファイル指定・物性指定）
matkit batch plan --profile copper-study --property thermal_conductivity --json

# 差分を実行する（ネットワークは方針と予算の範囲だけ）
matkit batch run --store .demo --network adopted-only --budget-fetches 2
```

将来（B-1 以降）は set ファイルで複数 Target をまとめる余地を残すが、当面は
`studies/*/profile.json` を Target の唯一の定義とする（二重管理を避ける）。

### 出力

```
.matkit/batches/<batch_id>/
├── batch.json      対象・ポリシー・集計（状態は events から再計算できる）
├── plan.json       Target ごとの Need と Action（実行前の内容を保存）
├── digest.md       朝の確認用（充足・不足・実行結果・次に必要な人の作業）
└── events.jsonl    追記のみ（plan.created / action.* / run.linked / batch.finished）
```

Run 本体は従来どおり `runs/<run_id>/`。`batch.json` に Run ID を並べる。

### ダイジェスト（例）

```markdown
# バッチ 2026-12-05 02:00（copper-study）

## 結論
- 充足: 密度・比熱 / 不足: ヤング率（実測なし）・線膨張（条件不明）
- 実行: evaluate 14 件、normalize 1 件、check 1 件 / 取得: 0 件
- 人の作業: 実測のヤング率（C10100）を探す。線膨張の試験温度を確認する

## Target ごと
| profile | need | action | 結果 | ネットワーク |
| --- | --- | --- | --- | --- |
| copper-study | unevaluated ×2 温度 | evaluate | 14 値 | なし |
| copper-study | basis_mismatch（ヤング率） | handoff | 実測が無い | なし |
```

## 6. 実行規則

| 規則 | 内容 |
| --- | --- |
| 直列 | Run は 1 つずつ。ストア単位のロック（`.batch.lock`）で二重起動を防ぐ |
| 予算は Batch 全体 | `--budget-fetches` は**バッチ全体**の上限。Run ごとの上限は持たない（複数 Target で膨らまないように） |
| 収集元ごとの上限 | `--budget-per-source N`（既定 2）。同じソースを何度も叩かない |
| 失敗は隔離 | `failed` の Target があっても次へ進む。`--stop-on-error` で中断 |
| 承認しない | 結果案は `human`（既定）で `awaiting_human`。朝に人が確認。Batch は採用も承認もしない |
| 取得しない既定 | `--network deny` が既定。`adopted-only` でも宣言済み・予算内・間隔遵守のみ |
| 差分の再計算 | 各 Run の後に Need を再計算し、解消したかを記録（「extract したのに値が無い」を検出） |

## 7. CLI と終了コード

```
matkit batch plan [--profile ID]... [--property KEY]... [--json]
matkit batch run  [--profile ID]... [--property KEY]... [--network deny|adopted-only]
                  [--budget-fetches N] [--budget-per-source N] [--report-approval auto|human]
                  [--stop-on-error] [--json]
matkit batch list [--json]
matkit batch status BATCH_ID [--json]
matkit batch digest BATCH_ID        # markdown を標準出力へ
```

| code | 意味 |
| --- | --- |
| 0 | plan: 差分を出した / run: 全 Target が完了または承認待ち |
| 1 | 一部 Target が失敗（`--stop-on-error` は即中断） |
| 2 | 引数の誤り |
| 3 | 入力の誤り（プロファイルが無い、ストアが壊れている） |
| 4 | ネットワーク方針・予算で拒否（Run は `denied` として記録） |
| 5 | 抽出の失敗が全 Target で発生 |
| 6 | `unit` の問題 |

## 8. 権限（Batch が超えない線）

- `fetch` は宣言済み（`adopted`）かつ予算内のみ。**Batch は新しい収集元を採用しない**。
- `sources.local.json` の候補は取得対象にならない（従来どおり）。
- Export と採用は Batch では行わない（G3・G4 は人の操作）。
- plan は**読み取りだけ**（取得も書き込みもしない）。`plan` を実行しただけでストアが
  変わったら不具合。

## 9. 段階計画

| 段階 | 作業 | 受け入れ条件 |
| --- | --- | --- |
| **B-0 plan（実装済み）** | プロファイル × ストアから Need を出し、Action を選ぶ（実行しない）。`batch plan --json` | plan の前後でストアのハッシュが変わらない（テストで固定）。デモでは銅=差分なし、304=人が作業（式が未対応） |
| **B-1 run（ローカル・実装済み）** | plan を実行（evaluate / extract / normalize / check）。Run を作り、ダイジェストを書く | 原本だけのストアで「抽出→評価→正規化→検査→報告案」が 1 コマンドで完走し、直後の plan が差分ゼロ。2 回目は全 skip |
| **B-2 取得** | `fetch` を Action に載せる（adopted + 予算 + 収集元ごと上限 + 間隔）。同じ Run 内で extract まで | 予算超過・宣言外は `denied` で記録し、取得しないことをテストで固定 |
| **B-3 Coverage 連携**（入力側は `matkit coverage` で v1 実装済み。plan からは未接続） | `condition_unknown` などの判定と、`missing/candidate/verified/accepted` の状態（[09](09-coverage.md)、A2 と同時） | 「充足」と言える条件が明示され、条件不明を充足に数えない |

B-0/B-1 は LLM もネットワークも使わない。B-2 は `adopted` のソースだけ。

## 10. 非目標

- 夜間の定期クロール、コンテンツ変更検知（ETag・正規化ハッシュ）、鮮度 TTL
- 新しい収集元・URL の自動発見、自動採用、Export
- 物性値の自動補完（不足は不足として報告）
- 複数プロセスの同時実行（当面は 1 プロセス + ストアロック）

## 10.1 実装メモ（B-0 / B-1）

- `matkit batch plan` は**読み取りだけ**。差分は `missing_value` / `basis_mismatch` /
  `unevaluated` / `unnormalized` / `unchecked` / `no_source` を判定する（`condition_unknown` は A2）。
- `matkit batch run` は Target ごとに Run を作り、`evaluate → extract → normalize → check` の
  うち**差分に必要なものだけ**を実行する。1 回の plan では見えない差分（抽出したら評価が
  必要、など）は、実行後に差分を計算し直して同じ Run で続ける（最大 3 ラウンド）。
- 評価できない式（区分多項式）は「評価」ではなく **handoff**（人が確認）。実測のみの要求に
  計算値しか無い場合も handoff（取得では解決しない）。
- 成功・失敗は Target 単位。`--stop-on-error` で中断。`report-approval human` で朝の確認待ち。
- 保存: `batches/<id>/{batch.json, plan.json, digest.md}`。Run 本体は従来どおり `runs/`。
- ネットワーク: plan は使わない。run は `--network deny` が既定で、deny のとき `fetch` は
  `skipped` として記録する（取得しない）。

## 11. 未決定

1. **Target の定義**: 当面プロファイルに寄せる（推奨）。将来 `sets/*.json` で
   材料 × 物性を一括指定したくなったら、プロファイル生成コマンドとして足すか。
2. **ダイジェストの粒度**: 全文を Run ごとに載せるか、差分サマリだけにするか（推奨: サマリ＋Run へのリンク）。
3. **`basis_mismatch` の扱い**: 「実測が無い」を `missing_value` と別に数えるか（推奨: 別。理由が違う）。
4. **失敗時の再試行**: 同じ Batch 内で 1 回だけ再試行するか、次回の Batch に任せるか（推奨: 次回）。
