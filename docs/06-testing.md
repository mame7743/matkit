# 06 テスト戦略

## 1. 原則

1. **テストはネットワークを使わない。** 原本は `tests/fixtures/raw/` のスナップショットを使う。
2. **原本の同一性を検証する。** 展開したバイト列の sha256 が記録値と違えば失敗させる
   （原本が差し替わったことに気づくため）。
3. **外部ツールは実物を使う。** `unit` は本物を呼ぶ。無ければ `pytest.skip`（隠さない）。
4. **決定的であること。** 同じ入力から同じ出力になることをテストで確かめる。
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
skip される。それ以外は動く。

## 3. 層と対応ファイル

| 層 | 対象 | ファイル |
| --- | --- | --- |
| --- | --- | --- |
| 表記の解釈 | `normalize_notation` / `split_quantity` / `extract_parentheticals` | `test_quantity.py` |
| 抽出（実データ） | Wikipedia の保存済み HTML → 9 物性 + 未対応行 | `test_extract_wikipedia.py` |
| 抽出（表） | CSV / HTML テーブル | `test_tabular.py` |
| 抽出（相関式） | NIST の係数・単位・スケール・式の帰属 | `test_extract_nist.py` |
| 評価 | 相関式の計算、物理的な妥当性、範囲外、未対応形式 | `test_correlate.py` |
| 出典間の一致 | Wikipedia（実測）と NIST（曲線）の差が適合誤差内か | `test_cross_source.py` |
| 正規化 | `unit` 経由の変換、変換前後の保持、`--to-unit`、次元不一致 | `test_pipeline.py` |
| 検証 | 全 error / warning コード | `test_validate.py` |
| ストア | 内容アドレス、ハッシュ検証、前方一致、改変検出 | `test_store.py` |
| 収集元 | カタログ、robots 判定、ライセンス上書き、オフライン | `test_sources.py` |
| CLI | 終了コード、JSON エンベロープ、stdin、`--offline` | `test_cli.py` |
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
- **独立 2 出典の差が資料の適合誤差に収まる**こと（`test_cross_source.py`）。
  平均は作らず、差と誤差の関係だけを見る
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
