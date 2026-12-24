# 市場規模（TAM）

每一檔追蹤標的所屬的市場（例如 CCL 銅箔基板、資訊安全、800G 光模組）都記錄總規模，分析才能說「這個市場多大、公司占多少、成長到預估年還有多少空間」，判斷一次題材帶動的漲勢有多少基本面容量。

```mermaid
flowchart LR
  C0[美股與總經輪班] --> C1[讀取加密資產清單與既有快照]
  C1 -->|缺對照或需更新| C2[查 CoinGecko 季報的全球加密貨幣總市值]
  C2 -->|有新季度或可沿用既有快照補對照| P
  P -->|加密資產| CV[依各資產代碼回讀，核對日期與來源]
  R[AI 排程分析每檔標的] --> G[GET /market/dashboard/market-sizes?code=]
  G -->|有且一年內| L[引用 line：規模、預估、年複合、出處]
  G -->|沒有或超過 12 個月| W[WebSearch 研究機構／法說引用數字]
  W -->|有 https 出處| P[PUT /market/dashboard/market-sizes/{id}<br/>agent key]
  W -->|找不到可信出處| M[最後回報「尚缺市場規模」]
  P --> DB[(maya_sawa_market_size_market<br/>maya_sawa_market_size_estimate 只增不改)]
  DB --> G
  L --> A[分析：營收÷市場規模＝市占；市占不變時的預估年營收]
  A --> C[【給讀者】一句白話：市場多大、公司占多少]
```

## 開發方法
- 程式：`maya_sawa/databases/market_size_db.py`（驗證、儲存、`size_line`）、`maya_sawa/api/market.py` 的 `list_market_sizes`／`put_market_size`。測試：`tests/market/test_market_size.py`。
- 每筆估計都要有 `sourceName`、https 的 `sourceUrl` 與 `sourceDate`，數值為正、年份合理，否則 422。估計表只增不改：內容與上一筆相同不新增，不同就新增一筆，API 同時回 `latest` 與 `previous`，看得出研究機構上修或下修。
- 一個市場可以被多檔標的共用（`recordCodes`），再次 PUT 只會合併標的，不會移除。
- 規則寫在 `routines/guides/reader-post.md` 第 5 節，四份 `routines/market-*.md` 都讀它（雲端排程每次讀 repo 檔案，推上 main 即生效）。查不到可信出處時，【給讀者】完全不提。
- 加密資產沿用研究分頁的 `BTC-CRYPTO` 等代碼。讀取和寫入用同一套驗證。美股與總經 Sonnet／Opus 輪班在個股選題前檢查 `automatic.positions` 中的 CRYPTO 資產，將追蹤資產掛到共用的全球加密貨幣總市值。季度末快照滿 90 天後查下一期。來源尚未公布時保留既有估計，下輪再查。寫入沿用既有代理注入的 `X-Market-Agent-Key`，每次寫入後依資產代碼回讀。
- 本機執行 `poetry run python -m pytest -q tests/market/test_market_size.py tests/automation/test_routine_prompts.py`，涵蓋 API 讀寫與兩個輪班的排程指示。正式部署後先確認 BTC 查詢回 200，再核對輪班寫入的金額、季度末日期及原文網址。

## 限制
- 不同研究機構對同一市場的定義不同（例如 CCL 是否含高頻高速材料），`note` 要寫清楚口徑；換來源時先看 `previous` 的口徑再比較。
- 這是市場容量，不是目標價；排程規則禁止寫成「股價會漲多少」。
- 首頁研究分頁顯示市場規模和來源。加密資產顯示季度末總市值快照。
