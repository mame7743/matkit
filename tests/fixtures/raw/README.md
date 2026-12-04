# tests/fixtures/raw

テストはここに置いた原本だけで動く（ネットワークを使わない）。

## wikipedia_copper_2026-12-05.html.gz

| 項目 | 値 |
| --- | --- |
| 取得元 | Wikipedia (English) — https://en.wikipedia.org/wiki/Copper |
| 取得日時 (UTC) | 2026-12-04T16:49:12Z |
| HTTP | 200 |
| content-type | text/html; charset=UTF-8 |
| 非圧縮サイズ | 1,192,088 bytes |
| sha256（非圧縮） | `b26395e10c545cf4d0f924dc0d65decda93a24f8f3d6cc7ff33cdc4a91760205` |
| raw_id | `raw-b26395e10c545cf4` |
| ライセンス | CC BY-SA 4.0 — 帰属: Wikipedia contributors |
| 形式 | 記事 HTML をそのまま gzip（改変なし） |

再取得する場合:

```bash
matkit fetch --source wikipedia --material Cu
```

`tests/conftest.py` は gzip を展開し、sha256 が上の値と一致することを確認してから
ストアへ入れる。一致しなければテストを失敗させる（原本が差し替わったことに気づくため）。

## nist_ohfc_copper_2026-12-05.html.gz

| 項目 | 値 |
| --- | --- |
| 取得元 | NIST Cryogenic Technologies (TRC) — `https://trc.nist.gov/cryogenics/materials/OFHC%20Copper/OFHC_Copper_rev1.htm` |
| ライセンス | 米国政府の著作物（`public-domain-us-government`）。帰属: NIST Cryogenic Technologies (TRC) |
| 非圧縮サイズ | 16,455 bytes |
| sha256（非圧縮） | `3b7362f6a176e9aab0cc01de4454cb2df14de58eb0225cf039b1309128dc9630` |
| 内容 | OFHC Copper の曲線フィット係数（熱伝導率 RRR=50/100/150/300/500、比熱、線膨張率、4–300 K） |
| 注意 | ページはリクエスト毎に Cloudflare の nonce が変わるため、再取得すると sha256 が変わる |

## nist_304_stainless_2026-12-05.html.gz

| 項目 | 値 |
| --- | --- |
| 取得元 | `https://trc.nist.gov/cryogenics/materials/304Stainless/304Stainless_rev.htm` |
| ライセンス | 同上 |
| 非圧縮サイズ | 14,225 bytes |
| sha256（非圧縮） | `7e9a62b3c88484feb99c180ba8f328b5262143aaa8f691b4dfe0f916f6792fca` |
| 内容 | 304 Stainless (UNS S30400)。熱伝導率・比熱（log10 多項式）と、ヤング率・線膨張（T の区分多項式＝未評価）、解釈不能な単位表記を含む |

## copper_props.csv / copper_table.html

matkit 自身のテスト用に書いた合成データ。実在の材料データではない（値は教科書的な
代表値）。ライセンスは不要（このリポジトリの MIT ライセンスに従う）。
