# 盤前公告與每日美股市場新聞

`maya_sawa/services/news_digest.py`：持股、自訂標的、AI 觀察清單的公司公告與新聞，每天兩次整理成一則 Telegram（📢）並存到小鈴鐺。
總經公布（央行決策、CPI、非農）走即時通道，見 [MACRO_RELEASES.md](MACRO_RELEASES.md)。

| 場次 | 時間 | 範圍 | 來源 |
|---|---|---|---|
| 台股盤前 | 平日 08:00 台北 | 台股市場與 4 碼持股 | 鉅亨網台股新聞、Google News RSS、證交所／櫃買中心「每日重大訊息」OpenAPI |
| 美股新聞 | 每天 08:00 紐約（台北冬令 21:00／夏令 20:00）| 美股大盤與海外持股（例如 6857-JP，用公司名稱搜新聞）| WSJ Markets RSS、Google News RSS、SEC EDGAR 8-K |

每個平日都有早晚兩場。持股消息看過去 24 小時。兩場的大盤新聞優先採用當日窗口，安靜時附上近三日最新一則及日期。

```mermaid
flowchart LR
  T[每分鐘檢查 due_session] -->|08:00 台北／08:00 紐約| C[collect：targets 持股＋自訂＋觀察]
  C --> TW[TWSE/TPEx 重大訊息<br/>鉅亨網 stock 標記]
  C --> US[SEC 8-K 附 item 意義<br/>Google News 去除持股異動垃圾]
  T -->|美股每天含週末| N[WSJ Markets 與 Google News]
  T -->|台北平日早上 08:00| M[鉅亨網台股新聞與 Google News]
  N & M --> L[篩選日期和連結，去重後放在摘要最上方]
  TW & US --> P[每檔最多 8 則，公告優先、標題去重]
  P --> G{Gemini Flash<br/>GEMINI_API_KEY}
  G -->|成功| S[每檔一行：利多／利空／中性＋重點]
  G -->|失敗或無金鑰| F[改列標題]
  S & F --> D[deliver：AutomationStore 每場每天一次] --> TG[Telegram 📢 + 小鈴鐺]
  L --> D
```

## 開發方法
- Gemini 只根據給它的公告與新聞寫摘要，不推測股價、不給買賣建議（`build_prompt`）。模型可用 `NEWS_DIGEST_GEMINI_MODEL` 改，預設別名 `gemini-flash-latest`（2.5-flash 已於 2026-11-28 下架）；503／404／逾時依序改用 `GEMINI_FALLBACK_MODELS`，429 額度用完就停。
- SEC 拒絕瀏覽器樣式的 User-Agent，用 `SEC_USER_AGENT`（預設 `maya-sawa research bot`，不帶個人 email）。每次請求間隔 0.2 秒。
- 美股每日推送，週末使用「美股週末新聞摘要」。市場新聞用公開 RSS，無需額外憑證，並與持股查詢及 Gemini 分開收集。所有新聞來源都缺資料時在摘要標明，逐來源錯誤與選入數量可在日誌查核。
- 先用週末排程及持股、AI、單一 RSS 同時失敗的測試重現，再驗證剩餘 RSS 的新聞和連結仍會送入 Telegram 摘要。執行 `poetry run python -m pytest tests/market/test_news_digest.py -q`。推送後核對 OKE 部署版本，從 pod 試讀兩個 RSS，再查產出的訊息。
- 早場也沿用附連結新聞流程。鉅亨網大盤消息可無個股代號，早場在持股清單空白且 Google News 不可用時仍可採用這些消息。回歸測試同時核對平日的早晚兩個觸發時間。
- 同一個 pod 每場只收集一次（不會在 15 分鐘時段內重複叫 Gemini）；多 pod 由 `news-digest:{tw|us}` + 當地日期去重。
- 解析器都是純函式並有測試：`tests/market/test_news_digest.py`（真實欄位名，例如證交所的「主旨 」有尾端空白、民國日期）。
- AI 排程的深度解讀不變；之後可以改讓排程讀這份摘要，而不是自己搜尋。

## 大盤回顧（Gemini＋Google 搜尋）
持股與觀察清單沒消息時摘要不能是空的，所以每場最前面先放「📈 大盤回顧」：`market_brief_prompt` 交給 Gemini 並開 `google_search` 工具（`gemini_summary(..., search=True)`），
美股場寫最近一個交易日三大指數與費半收盤（點位、漲跌、週線、假期註明）、重點個股與原因、盤前期指、接下來的觀察重點；台股場寫加權指數與三大法人、昨晚美股與台積電 ADR、重點個股、本週觀察重點。
規則：只寫搜尋到的數字、不給建議、15 行內。Google 搜尋額度用完（429，2026-11-28 實測）時改用 Yahoo 收盤（三大指數、費半、台積電 ADR、VIX／加權指數，含本週漲跌）＋ Google News 市場標題，交給 Gemini（不開搜尋）整理；Gemini 也失敗就直接列報價與標題。美股摘要標題固定使用場次名稱。

## 經濟數據預告
每則摘要最上面先列「📅 未來 24 小時經濟數據（台北時間）」，來源是 `maya_sawa_macro_events`（FRED 公布日期＋Finance Calendar 預期值，`market_macro.py` 寫入）。
台北 08:00 那則就會預告當晚 20:30／21:30 的美國數據；同一筆數據兩個來源都有時只列一次，優先用有預期值的那筆（`upcoming_events`）。
限制：行事曆只涵蓋 `FRED_RELEASES` 與 Finance Calendar 篩出的項目；Finance Calendar 失效（401）或 FRED 額度用完時可能漏列，例如 GDP、PCE。

2026-11-29 測試摘要的備用路線出現憑空內容（「8 月就業數據」「Fed 升息」「關稅方案」都不在資料裡）。現在備用提示只准用報價、標題與 `scheduled_events_block`（行事曆一週內已排定事件，`load_events(now, 8)`）；「接下來的觀察重點」沒有已排定事件或標題明列的事件就整項省略，個股沒有原因不列。輸出一律經 `plain_text` 去掉 `**` 並把項目符號換成「・」（Telegram 不渲染 markdown）。

## 題材搜尋與固定關注（2026-12-03）
逐檔新聞只看持股、自訂與研究觀察清單，大會發表（例如 AWS re:Invent）這類一次影響多檔的消息，沒有任何一檔會點名它，只有 Gemini 的大盤回顧剛好提到才會出現。所以 `collect` 另外跑 `TOPICS` 的 Google News 搜尋（台股場：AWS re:Invent、太空資料中心、AI 機櫃電源，中文；美股場：AWS re:Invent、space data centers，英文，近一天），標題以「題材·名稱」進「持股與觀察清單」區塊，由同一個摘要提示整理。
`ALWAYS_FOLLOWED_TW`（目前只有 2301 光寶科）不管清單怎麼變都會進台股場的公告與新聞比對：它是機房電源櫃與低軌衛星電源的代表股，但不在任何持股或觀察清單裡。
限制：只有每天台北與紐約 08:00 兩場，盤中突發不會即時通知；要加題材或固定關注股，改 `TOPICS`／`ALWAYS_FOLLOWED_TW` 並補測試。

2026-12-06：美股場加固定題材「Cybersecurity stocks」（用 CrowdStrike、Palo Alto Networks、Zscaler、Fortinet、SentinelOne、Cloudflare 的公司名搜尋）。原因：資安只剩產業分組自動題材，搜尋字是分組名稱 `IT services and cybersecurity`，只找到泛資安新聞（銀行暫停網銀、TSA 倡議），Palo Alto 單日漲 14%、資安股大漲都沒進摘要。分組名稱是給台股供應鏈用的，美股要追的族群要用個股名稱另開固定題材。

### 題材自己長出來（2026-12-03 第二版）
固定題材只涵蓋我們事先想到的事，所以 `collect` 另外加兩路，都不需要改程式：
1. **族群題材**（`derived_topics`）：每個產業分組（`market_industry_db.list_groups()`，也就是研究與持股在用的族群）各跑一個 Google News 搜尋，標題以「題材·族群 名稱」進摘要，最多 `MAX_DERIVED`（12）個，已被固定題材涵蓋的跳過。新增族群或持股，隔天就有它的題材。
2. **每日探索**（`discover_topics`）：每場摘要請 Gemini 加 Google 搜尋，回答過去 24 小時有哪些會議、發表、政策可能影響台股 AI／半導體／電源散熱／光通訊／太空衛星供應鏈，排除已追蹤的題材，輸出最多 3 筆 JSON `{label, query}`。`parse_discovered` 只收乾淨的（標籤 ≤40 字、關鍵字 ≤80 字、不含網址、不重複），再用 `query` 跑 Google News，標題以「題材·新發現 標籤」進摘要，讀者一眼看得出是系統新找到的。
限制：探索用 Gemini 搜尋額度（2026-11-28 用完過）；沒有金鑰、額度用完或 Gemini 當機時自動略過，其餘題材不受影響。探索只看標題層級，相關性靠摘要提示判斷，所以最多 3 筆、且標明「新發現」。

## 探索改讀當天標題，不用搜尋額度（2026-12-03 第三版）

2026-12-03 實測：Gemini 的 Google 搜尋（grounding）回 429 額度用完，但不帶搜尋的一般呼叫只是偶發 503。所以「每日探索」改成：
先收固定題材與族群題材的標題，再把當天所有標題交給 Gemini（`search=False`）挑出還沒追蹤的事件，產生最多 3 個「新發現」題材，再抓一輪。
只依標題判斷、不能編造；沒金鑰、沒標題、額度或服務故障就安靜回空，不影響摘要。OpenAI 金鑰目前沒有額度，不能當備援。

## 美股盤前口播

```mermaid
flowchart TD
    T["美東平日 08:00"] --> F["前一個美股交易日收盤、台北時間行事曆與選讀新聞"]
    F --> R["精簡閱讀版"]
    F --> S["口播稿及朗讀格式檢查"]
    R --> D["既有 Telegram 去重"]
    S --> D
    D --> A["共用字元帳本和 Azure Speech 主播"]
    A -->|成功| U["Telegram 播客音檔與閱讀版"]
    A -->|語音不可用| X["Telegram 閱讀版"]
```

## 開發方法

- 沿用美東 08:00 的美股盤前排程與通知去重，以台北日期標示當集。以同一批結構化收盤與行事曆產出閱讀和口播版本，排除當日即時日線和不同收盤日期的行情。選讀新聞摘要不可用時，照常提供行情和日程。
- `NEWS_DIGEST_PODCAST_ENABLED=true` 開啟平日美股雙稿。沿用每日精讀 Azure 設定、主播和月字元帳本。只有在取得既有通知去重記錄後才合成。格式檢查、額度、合成或上傳失敗時以純文字送出。
- 成品送到既有 Telegram 私人聊天。Spotify RSS 每日精讀另有審核與發佈流程。
- 測試使用 `poetry run python -m pytest tests/market/test_premarket_podcast.py tests/market/test_news_digest.py tests/automation/test_telegram_notify.py -q`。部署後第一輪確認 Telegram 收到同一則附音檔的文字和當集日期。

## Gemini 搜尋額度（2026-12-04）
一直 429 的原因不是用量：免費方案的 Gemini 3 系列（`gemini-flash-latest`）官方定價頁寫 Google 搜尋「Not available」。
2026-12-04 已把「Gemini Project」綁上 Google Cloud 帳單帳戶，升級為付費方案：每月 5,000 次搜尋免費（Gemini 3 以上共用），之後每千次 14 美元、每日上限 1,500 次；一次請求可能觸發多次搜尋，逐次計費。
本站用量約每月 185 次請求（盤前摘要每天 2 次、AI 曝光每週一 20–30 次、總經解讀偶爾），估計 400–900 次搜尋，在免費額度內。綁定後當晚在 pod 試一次搜尋成功（抓到 11 月非農預期 +9 萬）。

## 盤前併入外資與投信期貨動向（2026-12-06）

TAIFEX 公布後**不另外推播**，保留到美東 08:00 的美股盤前那一則，附在「接下來的數據」之前。重點是「比較」而不是純數字：外資與投信各自寫出買超或賣超，並說比前一日多買／少買／多賣／少賣（由買轉賣、由賣轉買另寫），以及高於或低於近五日平均，最後註明兩邊同步買超、同步賣超或分歧。口播稿不念口數，只念比較結果。

```mermaid
flowchart LR
    H[("market_history_db TXF taifex:futures-institutional")] --> D["foreign_flow.describe"]
    D --> S["premarket_podcast.scripts flow 參數"]
    S --> R["閱讀版 + 口播稿"]
```

- 資料最新一天距今超過 4 天或讀取失敗時略過這一段，其餘照常。
- 判斷不設「大買」門檻；兩邊都 > 0 為同步買超，都 < 0 為同步賣超，其餘為分歧。
- 測試：`poetry run python -m pytest tests/market/test_foreign_flow.py tests/market/test_premarket_podcast.py -q`。

## Gemini 寫得更好，但不換模型（2026-12-25）

模型維持最便宜的 `gemini-2.5-flash-lite`（使用者 2026-12-14 決定）。品質改由提示、資料與程式檢查來提升，共用工具在 `maya_sawa/services/gemini_text.py`。

```mermaid
flowchart TD
  R[規則＋✗／✓ 範例] -->|systemInstruction| G[Gemini 2.5 Flash-Lite]
  D[標題、報價、行事曆] -->|contents| G
  G --> K{數字都在資料裡？<br/>單位換對？}
  K -->|是| O[送出]
  K -->|否| X[點名錯誤，重寫一次]
  X --> K2{還有錯？}
  K2 -->|否| O
  K2 -->|是| L[刪掉有錯的那幾行]
  L --> O
```

| 文字 | 以前的問題 | 現在 |
|---|---|---|
| 持股與觀察清單（`holdings_summary`） | 規則和外部標題混在同一段；沒有範例 | 規則走 `systemInstruction`；一好一壞的範例；數字逐一核對 |
| 大盤回顧，不能搜尋時（`market_facts_prompt`） | 沿用搜尋版的五段，要求期指、三大法人、成交量，但資料裡沒有，只能編或寫空話 | 另一份提示，只要求手上有的收盤、標題與已排定事件 |
| 美股盤前節目的「市場消息」（`premarket_news`） | 只看 3 則標題，常常都在講同一個指數；寫太長或符號不能念時，整段無聲消失 | 看 15 則；太長、少句號、有不能念的符號，都先退回重寫一次 |
| 總經公布解讀（`interpretation_prompt`） | 40 行、沒有範例；不能搜尋時仍叫它引用搜尋結果 | 600–900 字，標題就是結論；無搜尋版不提搜尋，並核對數字 |
| 台股第二意見（`analyze_stock_chips`） | 一段長文，常超過上限被截斷 | 固定五行；不在輸入裡的數字列在最後請主筆核對，不刪除 |

- **數字核對（`unsupported_numbers`）**：把「數字＋單位」換成同一個大小再比，所以 `$230.4 billion` 寫成「2,304 億美元」會過，寫成「230.4 億美元」會被點名。四捨五入可以；百分比只和百分比比；年份、月份、10 以下的家數與指數名稱（標普 500）不查。
- **只多花一次呼叫，而且只在有錯時**。第二次還錯，就刪掉那幾行；全部刪光就回到原本的備援（改列標題）。
- 回答被字數上限截斷（`finishReason: MAX_TOKENS`）時不採用，改由備用模型寫。
- 開搜尋的版本不核對數字，因為數字來自網頁，程式手上沒有原文可比。

**開發方法**：先改 `tests/market/test_gemini_text.py`（數字與單位的正反例、退回重寫、刪行、規則與資料分開送），再改提示。新增一段 Gemini 文字時，用 `with_data(規則, 資料)` 組提示、用 `write_checked` 呼叫，規則裡放一好一壞的範例並標明「只學寫法」。本機沒有 Gemini 金鑰，實際文筆要看上線後的下一次摘要。
