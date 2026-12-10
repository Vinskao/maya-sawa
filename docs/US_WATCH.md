# 美股滾動追蹤清單（US watch list）

2026-12-10。擁有者：「美股要自動抓強勢，累積出一個滾動式的追蹤清單，或是財報附近的自動進入追蹤清單，有狀況就馬上 telegram」。起因：博通（AVGO）12/9 盤後財報、12/10 大漲，但它不是持股，站上沒有任何流程追它。

## 規則（`maya_sawa/services/us_watch.py`，純函式 `update`／`nominate`）

| 情況 | 進清單 | 說明 |
|---|---|---|
| 強勢 | 市值 ≥ 100 億美元，當日漲幅 ≥ 5% | Yahoo 預設篩選 `day_gainers`，紐約時間週一至五 04:00–20:00 每 15 分鐘一次（含盤前、盤後） |
| 財報附近 | 市值 ≥ 200 億美元，財報日在「昨晚」到「兩天後」之間 | Nasdaq 財報行事曆，每個紐約日讀一次（昨天、今天、明天、後天） |
| 分析師提名 | 美股排程 `POST /market/us-watch` | Agent key；寫原因 10–300 字 |
| 固定追蹤 | AVGO | `ALWAYS`，不會移出 |

- 新進清單：立刻送 Telegram（⚠️），寫出原因（例如「財報 12/9 盤後」「單日強勢 +6.5%」）。已在清單內再次符合條件只更新原因與時間，不重複通知。
- 清單內的股票（加上美股持股）進入盤中警示：紐約 09:30–16:00 每 2 分鐘用 Yahoo 日線查一次，規則同台股、日股（±5%、每多走 3 點再提醒、自高點回落／自低點反彈 5 點、連續與隔日反向），訊息最後附「追蹤原因」。見 [INTRADAY_ALERTS.md](INTRADAY_ALERTS.md)。
- 移出：最後一次有新原因後 10 天；財報股至少留到財報日後 5 天。上限 25 檔，滿了先移出最久沒有新原因的。
- 公開讀取：`GET /maya-sawa/market/us-watch`（每檔原因、加入時間、預計移出時間）。美股排程每輪讀它並為每檔寫 AI 分析（`{代碼}-US`）。

```mermaid
flowchart TD
  S[Yahoo day_gainers 每 15 分鐘] -->|市值≥100億 且 漲≥5%| U[update]
  C[Nasdaq 財報行事曆 每日] -->|市值≥200億 且 昨晚~兩天後| U
  N[美股排程 POST /market/us-watch] --> U
  U -->|新進| T[Telegram 即時通知]
  U --> D[(maya_sawa_us_watch)]
  D --> I[盤中警示 check_us 每 2 分鐘]
  H[美股持股] --> I
  I -->|±5%、回落、反彈| T
  D --> R[GET /market/us-watch → 美股排程寫 AI 分析]
```

## 限制

- Yahoo 與 Nasdaq 都是非官方來源。叢集 IP 被擋或改版時只記 log，清單維持原狀；美股排程仍可用提名補進。
- 盤前、盤後只篩選進清單，盤中警示只看正常盤（Yahoo 日線在盤前不更新）。
- 清單與狀態在資料庫；盤中警示層級在記憶體，重啟後同一天可能重發一次。

## 開發與測試

TDD：`tests/market/test_us_watch.py`（解析、進出規則、上限、提名、資料庫、監控只通知一次）與 `tests/market/test_intraday_alerts.py` 的美股段（交易時段、紐約日期、標示美股與原因、輪詢間隔）。

```bash
poetry run python -m pytest -q tests/market/test_us_watch.py tests/market/test_intraday_alerts.py
```
