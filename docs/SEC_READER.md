# SEC 原文經本站讀（2026-12-12）

排程跑的雲端環境擋 sec.gov 與公司 IR 網域，美股例程因此「未做：美股個股」。maya-sawa 在 OKE 上連得到 SEC，所以提供兩個公開唯讀端點給例程（和任何人）讀原文。

| 端點 | 用途 |
|---|---|
| `GET /maya-sawa/market/dashboard/sec/{CODE}/filings?forms=8-K,10-Q,4&limit=20` | 近期申報：form、filed、accession、items（8-K 的 2.02＝財報）、`url` 原文、`files` 檔案清單 |
| `GET /maya-sawa/market/dashboard/sec/document?url=...` | 原文轉純文字（上限 20 萬字）；url 為 `.../index.json` 時回檔案清單，用來找 Exhibit 99.1 新聞稿 |

限制：只抓 `data.sec.gov/submissions` 與 `https://www.sec.gov/Archives/edgar/data/<cik>/...` 的 htm/html/xml/txt 與 `index.json`，不帶 query、不跟隨轉址、單檔 15 MB；帶 SEC 要求的 User-Agent；結果快取 6 小時。公司 IR 網站不代理（8-K Exhibit 99.1 就是同一份新聞稿）。

另外，美股持股的 SEC companyfacts 財報原本只在 IBKR 收集時更新，IB 登出後（10/29 起）全部停住。現在 `main._sec_financials_loop` 每 6 小時對所有看過的美股持股更新一次，不需要 IB 登入（`overseas_financials.refresh_us_financials`）。

```mermaid
flowchart LR
  R[雲端例程<br/>sec.gov 被擋] -->|filings / document| M[maya-sawa 公開端點]
  M -->|User-Agent、快取 6h| S[(SEC EDGAR)]
  L[每 6 小時迴圈] --> F[companyfacts 財報] --> O[/dashboard/overseas/CODE/]
  R --> O
```

## 開發方法
1. 先寫 `tests/services/test_sec_reader.py`（網址白名單、申報清單、index.json）與 `test_sec_refresh_without_ib.py`（IB 登出也更新、單檔失敗不中斷）。
2. 網址只認 SEC 封存路徑，任何其他主機、`..`、query 都在抓取前拒絕。
3. 例程指示（`routines/market-us-macro-*.md`、台股內部人段落）改指向這兩個端點；Sonnet 與 Opus 兩份要一起改。
