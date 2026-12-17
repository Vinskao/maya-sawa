# 跨市場類股聯動通知

```mermaid
flowchart LR
  L[config/sector_links.json<br>類股：美股＋台股] --> M[SectorLinkageMonitor<br>台股盤中每 5 分鐘]
  Y[Yahoo 日線] --> M
  M --> R{同一類股<br>美股上一交易日 ≥3%<br>且台股今天 ≥3%}
  R -->|是| C[AutomationStore 佔位：每類股每天一次] --> T[Telegram 重點通知]
```

| 項目 | 規則 |
|------|------|
| 觸發 | 同一類股至少一檔美股上一交易日 +3% 以上，且至少一檔台股今天 +3% 以上（只看上漲） |
| 時段 | 台北平日 09:05–13:30 |
| 次數 | 每個類股每天最多一則 |
| 資料 | Yahoo 日線（台股約延遲 20 分鐘內） |

門檻在 `services/sector_linkage.py`（`US_MIN_PCT`、`TW_MIN_PCT`）。改名單只改 `config/sector_links.json`：美股要 `symbol`、`name`；台股要 `code`、`name`、`yahoo`（上市 `.TW`、上櫃 `.TWO`）。

## 開發方法

先改 `tests/market/test_sector_linkage.py`。規則是純函式 `find_links`／`last_move`。掛在 `shioaji_market.py` 的報價更新迴圈。
