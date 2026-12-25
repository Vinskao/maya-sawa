# 首頁行情與總經快取

```mermaid
flowchart LR
  E{已啟用採集且資料庫就緒} -->|是，距上次至少 15 分鐘| A[Shioaji 一次批次取價]
  A --> P[PostgreSQL 報價歷史與最新快照]
  P -->|提交成功| R[Redis 台股報價快照]
  P -->|暫時寫入失敗| S[保留批次重試入庫]
  S --> P
  Q[首頁、事件、籌碼摘要] --> R
  R -->|依類型及代號找不到| P
  P -->|沒有可用快照| D[已入庫日線收盤]
  T[總經 API] --> C[12、24、60 月各自重用 300 秒]
  C -->|到期後合併讀取| M[PostgreSQL 總經資料]
  I[背景匯入] -->|使舊快照失效| C
```

## 盤中報價來源（2026-12-14）

**畫面延遲上限 20 分鐘（使用者 2026-12-14 指定）。** `SHIOAJI_QUOTE_POLL_ENABLED=false` 時由 `services/twse_quotes.py` 抓證交所盤中報價（約慢 1 分鐘）：平日 09:00–14:00 每 10 分鐘，台股標的加加權指數，寫進同一組報價表與 Redis 快取，頁面一律讀資料庫，開著的頁面每 5 分鐘自己重抓。最壞約 16 分鐘。Yahoo 台股本身慢 20 分鐘，不可用。台指期、微台積期貨不在這個來源，維持舊快照。

```mermaid
flowchart LR
  Y[證交所 mis 盤中報價] -->|每 10 分鐘| P[PostgreSQL 報價] --> R[Redis] --> Q[首頁、警示、多空卡片]
  P --> Q
```

**持股清單（2026-12-14 使用者指定）。** 永豐帳戶每 19 分鐘同步一次（`SHIOAJI_PORTFOLIO_CACHE_SECONDS=1140`，上限 20 分鐘），新買的標的最晚下一次同步後加入抓價清單。

## 期貨報價來源（2026-12-25 改用永豐帳戶）

期交所行情網從 2026-12-25 起拒絕程式，改問永豐：台指期近月與持有中的期貨，一次一個請求，日盤 08:45–14:00、夜盤 15:00–05:15
（週五夜盤跨到週六），每 15 分鐘一次。股票仍由證交所報價提供，不向永豐要。失敗就保留資料庫的舊價，下一個 15 分鐘再試。

```mermaid
flowchart LR
    T[永豐帳戶：台指期近月＋持有的期貨] -->|每 15 分鐘| R[_refresh_quote_batch]
    S[證交所 mis 盤中] --> W[twse_quotes] -->|每 10 分鐘| R
    R --> P[(PostgreSQL 快照)]
    R -->|兩種來源各自最新的一批| C[(Redis：TXF 與 DASHBOARD_QUOTES_V3)]
    P --> D[/market/dashboard]
    C --> D
```

### 永豐合約清單一天只下載一次

永豐每日流量 500 MB。實測登入時若 `~/.shioaji` 沒有合約檔，會下載整份清單約 37 MB；每次部署都是新容器，一天部署十幾次就用完。
檔案還在時登入不花流量，抓報價也幾乎不花。

```mermaid
flowchart LR
    L[要登入] --> F{資料夾有合約檔}
    F -->|有| G[登入，不下載]
    F -->|沒有| B{資料庫有今天 08:00 後的檔案}
    B -->|有| R[寫回資料夾] --> G
    B -->|沒有| N[登入並下載 37 MB] --> K[存進資料庫 maya_sawa_broker_contract_file]
```

只存 `contracts-*.parquet`；同一個資料夾的登入憑證（`token_pool`）不讀也不存。程式在 `services/broker_contracts.py`。

開發方法：先在正式容器用「檔案在／不在」各登入一次讀流量，確認原因才改；測試用兩個空資料夾模擬新舊容器（`tests/integrations/test_broker_contracts.py`、`tests/market/test_futures_quotes.py`）。
同一天發現兩則 Telegram 因單次連線失敗遺失，`telegram_notify` 對「確定沒送達」
的情況（連不上、429、5xx）重試兩次，讀取逾時不重試以免重複；maya 只有一個 pod，readiness 逾時由 1 秒放寬到 5 秒。

## 開發方法

1. 先用刷新端的台股快照及帶市場、名稱欄位的持股子集重現 Redis 未命中。舊鍵對完整清單雜湊，清單次序、欄位及成員都會影響命中。刷新端將去重後的有效行情整批存入新鍵，讀取端以交易類型和代號取交集。Redis 失敗時仍可讀 PostgreSQL。
2. 用 12、60、12、60 月交錯讀取重現總經混用視窗。常用區間使用獨立快取和鎖，其他有效區間直接讀資料庫。匯入清除快取時使用新映射，避免進行中的舊查詢把結果寫回新快取。
3. 既有背景刷新、PostgreSQL 與憑證沿用部署設定。滾動部署後第一輪刷新會填入新 Redis 鍵，舊鍵依原 TTL 到期。測試入口為 `poetry run python -m pytest tests/market/test_market_dashboard.py tests/market/macro tests/integrations/test_shioaji_search_ranking.py -q`。正式快取命中率與回應時間須在部署後量測。
4. **Shioaji 配額與歷史入庫（2026-12-13）。** 部署預設 `SHIOAJI_QUOTE_POLL_ENABLED=false`。首頁繼續讀保存的報價。每小時同步帳戶及配額用量的流程仍獨立運作。確認配額允許後，可對單一採集副本啟用報價收集；`SHIOAJI_QUOTE_CACHE_SECONDS` 最低 900 秒。台指期、微型台積電期貨、台股選擇與期貨現股標的一次取價，失敗後不立即重打券商。每筆有效觀測依真實合約／股票代號與採集時間寫入 `maya_sawa_market_quote_observation`，並更新最新快照表。台指期常用別名繼續讀對應的真實合約。PostgreSQL 提交成功才更新 Redis。暫時寫入失敗會先重試同一批，程序重啟後只保留已提交的資料。
5. 先測停用時零報價請求、同一批只取一次重複標的、歷史重送不重複以及冷讀不退回較舊觀測。測試也驗證 PostgreSQL 失敗時重試同一批且不消耗第二次報價。執行 `poetry run python -m pytest tests/integrations/test_shioaji_market.py tests/integrations/test_shioaji_search_ranking.py tests/market/test_market_dashboard.py tests/market/portfolio/test_taiwan_portfolio_history.py tests/market/test_volume_alerts.py -q`。既有資料只保存過最後快照，原本已被覆蓋的觀測無法事後從該表補回。
