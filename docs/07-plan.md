# 07 実装計画と現状

## 1. 段階計画

| Phase | 内容 | 状態 |
| --- | --- | --- |
| P0 | 既存資産と `unit` の調査、設計、スキーマ、CLI 仕様 | **完了**（このリポジトリの `docs/`） |
| P1 | 垂直スライス: 銅を Wikipedia から取得 → 抽出 → 正規化 → 検証 → 確認 | **完了** |
| P2 | 収集元の拡張（NIST 曲線フィット、NIMS MDR、メーカー資料） | **完了**（NIST は実装。NIMS・メーカー資料は実測に基づき不採用と判定） |
| P3 | PDF 抽出（`pdfplumber`）と Excel（`openpyxl`） | 未着手 |
| P4 | LLM as Extractor（JSON Schema 強制、未検証状態の管理、原文照合） | 未着手（設計のみ） |
| P5 | 比較・可視化・モデル同定・レポート・CAE 出力 | 未着手 |
| P6 | MCP サーバー、RAG | 未着手 |

## 2. P1 で実装したもの

- 収集元アダプター 3 種（`wikipedia` / `file` / `url`）と、ライセンス・利用条件の宣言
- robots.txt の取得・判定・記録、ホスト毎のアクセス間隔、429 の中断、User-Agent 方針
- 内容アドレスのストア（sha256、読み出し時の照合、アトミック書き込み）
- 抽出: Wikipedia infobox、縦長 HTML テーブル、CSV
- 表記の正規化（`×10⁻⁶` → `e-6`、`/K` → `1/K`、上付き指数、ゼロ幅文字）と
  値・単位・条件の分離。**換算はしない**
- 正規化: `unit normalize --batch` を 1 回呼び、変換前後を保持、エラーコードを保存
- 検証: 19 コード（error 10 / warning 8 + info）。`--strict`、`report` の永続化
- CLI 10 コマンド、JSON エンベロープ、固定の終了コード、stdin 対応
- JSON Schema 2 種（`schemas/`）とドリフト検出テスト
- LLM as Operator 用の `skills/matkit-material-research/SKILL.md`
- テスト 128 件（ネットワーク不要。`unit` 無しでも大半が動く）

参考（銅の実データでの結果）: 抽出 21 行（正規化可能 9 件 + 未対応 12 件）、
正規化成功 9 件、`check` は error 0 / warning 17（`unmapped_property` 11 +
`condition_missing` 5 + `unmapped` 由来）。warning はすべて「原文に無い情報を
補っていない」ことの裏返しで、消すべきものではない。

## 2.1 P2 で実装したもの（NIST 低温物性）

- 収集元 `nist_trc`（robots.txt 404 を実測して「制限なし」として記録、2 秒間隔）
- 抽出器 `nist-cryo-correlation/0.1.0`: 係数 `a`–`i`、`UNITS` 行、`data range` /
  `equation range`、適合誤差、式の原文、列見出しの条件（RRR など）
- 式の帰属ルール（物性名を含む式 → その物性、含まない式 → 直前の物性表）と、
  一意に決まらない場合の**評価拒否**
- 単位とスケールの分離（`10 -6 /K` → `unit=1/K` + `coefficient_scale=1e-6`）
- 評価器 `correlate.py`（`log10_polynomial` / `log10_rational_sqrt`、`decimal` で 10 桁）
- コマンド `matkit evaluate`、`PropertyRecord.derivation`、検証コード 7 種の追加
- 銅・304 鋼の実ページをフィクスチャ化。Wikipedia（実測）と NIST（曲線）の
  突き合わせテスト（熱伝導率・比熱・線膨張率が適合誤差内で一致）

参考値（銅、`matkit evaluate -t 300`）: 熱伝導率 RRR=50/100/150/300/500 →
392.4 / 396.3 / 397.6 / 397.9 / 401.2 W/(m*K)（Wikipedia は 401）。比熱 389.4 J/(kg·K)
（Wikipedia 384.603、適合誤差 5%）。線膨張 16.583e-6 1/K（Wikipedia 16.64e-6）。

## 2.2 P2 の判定結果（収集元の拡張）

| 収集元 | 判定 | 主な根拠 |
| --- | --- | --- |
| NIST TRC | **採用・実装** | robots.txt 404（制限宣言なし）、曲線フィット係数を実ページから抽出・評価 |
| Materials Project | 採用候補（未実装） | 常温弾性率を計算値で返す。API キー必須（401 を実測）。実レスポンス未検証 |
| NIMS MDR | 不採用（物性値ソースとして） | 銅のバルク物性が無い。規約第3条「教育又は研究開発目的の個人に限り」。504 が 2 割 |
| AIST (TPDS-web) | 不採用（検証不能） | TCP 443 タイムアウト。robots・規約・API を観測できず |
| AFLOW / OQMD / JARVIS | 不採用 | ライセンス不明・物性値が無い・取得経路が 404 |
| 銅合金メーカー PDF | 不採用 | 自動取得の明示許諾なし（JX金属は著作権留保を明記） |
| MatWeb / MakeItFrom / Engineering ToolBox | 不採用 | robots.txt 全面拒否／利用条件未確認 |

判定は `src/matkit/data/sources.json` の `status` と `decision` に残し、
`matkit sources` で表示、`fetch --source <未採用>` は理由付きで失敗する。
つまり「調べて駄目だった」こともツールの出力として残る。

## 3. 既知の制限

1. **PDF・Excel 非対応**。`extract` は明確に失敗する（終了コード 5 と理由）。
2. **`search` はカタログ検索のみ**。Web 全文検索・API 横断検索は未実装。
   カタログに無い材料は「見つからない」と返す（推測で URL を作らない）。
3. **材料グレードが無い**。銅は元素としてのみ扱う。C10100 などの UNS 規格、
   圧延材・鋳造材の区別、温度依存テーブルは未対応。
4. **T の区分多項式（NIST のヤング率・線膨張）は評価しない**。係数は保存するが
   `form: null`。`T low` と `f` の意味を式の原文から確定できていないため、推測で
   実装しない（304 鋼・チタンの一部が該当）。
5. **NIST のページはバイト安定でない**（Cloudflare の nonce）。同じ URL でも
   再取得すると raw_id が変わる。内容の同一性は抽出結果で判断する。
6. **infobox の行スキップはヒューリスティック**。物性キーが決まるか、単位を持つ
   測定値の行だけを採用する。原子番号や結晶構造は捨て、捨てた行名は
   `RawRecord.notes` に残す。ラベルが括弧だけの行（例: `(at STP)`）は
   前の行の続きと**推測せず**、未対応として保存する。
7. **`check` は `unit` が必須**。次元検証を `unit` に委ねているため。
8. **`plausibility.json` の範囲は目安**。材料系によっては誤検知しうる（warning 止まり）。
9. **`unit` にバージョン表記が無い**。能力の指紋（`unit properties --json` の
   sha256）で同一性を記録している。
10. **並列取得をしない**。礼儀と再現性を優先。大量取得は Phase 2 以降で、
    レート制限とキャッシュを保ったまま検討する。
11. **Material Project など採用候補は宣言のみ**。アダプターは未実装（理由は
    `sources.json` の `decision`）。API キーが用意できた時点で実装する。
12. **AIST の公開材料 API は存在を確認できていない**。`--source aist` は提供しない。

## 4. 未決定事項（推測で決めない）

1. `--source aist`（プロンプトの例）が指す AIST のデータベース。公開 API と
   利用条件を確認できるまで実装しない。
2. PDF 抽出の範囲（本文テキストのみ / 表の構造化 / グラフの数値化は別機能 `digit`）。
3. LLM 抽出結果の原文照合方式（文字列一致か、ページ画像との突き合わせか）。
4. グレード体系（UNS / JIS / EN）の正規化と、規格間対応表の出典の持ち方。
5. 複数収集元の値を比較するときの「代表値」の決め方（`compare` の設計）。
   matkit は平均を作らない方針だが、比較表示の形式は未定。
6. ストアの分割・圧縮・保持期間（現状は無期限・無圧縮）。

## 5. 次にやるなら

優先度順:

1. **Materials Project アダプター**（`MATKIT_MP_API_KEY` がある環境で）。
   常温弾性率の穴を埋める。計算値であることを `derivation` で区別する。
   実レスポンスを 1 度取得してフィクスチャ化するところから始める。
2. **NIST の T 区分多項式の評価**（ヤング率・線膨張）。式の原文と `T low` の
   意味を確定できたら実装する。
3. **PDF 抽出**（`pdfplumber`）を `Extractor` として追加し、`locator.kind="pdf-page"`
   にページ番号と座標を残す。スキャン PDF は明示的に非対応とする。
4. **`compare`**（同一物性の複数出典比較）。`tests/test_cross_source.py` の
   突き合わせをコマンド化し、Wikidata の矛盾値も題材にする。
5. **LLM as Extractor** の最小実装（1 文書・1 物性で、原文引用の検証まで）。
