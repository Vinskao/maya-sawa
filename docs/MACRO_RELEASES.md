# 總經公布即時通知（第一期）

`maya_sawa/services/macro_releases.py`：央行利率決策與美國重大數據一公布，幾秒內送 Telegram（📢）並存一份到網站小鈴鐺。
全部來自官方來源、不經 AI；AI 排程仍負責之後的深度解讀。

```mermaid
flowchart LR
  subgraph 官方來源
    FED[Fed RSS]; ECB[ECB RSS]; BOE[BoE RSS]; BOJ[BoJ RSS]; CBC[台灣央行 RSS]; BEA[BEA RSS]; BLS[BLS API]
  end
  L[MacroReleaseMonitor 每 5 秒一輪] -->|各來源依自己的平時／公布時段頻率| 官方來源
  官方來源 --> M{標題是決策？且 12 小時內}
  M -->|是| S[從聲明擷取決策句（規則式）]
  S --> D{AutomationStore 去重}
  D -->|第一次| T[Telegram 📢 + 小鈴鐺]
  BLS -->|08:20 基準、08:29:45–08:33 每 15 秒| N[計算 CPI 年增／月增、非農、失業率] --> D
```

| 來源 | 比對標題 | 摘要 | 平時 | 公布時段（當地時間）|
|---|---|---|---|---|
| Fed | issues FOMC statement | 擷取 "The Committee decided to … federal funds rate … percent" | 2 分 | 週三 13:59–14:20 紐約，每 5 秒 |
| ECB | Monetary policy decisions（**待真實決策日驗證**）| "The Governing Council decided to …" | 5 分 | 週四 14:14–14:35 法蘭克福，每 10 秒 |
| BoE | Bank Rate maintained/increased/reduced | 標題本身 | 5 分 | 週四 11:59–12:20 倫敦 |
| BoJ | Statement on Monetary Policy | 標題＋連結 | 5 分 | 平日 11:30–13:30 東京，每 20 秒 |
| 台灣央行 | 理監事聯席會議決議（排除議事錄）| feed 內文的重貼現率句 | 30 分（feed 1.7 MB）| 3/6/9/12 月週四 15:59–16:30 台北 |
| BEA | GDP…／Personal Income and Outlays（排除州郡）| 標題＋連結 | 10 分 | 平日 08:29–08:40 紐約 |
| BLS | API 5 個序列 | CPI 年增（含前值）、核心 CPI、季調月增、非農增減、失業率 | — | 平日 08:29:45–08:33 紐約 |

台北時間對照：美國 08:30 數據＝夏令 20:30／冬令 21:30；FOMC＝夏令 02:00／冬令 03:00。

## 開發方法與注意
- 純函式都有測試（`tests/market/test_macro_releases.py`）：feed 解析、決策標題比對、擷取句、新鮮度、時段、BLS 計算、去重。
- BLS 無金鑰每天 25 次：基準 1 次＋時段內 13 次。設 `BLS_API_KEY`（免費註冊）可提高額度。08:20–08:29 沒跑到基準（例如剛好重啟）當天就不發 BLS，避免把舊數據當新的。
- 前一年同月缺值（例如 2025-10 CPI 因停擺未公布）就不寫年增率，不推估。
- 去重 key 存在 `maya_sawa_market_routine_fire`（日期 1970-01-03）；Telegram 失敗會釋放，下一輪重送。沒有日期的 feed 項目第一輪只當基準不發。
- 第二期：公開資訊觀測站重大訊息、SEC 8-K；第三期：一般新聞 + Gemini Flash 摘要（已決定用 Gemini）。

## 公布後解讀（2026-12-04）

數字快訊只說「公布了什麼」。`maya_sawa/services/macro_interpretation.py` 在 BLS 快訊送出後等 3 分鐘，再送一則「📊 美國就業報告解讀／美國 CPI 解讀」，格式固定兩段：
一、數據本身代表什麼（三個重點：結論與預期差、兩份調查口徑或核心與整體的差異、薪資或黏著分項的通膨含意）；
二、對下次 Fed 利率會議與今晚美股的啟示（情境判斷、短線解讀、隱藏風險，都要寫日期）。

```mermaid
flowchart LR
  B0[08:20 基準：27 個 BLS 序列] --> K[(前月水準)]
  B1[08:30 公布：同一批序列] --> A[數字快訊 📢]
  A -->|送出成功| W[等 3 分鐘讓期貨反應]
  K & B1 --> F[事實：預期差、前兩月修正、分產業、勞參率、兼職、時薪／CPI 分項]
  W --> R[Yahoo：標普與那指期貨、費半、10 年債、美元]
  C[(行事曆：預期值、兩週內 FOMC／CPI)] --> P
  F & R --> P[解讀提示]
  P --> G{Gemini＋Google 搜尋}
  G -->|429 或失敗| G2[Gemini 不搜尋] --> K2{數字都在事實裡？}
  K2 -->|否，重寫一次；仍錯就刪那幾行| T
  K2 -->|是| T
  G --> T[Telegram 📊＋小鈴鐺，每次公布一則]
```

### 開發方法
- 2026-12-25：提示改成 600–900 字、每個重點的標題就是結論，附 ✗／✓ 範例；規則走 systemInstruction，事實走 contents。不能搜尋時用另一版提示，不提搜尋、不寫談話與市場定價，並由程式核對數字（`gemini_text.py`，見 [NEWS_DIGEST.md](NEWS_DIGEST.md)）。模型沒有換。
- 數字只來自 BLS、行事曆與 Yahoo，提示明令不得編造數字或日期；搜尋到的背景（官員談話、利率定價）要寫出是誰、何時說的。不給買賣指令，可以寫風險提醒。
- 政策背景來自本站 FRED 序列（`policy_facts`）：目前聯邦基金利率區間、上次調整日期與方向、2 年／10 年美債、平衡通膨率、密大通膨預期。2026-12-04 試跑時搜尋額度 429，模型自己假設「降息路徑」，所以提示規定升息或降息只能依這些事實判斷。
- 前值修正 = 08:20 基準與公布後同一月份「月增減」的差；基準沒跑到（例如重啟）就不寫修正，其他照常。
- 額外序列跟原本的 5 個放在同一個請求，所以需要 `BLS_API_KEY`（沒有金鑰時只抓原本 5 個，解讀只剩標題數字）。
- 純函式測試：`tests/market/test_macro_interpretation.py`（修正、分產業、勞參率、兼職、時薪、CPI 分項、期貨反應、預期值、提示結構、去重）。
- 去重 key `bls-interpretation:{jobs|cpi}:{period}`；Telegram 失敗會釋放，但解讀只在快訊當下排程一次，不會自動重試。

## 金額由程式換算成中文單位（2026-12-25）

`GET /market/dashboard/macro` 的金額與人數另附 `valueZh`、`previousZh`、`changeZh`（`services/chinese_amounts.py`）。起因：五大雲端業者資本支出是 230.42「USD billion」，總經評論卻連續二十版寫成「230.42 億美元」，少了十倍；正確是 2,304 億美元。AI 不再自己換算單位。

```mermaid
flowchart LR
  DB[指標表與快取] --> M[market_macro.get] --> Z[with_chinese_amounts] --> A[valueZh 等欄位] --> W[AI 撰稿直接引用]
```

同一天修正持股摘要：只以期貨持有的股票沒有新的現股報價，舊快照（台積電 12/11、台達電 12/4）蓋掉了較新的官方收盤價。報價日早於最後一個官方收盤日時，現在改用官方收盤價。

開發方法：新單位加在 `_UNITS`，先在 `tests/market/test_chinese_amounts.py` 補一列實際數值；不是金額的單位（百分比、點數）回傳 `None`，欄位不會出現。
