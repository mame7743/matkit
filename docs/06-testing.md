# 06 テスト戦略

## 1. 原則

1. **テストはネットワークを使わない。** 原本は `tests/fixtures/raw/` のスナップショットを使う。
2. **原本の同一性を検証する。** 展開したバイト列の sha256 が記録値と違えば失敗させる
   （原本が差し替わったことに気づくため）。
3. **外部ツールは実物を使う。** `unit` は本物を呼ぶ。無ければ `pytest.skip`（隠さない）。
4. **決定的であること。** 同じ入力・設定で値、来歴、判定が一致することを確かめる。時刻は固定するか、比較から明示的に分離する。
5. **失敗系を書く。** 次元不一致・未対応形式・robots 拒否・オフライン・
   未正規化など、エラーコードまで固定する。

## 2. 実行

```bash
uv run pytest                 # 全テスト（ネットワーク不要）
uv run pytest -q -k cli       # CLI だけ
uv run ruff check src tests   # Lint
uv run ruff format --check src tests
```

`unit` が PATH に無い環境では、`unit` を使うテスト（`tests/test_pipeline.py`）だけ
skip される。`PySide6` を入れていない環境では Qt のテスト（`tests/test_qt.py`）が skip
される（`QT_QPA_PLATFORM=offscreen` で画面なし実行）。

## 3. 層と対応ファイル

| 層 | 対象 | ファイル |
| --- | --- | --- |
| --- | --- | --- |
| 表記の解釈 | `normalize_notation` / `split_quantity` / `extract_parentheticals` | `test_quantity.py` |
| 抽出（実データ） | Wikipedia の保存済み HTML → 9 物性 + 未対応行 | `test_extract_wikipedia.py` |
| 抽出（表） | CSV / HTML テーブル | `test_tabular.py` |
| 抽出（相関式） | NIST の係数・単位・スケール・式の帰属 | `test_extract_nist.py` |
| 評価 | 相関式の計算、物理的な妥当性、範囲外、未対応形式 | `test_correlate.py` |
| 出典間の数値確認 | Wikipedia の掲載値と NIST の曲線評価の差の簡易テスト。条件や一次出典の同等性を保証しない | `test_cross_source.py` |
| 正規化 | `unit` 経由の変換、変換前後の保持、`--to-unit`、次元不一致 | `test_pipeline.py` |
| 検証 | 全 error / warning コード | `test_validate.py` |
| ストア | 内容アドレス、ハッシュ検証、前方一致、改変検出 | `test_store.py` |
| 収集元 | カタログ、robots 判定、ライセンス上書き、オフライン | `test_sources.py` |
| CLI | 終了コード、JSON エンベロープ、stdin、`--offline` | `test_cli.py` |
| GUI（共通層） | 文書・材料・収集元・プロファイルの読み書き、型付きエラー、版衝突 | `test_workspace.py` |
| GUI（Web） | トークン・Host・Origin、文書の無改変表示、プロファイルの版衝突、パス逸脱 | `test_gui.py` |
| GUI（Qt） | offscreen でタブ・件数・材料フィルタ・必要物性の入力を確認（PySide6 無しは skip） | `test_qt.py` |
| デモデータ | 保存済み原本から 3 文書 + プロファイルを作り、GUI から一覧できる | `test_demo.py` |
| スキーマ | 同梱 JSON Schema とモデルの一致 | `test_schemas.py` |

## 4. フィクスチャ

```
tests/fixtures/raw/
├── README.md                             取得日時・URL・sha256・ライセンス
├── wikipedia_copper_2026-12-05.html.gz   実データ（gzip、195 KB）
├── nist_ohfc_copper_2026-12-05.html.gz   NIST 銅の曲線フィット表（実データ）
├── nist_304_stainless_2026-12-05.html.gz NIST 304 鋼（評価できない式を含む例）
├── copper_props.csv                      合成データ（CSV 抽出用）
└── copper_table.html                     合成データ（HTML テーブル抽出用）
```

`tests/conftest.py` の `wiki_raw` fixture が gzip を展開 → sha256 照合 →
ストアへ保存する。`fetch` は通らないので、ネットワークに一切触れない。

`tests/helpers.py` の `record_factory()` は検証テスト用の最小レコードを作る。
`UNIT_PROPERTY_TABLE` は `unit properties --json` の一部を固定した表で、
`unit` 無しでも `check` のロジックを試せるようにしてある。

## 5. 原本の更新手順

```bash
export MATKIT_STORE=/tmp/fresh
matkit fetch --source wikipedia --material Cu      # 新しい原本を取得
gzip -c /tmp/fresh/raw/raw-*.html > tests/fixtures/raw/wikipedia_copper_<日付>.html.gz
shasum -a 256 /tmp/fresh/raw/raw-*.html            # README と conftest の定数を更新
uv run pytest
```

抽出結果が変わったら、**差分をレビューしてから**期待値を更新する。
期待値を実出力に合わせるだけの更新はしない（原文の変化か、抽出器の退行かを区別する）。

## 6. カバレッジの方針

行カバレッジの数値目標は置かない。代わりに次の観点を必ずテストで押さえる。

- 単位・条件が取れない値を**推測で埋めていない**こと（`test_quantity.py`,
  `test_extract_wikipedia.py::test_unmapped_properties_are_kept_but_not_guessed`）
- 併記された別単位（°C/°F）を値に混ぜていないこと
- `unit` のエラーコードが検証結果まで伝わること
- 変換前の値が残っていること
- 同じ原本から同じ JSON が出ること（`test_extraction_is_deterministic`,
  `test_normalization_is_deterministic`）
- 終了コードが仕様どおりであること（`test_cli.py`）
- **評価値が物理的に妥当**であること（銅の熱伝導率が 20 K 付近でピーク、室温で
  392–401 W/(m*K)、比熱が Debye 型、RRR が大きいほど低温伝導率が高い）
- **異なる出典の数値差がテスト上の許容差に収まる**こと（`test_cross_source.py`）。
  許容差は必ずしも資料の適合誤差と一致しない。平均化や採用の根拠にしない
- 未対応の式（区分多項式）・解釈不能な単位では**評価しない**こと

## 6.1 原本がバイト安定でない場合

NIST のページは Cloudflare のチャレンジスクリプトにリクエスト毎の nonce が入るため、
再取得すると sha256 が変わる（`docs/05`）。フィクスチャは「ある 1 回の取得結果」であり、
テストはそのスナップショットのハッシュを固定して検証する。再取得して差し替えるときは
`tests/fixtures/raw/README.md` の sha256 とテストの定数を同時に更新する。

## 7. ネットワークを使う確認（手動）

CI には入れない。収集元の仕様変更を検出するときだけ手で実行する。

```bash
matkit fetch --source wikipedia --material Cu --json | jq '.data.raw | {url, http_status, sha256}'
```

robots.txt と利用条件が変わっていないかも確認する:

```bash
curl -s https://en.wikipedia.org/robots.txt | sed -n '/User-agent: \*/,/^#/p'
```

## 8. 改訂 MVP で追加するテスト（計画）

| 増分 | 正常系と主な失敗系 |
| --- | --- |
| Registry | 現行 JSON の観測・旧判定・ID を移行後も保持。HTTP 401/404/504・TCP timeout・robots 404 を資料取得成功や利用許可にしない。MatWeb 相当の取得禁止が汎用 URL やリダイレクト経由でも解除されない。読み取り・オフライン・拒否時は通信なし。HTTP はモック |
| Evidence | 同内容の原本を別権利・取得元で記録しても混同しない。保存不可の資料をストアに複製せず、再提示時にハッシュ不一致を拒否。旧文書は読み込め、未知の値種別は補わない。変換・マージで根拠を失わず、内容変更に対して検証・レビューが失効 |
| PDF / CSV | 再配布可能／合成の銅表でローカル取り込み、行・ページ・単位・条件が追跡可能。表の誤結合、欠けた単位、曖昧なヘッダー、スキャン・壊れた PDF は拒否／未抽出を報告。既存 HTML/CSV/NIST は回帰なし |
| Coverage / Compare | 8 項目と 5 状態を確認。同じ材料・条件・種別だけ比較し、範囲や以上を保つ。グレード不明、範囲外、導出値と実測値、条件なし、未評価の相関式を誤って充足扱いしない |
| Review / Export | `check` 済みでも根拠不一致なら未検証。人の記録なしに採用しない。JSON と Markdown で値・条件・出典・不足理由が対応し、許諾未確認の値・原文を出力しない |
| CLI / Operator | 旧 CLI・出力形式と終了コードの回帰、新 CLI の非対話・JSON の単一出力・stdin を検査。保存済みの銅の NIST またはローカル資料から、候補発見 → 照合・不足報告 → 出典付き出力を LLM なしで再現 |

視覚・操作の確認は [10-gui-design.md](10-gui-design.md#視覚チェックで見つかった欠陥の扱い) に
記録した（Chrome 1280/800/375px、キーボード操作、コントラスト）。見つかった欠陥は
再発防止のため可能な範囲でテストに落とす（例: 検証文言が日本語であること、
`Settings` の適用元表示、検査済み表示）。

LLM を追加する場合は外部 API をテストに必須とせず、模擬出力で根拠なしの値、不正な型、採用状態の偽装、資料や応答中の命令、送信許可なしの処理を確認する。
