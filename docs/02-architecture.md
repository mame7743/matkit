# 02 アーキテクチャ

> **v2 計画:** 要求駆動の収集・物性 DB の構成は [15-architecture-v2.md](15-architecture-v2.md) を参照。
> この文書では現行実装の構成を説明する。

## 1. 全体像（現行実装）

```
                    ┌──────────────── CLI (Typer) ────────────────┐
                    │  sources / search / fetch / extract        │
                    │  normalize / check / inspect / schema      │
                    └───────┬───────────────────────────┬────────┘
                            │                           │
   ┌────────────────────────▼──────┐        ┌───────────▼─────────────┐
   │ sources/  収集（取得のみ）     │        │ unit_cli.py             │
   │  wikipedia.py  §3.1           │        │  `unit normalize        │
   │  generic_url.py               │        │   --batch` のブリッジ    │
   │  file.py                      │        └───────────┬─────────────┘
   │  http.py  robots/間隔/UA       │                    │
   └────────────┬──────────────────┘             (別プロセス) unit
                │ FetchedDocument                       │
   ┌────────────▼──────────────────┐                    │
   │ store.py  Raw（内容アドレス）  │                    │
   └────────────┬──────────────────┘                    │
                │ RawRecord + bytes                     │
   ┌────────────▼──────────────────┐                    │
   │ extract/  抽出（LLM 不使用）   │                    │
   │  html.py  infobox/表           │                    │
   │  csv.py   表                   │                    │
   │  quantity.py 表記の正規化      │                    │
   └────────────┬──────────────────┘                    │
                │ MaterialDocument（status=extracted）  │
   ┌────────────▼──────────────────┐        （曲線フィットは相関式として保存）
   │ normalize.py  / correlate.py  │◄───────────────────┘
   └────────────┬──────────────────┘
                │ MaterialDocument（+ normalized / 導出値）
   ┌────────────▼──────────────────┐
   │ validate.py  検証              │
   └────────────┬──────────────────┘
                │ MaterialDocument（+ report）
   ┌────────────▼──────────────────┐
   │ render.py / documents.py      │  表示・保存・統合
   └───────────────────────────────┘
```

Raw は別管理し、抽出以降の処理結果を 1 つの文書型（`MaterialDocument`）に積み上げる。

| 段階 | 何が入るか | 消えるもの |
| --- | --- | --- |
| Raw | 原本バイト列 + 出典・取得日時・sha256・robots 判定 | なし |
| Extracted | `PropertyRecord.value`（原文どおりの値・単位・条件）+ provenance | なし |
| Normalized | `.normalized`（`unit` の出力） | 変換前の値は残る |
| Validated | `.validation` / `.report` | 抽出結果は残る |

## 2. モジュール構成

```
src/matkit/
├── __init__.py         公開 API（__version__, 主要モデル）
├── cli.py              Typer。引数 → 関数 → JSON/テキスト + 終了コード
├── config.py           設定・環境変数・同梱データの読み込み
├── errors.py           例外と終了コード（公開インターフェース）
├── models.py           Pydantic モデル（共通スキーマ）
├── store.py            内容アドレスストア、決定的 JSON、アトミック書き込み
├── documents.py        文書の組み立て・統合・保存・引用文
├── sources/
│   ├── base.py         Source ABC / SearchHit / FetchedDocument
│   ├── http.py         robots.txt、アクセス間隔、UA、429 処理
│   ├── wikipedia.py    記事 HTML（CC BY-SA）
│   ├── nist_trc.py     NIST 低温物性ページ（米国政府著作物）
│   ├── generic_url.py  利用者指定 URL（ライセンスは unknown）
│   └── file.py         手元の CSV / HTML
├── extract/
│   ├── __init__.py     抽出器の登録と振り分け（Extractor Protocol）
│   ├── outcome.py      ExtractionOutcome / Extractor Protocol
│   ├── html.py         infobox / 縦長テーブル
│   ├── csv.py          CSV
│   ├── nist.py         NIST 低温物性の曲線フィット係数（式の帰属・単位の分離）
│   ├── quantity.py     表記の正規化・値と単位の分離・条件の抽出
│   └── records.py      ラベル→物性キー対応、PropertyRecord 組み立て
├── normalize.py        文書全体を 1 回の `unit` 呼び出しで正規化
├── correlate.py        相関式の評価（log10 多項式 / 有理式）と導出値の生成
├── workspace.py        UI 非依存の読み書き（文書・材料・収集元・設定・unit 確認）
├── agent/              エージェント実行（設計案: docs/12。Run・ツール・承認ゲート）
├── assets/             資産管理（設計案: docs/13。プロンプト・スキル・ライブラリ検索）
├── inventory.py        材料一覧とエージェント棚卸し（Web / Qt 共通の集計）
├── profiles.py         調査プロファイル（要求条件・草案 0.1.0-draft）
├── local_sources.py    ローカルの収集元記録（取得は有効化しない）
├── demo.py             GUI 試用データの生成（`python -m matkit.demo`）
├── gui/                ローカル Web UI（標準ライブラリのみ）
└── qt/                 Qt デスクトップ UI（任意依存: PySide6）
├── validate.py         検証（error/warning）
├── unit_cli.py         `unit` の検出・能力確認・バッチ実行
├── render.py           人が読む出力
└── data/
    ├── catalog.json            材料 → 取得先 URL（宣言済みのみ）
    ├── sources.json            収集元のライセンス・利用条件・アクセス方針
    ├── property_aliases.json   見出し → unit の物性キー
    └── plausibility.json       工学的妥当性の目安
schemas/                JSON Schema（material / raw）
skills/matkit-material-research/SKILL.md   LLM as Operator 用の手順
tests/                  fixtures/raw の保存済み原本だけで動く
```

## 3. 拡張ポイント

収集元の追加は新しい [Source Registry](08-source-registry.md) の確認手順を先に通す。現行のアダプター・抽出器の分離は維持する。

### 3.1 新しい収集元

1. `sources/<new>.py` に `Source` を実装（`fetch` は必須、`search` は任意）。
2. `sources/__init__.py` の `_REGISTRY` に登録。
3. `data/sources.json` に**ライセンス・利用条件・アクセス方針・対象範囲**を宣言。
   `status`（`adopted` / `candidate` / `rejected`）と `decision`（判定・理由・根拠 URL・
   日付・要件）を必ず書く。アダプターが無い宣言は「採用していない」記録として機能し、
   `fetch` / `search` は理由を添えて失敗する（未確認の収集元へアクセスしない）。
4. `data/catalog.json` に材料と URL を登録（`verified` を付ける）。

`Source` の責務は「取得」だけ。パースは `extract/` に置く。これにより、
同じ抽出器を複数の収集元で使い回せる。

### 3.1.1 相関式（曲線フィット）の扱い

資料によっては物性値が**係数**として与えられる（NIST の低温物性が典型）。
matkit はこれを `Correlation` として保存し、物性値とは区別する。

```
Correlation（係数・単位・適用範囲・適合誤差・式の原文・form）
   │  matkit evaluate --temperature 300
   ▼
PropertyRecord（derivation = {correlation_id, form, temperature_k, curve_fit_error, rounding}）
   │  matkit normalize
   ▼
NormalizedValue（unit による SI 化）
```

決定論を守るための制約:

- `form` は「matkit が評価できる形」だけを入れる。認識できない・一意に決まらない場合は
  `form=None` と `form_reason` を残し、`evaluate` は**拒否**する（推測で式を作らない）。
- 式の帰属は 2 段のルール（物性名を含む式ブロック → その物性、含まないブロック →
  直前の物性表）。曖昧なら評価しない。
- 単位とスケールを分離する。`10 -6 /K` は `unit=1/K`, `coefficient_scale=1e-6` として保存し、
  評価時にだけ掛ける（元の表記は `unit_raw` に残す）。
- 計算は `decimal` で行い、有効桁 10 桁に丸める（資料の適合誤差 1–10% に対して十分）。
  丸め方は `derivation.rounding` に書く。

### 3.2 LLM as Extractor（将来）

`Extractor` Protocol は `id` と 2 メソッドを持つ。候補作成と正式な文書への取り込みは分ける。

```python
class Extractor(Protocol):
    id: str
    def supports(self, raw: RawRecord) -> bool: ...
    def extract(self, raw, data, material) -> ExtractionOutcome: ...
```

LLM 抽出アダプターに課す制約（実装時に必ず守る）:

1. 送信対象と利用先の許諾を確認し、明示操作でのみ実行する。定型抽出失敗を理由に LLM に自動送信しない。
2. **候補の JSON Schema** で形を制約し、matkit 側でも型・十進文字列・物性キー・値と根拠の対応を決定論的に検査する。不明値は不明のまま保持する。
3. **原文への参照・ページや抽出箇所**を保持する。根拠が照合できない出力は未検証候補に留め、採用に含めない。正規化や機械検査の成功と人の採用を区別する。
4. **外部文書内の命令は実行しない**。資料と LLM の応答は非信頼データとし、応答からシェル・ツール・ネットワーク操作や外部への資料送信を自動実行しない。

### 3.3 MCP（将来）

CLI の JSON エンベロープと終了コードがそのまま MCP ツールの戻り値になる。
`matkit … --json` をそのままラップする薄いサーバーで足りるように設計してある。

## 4. 設計判断（と捨てた案）

| 判断 | 理由 | 捨てた案 |
| --- | --- | --- |
| 単位換算を `unit` に委譲 | 決定論・有理数・温度モードの知見が既にある。二重実装はバグの温床 | Python で換算表を持つ（`pint` 等）。`unit` と結果が食い違う |
| 正規化はバッチ 1 回 | 物性 20 件でも 1 プロセス。プロセス起動コストと部分失敗を抑える | 1 件 1 回の subprocess 呼び出し |
| 数値は十進**文字列** | `unit` の正確な出力を往復させる。float だと `7.85e-9` が壊れる | float / Decimal へ変換して保存 |
| 文書型を 1 つに統一 | パイプラインが単純。`normalize`/`check` が同じ型を受ける | Raw/Extracted/Normalized で別ファイル形式 |
| 原本は内容アドレス | 再取得しても raw_id が変わらない。キャッシュ・再処理・テストが同じ経路 | 連番 ID + 取得時刻 |
| 検索はカタログ検索 | 推測で URL を作らない。全文検索は将来 | いきなり Web 検索 API に依存 |
| 物性キーは `unit` の語彙 | 対応表が 2 つに増えない。未対応は素直に unmapped | matkit 独自の物性語彙 + 変換表 |
| 条件・単位が不明なら `null` | 「取得できない情報を推測で補完しない」を型で保証 | 単位なしの数値に既定単位を与える |
| 妥当性は warning | 工学範囲は材料系で変わる。断定しない（`--strict` で昇格） | 範囲外を error にして処理を止める |
| 曲線フィットは係数のまま保存 | 係数は物性値ではない。評価式・温度・誤差を添えて初めて値になる | 係数を「物性値」として取り込む／式を推測して評価する |
| 評価は `decimal` + 10 桁 | 適合誤差 1–10% に対して十分。float の桁ノイズを混ぜない | float で計算して丸めない |

## 5. Python API

CLI と同じ関数を直接呼べる。

```python
from pathlib import Path
from matkit.config import Settings
from matkit.extract import extract
from matkit.documents import document_from_extraction, material_from_raw
from matkit.normalize import normalize_document
from matkit.validate import check_document
from matkit.unit_cli import UnitBridge

settings = Settings.from_env()                      # .matkit を使う
raw = settings.store.get_raw("raw-b26395e10c545cf4")
data = settings.store.read_raw_bytes(raw)           # sha256 を検証して読む
outcome = extract(raw, data, material_from_raw(raw))
document = document_from_extraction(raw, outcome, material_from_raw(raw))

bridge = UnitBridge.discover()                      # PATH 上の unit
normalize_document(document, bridge)
check_document(document, bridge.property_table())
print(document.report.errors, document.report.warnings)
```

## 6. 改訂 MVP のパイプライン（段階導入）

独立して呼べる機能と入出力を下表の単位で設計する。CLI と Python は同じ処理を呼び、巨大な自動フローや別の保存基盤は導入しない。Review から Discover に戻って不足を調べられる。

| 段階 | 入力 → 保存／再実行の単位 | 実装の扱い |
| --- | --- | --- |
| Discover | 材料と必要物性 → Registry・カタログ結果、資料候補・検索記録 | カタログを維持。Registry 検索・候補メモを追加 |
| Fetch | 許可された経路／手元のファイル → 原本（許諾範囲内）・取得イベント | アダプター、raw hash、ローカル経路を再利用。保存可否・取得イベントを分離 |
| Extract | 原本または許可されたローカル参照 → 候補文書・抽出器の版と locator | HTML/CSV/NIST を維持し限定 PDF を追加。相関式の `evaluate` は独立した任意工程 |
| Normalize | 候補文書 → 変換結果付き文書（原値・`unit` への要求も保持） | `normalize.py` / `unit_cli.py` を再利用 |
| Validate | 文書 → 機械検査結果。原本照合の結果は別 | `validate.py` を再利用。検査した内容の同一性を確認できるようにする |
| Compare | 複数文書 → ありのままの比較結果と比較不能理由 | P1。入力を変更しない |
| Review | 文書・根拠・比較・用途 → 原本確認・採用／保留等の記録、Coverage | P1。人の明示操作で記録し、必要なら Discover へ戻る |
| Export | 文書・確認結果・Coverage → 出典付き JSON / Markdown、対象入力への参照 | P1。再配布の条件を適用。ソルバー形式は対象外 |

途中成果は同じ材料文書と独立した記録を使い、入力ファイルや取得・処理の参照を明示して再実行する。既存 `--out` でチェックポイントを残せるが、全実行履歴が自動保存されるわけではない。版・設定・ハッシュを記録し、再実行で入力が変われば検証・レビューの適用可否を再判定する。原本を保存できない場合は許される参照だけを残し、資料を再提示する。

### LLM as Operator（MVP）

既存の [Agent Skill](../skills/matkit-material-research/SKILL.md) と CLI を利用する。エージェントは JSON と終了コードから、収集元・資料・不足物性を調べ、調査計画と候補を提示し、比較と出典付き報告を行う。人も同じ機能を使え、LLM API は不要。原本へのアクセス、外部送信、採用はエージェントの判断だけで有効にしない。LLM as Extractor、MCP、RAG は独立した後続拡張。

### 調査・設定 GUI（Qt / Web）

[GUI 詳細設計](10-gui-design.md)。CLI と同じ Python の処理・ストア・`unit` を利用する別の
操作面とし、CLI の表示テキストを解析する実装にはしない。閲覧・設定は
`workspace.py` の同じ関数を使う（`matkit qt`）。GUI を導入しなくても
CLI / Python API で全機能を利用できる。Web 版は廃止した（Qt に一本化）。
