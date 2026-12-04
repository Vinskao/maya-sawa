# 市場規模（TAM）

每一檔追蹤標的所屬的市場（例如 CCL 銅箔基板、資訊安全、800G 光模組）都記錄總規模，分析才能說「這個市場多大、公司占多少、成長到預估年還有多少空間」，判斷一次題材帶動的漲勢有多少基本面容量。

```mermaid
flowchart LR
  R[AI 排程分析每檔標的] --> G[GET /market/dashboard/market-sizes?code=]
  G -->|有且一年內| L[引用 line：規模、預估、年複合、出處]
  G -->|沒有或超過 12 個月| W[WebSearch 研究機構／法說引用數字]
  W -->|有 https 出處| P[PUT /market/dashboard/market-sizes/{id}<br/>agent key]
  W -->|找不到可信出處| M[最後回報「尚缺市場規模」]
  P --> DB[(maya_sawa_market_size_market<br/>maya_sawa_market_size_estimate 只增不改)]
  DB --> G
  L --> A[分析：營收÷市場規模＝市占；市占不變時的預估年營收]
  A --> C[【給讀者】一句白話：市場多大、公司占多少、還有多少空間]
```

## 開發方法
- 程式：`maya_sawa/databases/market_size_db.py`（驗證、儲存、`size_line`）、`maya_sawa/api/market.py` 的 `list_market_sizes`／`put_market_size`。測試：`tests/market/test_market_size.py`。
- 每筆估計都要有 `sourceName`、https 的 `sourceUrl` 與 `sourceDate`，數值為正、年份合理，否則 422。估計表只增不改：內容與上一筆相同不新增，不同就新增一筆，API 同時回 `latest` 與 `previous`，看得出研究機構上修或下修。
- 一個市場可以被多檔標的共用（`recordCodes`），再次 PUT 只會合併標的，不會移除。
- 規則寫在 `routines/market-*.md` 四份（雲端排程每次讀 repo 檔案，推上 main 即生效）。

## 限制
- 不同研究機構對同一市場的定義不同（例如 CCL 是否含高頻高速材料），`note` 要寫清楚口徑；換來源時先看 `previous` 的口徑再比較。
- 這是市場容量，不是目標價；排程規則禁止寫成「股價會漲多少」。
- 前端還沒顯示，現在只出現在 AI 分析與社群貼文。
