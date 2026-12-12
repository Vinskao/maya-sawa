# 首頁行情與總經快取

```mermaid
flowchart LR
  A[Shioaji 背景刷新] --> R[Redis 台股報價快照 300 秒]
  A --> P[PostgreSQL 報價快照]
  Q[首頁、事件、籌碼摘要] --> R
  R -->|依類型及代號找不到| P
  P -->|沒有可用快照| D[已入庫日線收盤]
  T[總經 API] --> C[12、24、60 月各自重用 300 秒]
  C -->|到期後合併讀取| M[PostgreSQL 總經資料]
  I[背景匯入] -->|使舊快照失效| C
```

## 開發方法

1. 先用刷新端的台股快照及帶市場、名稱欄位的持股子集重現 Redis 未命中。舊鍵對完整清單雜湊，清單次序、欄位及成員都會影響命中。刷新端將去重後的有效行情整批存入新鍵，讀取端以交易類型和代號取交集。Redis 失敗時仍可讀 PostgreSQL。
2. 用 12、60、12、60 月交錯讀取重現總經混用視窗。常用區間使用獨立快取和鎖，其他有效區間直接讀資料庫。匯入清除快取時使用新映射，避免進行中的舊查詢把結果寫回新快取。
3. 既有背景刷新、PostgreSQL 與憑證沿用部署設定。滾動部署後第一輪刷新會填入新 Redis 鍵，舊鍵依原 TTL 到期。測試入口為 `poetry run python -m pytest tests/market/test_market_dashboard.py tests/market/macro tests/integrations/test_shioaji_search_ranking.py -q`。正式快取命中率與回應時間須在部署後量測。
