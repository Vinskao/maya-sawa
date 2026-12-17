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
| 次數 | 每個類股每天最多通知一次；同一次檢查找到的類股合併成一則 |
| 持股 | 持股加 ★，含持股的類股排最前 |
| 資料 | Yahoo 日線（台股約延遲 20 分鐘內） |

門檻在 `services/sector_linkage.py`（`US_MIN_PCT`、`TW_MIN_PCT`）。## 改名單（API）

| 方法 | 路徑（前綴 `/maya-sawa/market`） | 權限 |
|------|------|------|
| GET | `/dashboard/sector-links` | 公開 |
| PUT | `/dashboard/sector-links/{id}` 整個類股新增或取代 | 站主登入；排程 agent key 只能新增成員 |
| DELETE | `/dashboard/sector-links/{id}` | 站主登入（最後一個類股不能刪） |

```json
{"id": "power", "name": "重電／電力",
 "us": [{"symbol": "VST", "name": "Vistra"}],
 "tw": [{"code": "1519", "name": "華城", "yahoo": "1519.TW"}]}
```

台股 `yahoo` 上市用 `.TW`、上櫃用 `.TWO`。名單存在資料表 `maya_sawa_sector_link`；第一次修改前提供 `config/sector_links.json`，下次檢查（5 分鐘內）就用新名單。

## 開發方法

先改 `tests/market/test_sector_linkage.py`。規則是純函式 `find_links`／`last_move`。掛在 `shioaji_market.py` 的報價更新迴圈。
