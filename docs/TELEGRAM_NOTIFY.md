# Telegram 通知（只通知本人）

排程（Claude 雲端 routine）寫完資料、或卡在需要登入時，透過 maya-sawa 發 Telegram 訊息給本人。

## 訊息分四類（2026-12-24，先讀這節）

使用者反映通知太亂。原因是十多個來源各自決定標頭，「股價大跌」和「要登入」都標成「⚠️ 需要處理」，排程的工作回報又和重要新聞混在一起。現在每則訊息只屬於一類，由 `telegram_notify.category` 決定：

| 類別 | 程式用的 kind | 內容 | 何時送、會不會響 |
|---|---|---|---|
| 🔴 要你處理 | `action` | 登入失效、排程失敗、等你上傳 | 立即，會響；同一件事一天一次（只有數字不同也算同一件） |
| 📈 市場即時 | `move`／`move_quiet` | 股價與成交量異動、財報毛利率下滑、總經數據與利率公布 | 立即；`move` 會響，一般上漲與反彈、類股連動、新增追蹤用 `move_quiet` 不響 |
| 📰 定時閱讀 | `read` | 盤前與週末摘要、收盤後 AI 分析、數據解讀、收盤策略 | 固定時段，不響 |
| 🗂 工作回報 | `log` | 每週維護、主張萃取、機會池審核、同業比較、LINE 已發出、貼文有人回覆 | 不單獨送；每晚 22:40 合成一則，不響 |

- 台北 00:00–07:00 全部不響，訊息照送。
- 每則最後有標籤（例如 `#市場即時`），在 Telegram 點它就只看那一類。
- 排程照舊送 `update`／`attention`：`attention` 一律是「要你處理」；`update` 依標題分到定時閱讀或工作回報（`_WORK`），標題含「待你／需要你」算要你處理。沒列到的標題算定時閱讀，不會消失。
- 工作回報存進通知歷史（kind＝`log`），網站鈴鐺只有擁有者看得到。存不進資料庫時改成立即送出。
- 前一晚沒送成的彙整，隔天會一起補上（最多回看 7 天）。
- 有排程失敗或沒按時跑，彙整第一行會列出名字（2026-12-25，[SCHEDULE_BOARD.md](SCHEDULE_BOARD.md)）。沒有回報、排程也都正常時不送。

```mermaid
flowchart TD
  R[雲端排程 update／attention] --> C{category}
  S[盤中警報、總經、摘要、社群、LINE] --> C
  C -->|action| D{今天講過同一件事？}
  D -->|是| X[不送]
  D -->|否| T1[🔴 立即，會響]
  C -->|move| T2[📈 立即，深夜不響]
  C -->|read| T3[📰 不響]
  C -->|log| H[(通知歷史 kind=log)]
  H -->|每晚 22:40 notice_digest| T4[🗂 合成一則，不響]
```

**新增會發通知的功能時**：從上表選一個 kind，不要自己加圖示或標頭；工作完成的回報一律用 `log`。

### 開發方法

1. 先用正式站的通知歷史統計各標題的筆數與時段，再定分類；分類規則是純函式，每個現有標題都有一個測試案例。
2. `tests/automation/test_notice_categories.py` 先寫失敗測試：分類、標頭、響不響、深夜、同一問題一天一次、送失敗會重試、資料庫斷線仍送得出去、彙整合併與補送。
3. 舊測試裡寫死的 `attention`／`news` 依新分類更新，內容斷言不變。
4. 指令：`poetry run python -m pytest tests/automation tests/market tests/social tests/line -q`。

## 運作方式
- 排程結束時呼叫 `POST /maya-sawa/market/notify`，帶 `X-Market-Agent-Key`（和寫分析同一把限縮金鑰，不另開權限）。
- body：`{"kind": "update" | "attention", "title": "...", "body": "..."}`
  - `update`：資料已存好。
  - `attention`：需要你處理，例如要登入、被擋、連續失敗。
- 後端用 `TELEGRAM_BOT_TOKEN` 呼叫 `sendMessage`，只送到 `TELEGRAM_CHAT_ID`。單向發送，沒有 webhook，也不讀任何訊息。
- 沒設定 token 或 chat id 時，介面回 `{"sent": false, "reason": "not configured"}`，排程不會失敗。
- 訊息內形似 token／金鑰的字串會被遮蔽，所以不要在 `body` 放憑證；`attention` 只寫「哪個排程、卡在哪」。

## 一次性設定
1. 手機 Telegram 對 `@BotFather` 傳 `/newbot`，取得 token。
2. Jenkins 新增兩個 Secret text：`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`（在資料夾 `vinskao`，與 `BLS_API_KEY` 同處）。
3. 對機器人傳一句話，再在本機執行 `scripts/telegram_chat_id.py`（token 由環境變數帶入）取得 chat id。
4. 重新部署：`Configure Telegram Notifications` 階段建立 k8s secret `telegram-notify`；缺憑證只會標 UNSTABLE，不擋部署。

## 排程怎麼用
每個排程在最後送**一則**彙整訊息（不是每檔一則，避免手機連續震動）：
- 成功：`update`，標題寫排程名稱，內文列更新了哪些標的／節點。
- 登入或權限問題：`attention`，寫哪個排程、哪一步。
- **代號自動補名稱（2026-10-28）：** 排程常只寫代號（`3008 賣→中立`）。`POST /market/notify` 轉發前用儀表板標的清單（持倉、自訂、AI 觀察）把代號補成「代號 名稱」（`3008 大立光 賣→中立`），Telegram 與網站鈴鐺都一樣。已寫名稱的不重複加；不在清單的代號、數字裡的數字（`3008.5`、日期、`2330天`）不動；同一代號對到兩個不同名稱（東京 6857 與台灣 6857）時不補。名稱讀取失敗就照原文送出。
測試：`tests/automation/test_telegram_notify.py`、`tests/market/test_market_ai_analysis.py::test_notify_endpoint_requires_agent_key_and_relays`。

## 台股個股籌碼深讀

台股收盤後由台股排程核算各檔現股籌碼並保存證據。Telegram 優先顯示最多兩檔的融資餘額、20 日增減、使用率及最新融券餘額，附下一交易日驗證條件與來源。融資明顯減少或融券降至個位數的標的優先，法人與集保僅在有重要變化時補充。零檔顯示「今日無籌碼深讀」。

```mermaid
flowchart TD
  A[當值台股例程讀取行情與籌碼歷史] --> B[按交易日核對法人、資券與股權]
  B --> R[Gemini 複核個股證據與替代解釋]
  R --> C[核對原始資料 儲存各檔分析並讀回]
  C --> D[依硬門檻選出零至兩檔]
  D -->|有入選| S[Gemini Google Search 找官方原文]
  S --> V[核對代號、日期、單位和數字]
  V --> E[合併並檢查字數]
  D -->|零檔| E
  E --> F[既有通知端點]
  F --> G[Telegram]
  F --> H[網站鈴鐺]
```

## 開發方法

1. 兩班共用 [台灣現股籌碼指南](../routines/guides/taiwan-stock-chips.md)。取證時使用日線與股權歷史，依實際資料區間核算。週集保與日資料各標截點。
2. `POST /market/stock-chip-search` 由雲端代理附上既有 `X-Market-Agent-Key`，服務沿用部署環境的 `GEMINI_API_KEY`。整輪一次、最多兩個代號。回應僅供例程查原始資料，額度不足或沒有搜尋來源時沿用已核實數據，空欄標「無資料」。
3. 通知每輪一則、內文目標 900 字元，每檔最多五行。超過傳送保護上限時保留完整前置行並標出省略，不切斷末尾來源連結。網站鈴鐺沿用原始通知內文。
4. 用 `poetry run python -m pytest tests/automation/test_routine_prompts.py tests/automation/test_telegram_notify.py tests/market/test_stock_chip_search.py -q` 驗證兩班提示、Telegram 長度與來源連結、Gemini 無來源／無憑證回退。推送 `main` 後由例程讀取新版提示。等服務部署後檢查搜尋端點，再核對首則正式通知的日期、字數與入選依據。
5. 日報寫入前以同一端點的 `evidence` 模式送出每檔已核對證據，一次最多兩檔。Gemini 用所附資料作第二意見，例程核對原文、採用或撤下推論，保留替代解釋與次日反證。缺 Gemini 時沿用同一取證規則，公開分析標註缺口。原本的 Google Search 模式用於 Telegram 找原始資料。複核每日上限 `STOCK_REVIEW_DAILY_LIMIT`（預設 10（2026-12-08 由 40 調降以省費用），台北日、每個 pod 各自計數），超過回 `limited`，避免用光與新聞摘要等共用的 Gemini 額度。回覆超過 3500 字元時保留整行並標「已截斷」，同時寫警告日誌，不再整段捨棄。

## 排程 token 用量記錄（費用第二軸）
- 排程（Claude Code 雲端 routine）可匯出 OpenTelemetry 指標：`POST /maya-sawa/otel/v1/metrics`（OTLP http/json）。
- 驗證：排程的網路代理會自動加上 `X-Market-Agent-Key`（和寫分析同一把），所以排程環境**不需要放任何新密鑰**。通過後用量以 `claude-routine` 記入 `/ai-usage`；本機 Claude Code 仍是 `claude`（需 ingest token）。
- 排程要設的環境變數（非機密）：`CLAUDE_CODE_ENABLE_TELEMETRY=1`、`OTEL_METRICS_EXPORTER=otlp`、`OTEL_EXPORTER_OTLP_PROTOCOL=http/json`、`OTEL_EXPORTER_OTLP_ENDPOINT=https://tymultiverse.cc/maya-sawa/otel`。
- 首頁報酬率圖的第二軸只加總 `claude-routine`。
- 測試：`tests/infrastructure/test_otel_usage.py`。

## 通知歷史（網站鈴鐺）與頻道貼文清單（2026-10-27）

**通知歷史。** `POST /market/notify` 除了送 Telegram，也會把同一則（已遮蔽疑似金鑰的字串）存進 `maya_sawa_market_notification`，
只保留最新 500 則。即使 Telegram 沒設定，也會存；存失敗只記 log，不影響 Telegram。
`GET /market/notifications?limit=100`（`limit` 最多 200）回傳最新在前的清單，誰看得到什麼由伺服器決定（2026-12-25 使用者指示）：

| 誰 | 看得到 |
|---|---|
| 擁有者（登入且有管理角色） | 全部歷史，包含工作回報與「要你處理」 |
| 登入的一般帳號 | 只有這次造訪開始後的「定時閱讀」；最久 24 小時，沒帶 `since` 就是空的 |
| 沒登入 | 同上，但拿掉說出持股的內容：標題是持股的整段（盤前摘要的「持股與觀察清單」「持股公告」），其他段落只拿掉那一行 |

```mermaid
flowchart LR
  B[鈴鐺] -->|這個分頁開始的時間 since| A{擁有者？}
  A -->|是| H[全部歷史]
  A -->|否| V[since 之後、最多 24 小時]
  V --> C{分類是定時閱讀？}
  C -->|是| L{有登入？}
  L -->|有| S[顯示原文]
  L -->|沒有| M[拿掉說出持股的內容再顯示]
  C -->|工作回報、要你處理| X[不給]
```

持股的規則見 [PUBLIC_API.md](PUBLIC_API.md)，程式是 `holdings_visibility.visitor_message`；「外資持股」「大戶持股」這類籌碼用語照常顯示。
以前是「第一次造訪之後」全部累積，舊訪客因此看到 84 則未讀；而且只靠瀏覽器帶時間，直接開網址就讀得到全部。
擁有者的已讀狀態存在帳號裡（`NOTIFICATION_RECEIPTS.md`），訪客的留在瀏覽器。

**頻道貼文出現在研究報告清單。** `list_reports` 會附上每個 Telegram 頻道最新 10 則「已有主張」的貼文
（`COLLECTOR_LISTED_PER_CHANNEL`）；沒有主張的貼文（廣告、閒聊）不列，更舊的貼文仍在資料庫，主張照常供分析引用。
這些貼文沒有 PDF，卡片改顯示「頻道貼文」與原貼文連結。

## 排程用量自我回報（2026-10-28，取代 OpenTelemetry 路徑）

首頁報酬率圖的「費用線」讀 `claude-routine` 的用量。先前用環境變數讓雲端 Claude Code 匯出 OpenTelemetry，實測從沒有資料進來，改成排程自己回報：

1. 排程最後一步執行倉庫裡的 `maya_sawa/public_scripts/report_routine_usage.py "<標籤>"`。雲端工作階段會把每則訊息的用量寫進
   `~/.claude/projects/*/<session>.jsonl`，腳本把每個模型的 input / output / cache 建立 / cache 讀取加總（同一則訊息只算一次）。
2. 腳本 POST 到 `POST /market/routine-usage`；寫入 key 由雲端環境的代理自動加，腳本不碰金鑰、不輸出對話內容。
3. 後端用 `services/routine_cost.py` 估算費用（Claude 沒有公開的逐筆價格，費率由本站已記錄的 Claude Code 成本回推：Opus 5.5 約輸入每百萬 $1.46、
   Sonnet 5.5 約 $1.18，輸出 5 倍、cache 建立 1.25 倍、cache 讀取 0.1 倍；是估算），再轉給用量服務（`PUBLIC_TYMB_URL` / `AI_USAGE_INGEST_TOKEN`），記為 `claude-routine`。
4. 端點如實回報下游有沒有收下（`{"recorded": n, "failed": {...}}`），腳本據此印出「usage reported」或「usage not recorded」。

要點：
- **預設網址是 `https://tymultiverse.cc/maya-sawa/market/routine-usage`。** 2026-11-02 經過兩步：當天先發現兩個每日排程都印
  `usage not reported: URLError`、費用線沒有資料，原因是雲端環境的 network secret 與允許網域當時只設了已棄用的
  `peoplesystem.tatdvsonorth.com`，`tymultiverse.cc` 被代理擋下（403）；腳本因此一度改指 peoplesystem。之後換 agent key，
  環境的 network secret 改成只給 `tymultiverse.cc/maya-sawa/`，peoplesystem 被擋（`Tunnel connection failed: 403 Forbidden`，
  審核排程的實際紀錄），預設網址改回 `tymultiverse.cc`。失敗訊息會帶原因（`HTTPError 403`、`URLError: <原因>`），不含任何金鑰。
  在別的環境（例如本機）執行時用 `ROUTINE_USAGE_URL` 覆寫。測試：`tests/automation/test_routine_usage.py`（先紅後綠）。
  **已知缺口：** 雲端環境實際回報成功，要等部署後的下一次排程才能確認。
- **腳本必須在排程的倉庫目錄裡執行**。排程要在 `sources` 附上 `Vinskao/maya-sawa`。從網路下載再 `| python3` 會被雲端的安全分類器擋下（「從外部下載並執行程式碼」），
  所以 `GET /market/routine-usage.py` 雖然存在，排程不該用它。
- 腳本放在套件目錄 `maya_sawa/public_scripts/`，不能放 `scripts/`：Docker 映像用 `.dockerignore` 排除了 `scripts/`。
- 每週文章排程沒有寫入金鑰（也不該有），所以它的用量不會被記錄。
- 2026-10-28 實測：一次性測試排程回報成功，資料庫出現 `claude-routine`、`claude-sonnet-5-5`、約 66k token、$0.024。

## 財報毛利率警示（規則式，不經 AI）

`services/earnings_alerts.py`：MOPS 迴圈（每小時，有新資料時每 10 分鐘）偵測到持股／自訂標的／觀察清單的**新財報（公布日 7 天內）**後，
立刻比較毛利率並送 `attention`：

```mermaid
flowchart LR
  MOPS[_mops_loop 每小時] --> Ev[_fire_recent_analysis_events]
  Ev -->|financial_report ≤7 天| W[_warn_margin_drops]
  W --> R{margin_alert}
  R -->|比上季降 ≥2 點 或 連兩季下滑| T[Telegram attention]
  R -->|否| Q[不通知]
  Ev --> A[台股 AI 分析排程（另一條，不變）]
```

- 門檻：`GROSS_MARGIN_DROP_PP = 2.0`（百分點）；只判斷最新一季。
- 去重：每檔每個財報期間只通知一次（`AutomationStore`，日期 1970-01-02）；未設定 Telegram 或送失敗會釋放，下一輪重試。
- 範例：`4979 聯亞 毛利率下滑（2026Q2）／毛利率 58.6% → 55.0%，比上一季降 3.6 點`。


## 持股重大訊息與台股晚班保底（2026-12-08）

2026-12-07 穩懋（3105，觀察名單）15:09 公布自結損益。當晚 21:15 台股班遇到 maya-sawa 502（換 OKE 節點）讀不到清單就放棄；隔天 08:00 盤前摘要有抓到這則上櫃公告，但「持股與觀察清單」交給 Gemini 摘要成族群題材，穩懋被吃掉。三道保護都在 `maya_sawa/services/watchlist_disclosures.py`：

```mermaid
flowchart TD
  F[TWSE／TPEx 每日重大訊息] --> M{名單內且是重大類別？<br/>自結、財務、營收、注意交易、澄清、處置…}
  M -->|是，新的一則| E[立刻觸發台股事件模式分析<br/>只更新該檔並發 Telegram]
  M -->|是| P[08:00 盤前摘要最上方<br/>📌 持股公告（原文）不經 Gemini]
  R[21:15 台股晚班] --> W{22:30 今晚有寫入？}
  W -->|沒有| C[自動補跑一次]
  C --> A{23:30 仍沒有？}
  A -->|是| T[Telegram attention]
```

- 公告每則只觸發一次（`maya_sawa_market_routine_fire` 記 `disclosure:<hash>`）；觸發失敗會在下一輪（約 20 分鐘）重試。
- 補跑與告警各記 `taiwan:catch-up`、`taiwan:catch-up-alert`，每晚各一次；午夜後重啟仍算前一晚。
- 排程讀清單遇 502 改為每 60 秒重試、最多 15 分鐘。
- 測試：`tests/market/test_watchlist_disclosures.py`。
