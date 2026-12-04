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

## copper_props.csv / copper_table.html

matkit 自身のテスト用に書いた合成データ。実在の材料データではない（値は教科書的な
代表値）。ライセンスは不要（このリポジトリの MIT ライセンスに従う）。
