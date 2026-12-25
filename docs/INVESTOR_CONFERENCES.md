# 法說會紀錄與簡報重點

`maya_sawa/services/investor_conferences.py` 把追蹤中台股（持股、自訂、AI 觀察清單與 `ALWAYS_FOLLOWED_TW`）的每一場法說會存進 `maya_sawa_investor_conferences`，並請 Gemini 讀簡報 PDF 寫成重點。
原因：事件清單（集保 IR 平台）只列「即將舉行」的法說，開完就消失，分析與社群貼文因此說不出「上次法說公司怎麼講」（2026-12-04 3081 貼文只寫營收成長，沒有背書事件）。

```mermaid
flowchart LR
  S[每天 07:05、19:05 台北] --> T[追蹤中台股代碼]
  T --> M[MOPS 歷年法說會 ajax_t100sb02_1<br/>今年＋第一次加去年]
  M --> P[parse_history：日期、地點、擇要（刪會議網址與密碼）、中英文簡報檔名、是否季度說明]
  P --> DB[(maya_sawa_investor_conferences)]
  DB --> Q[還沒讀過簡報的場次（每輪最多 6 份）]
  Q -->|同一份簡報已讀過| R[沿用重點]
  Q --> D[下載 mopsov /nas/STR/ PDF] --> G{Gemini 讀 PDF}
  G -->|成功| DB
  G -->|額度或故障| X[停止，下一輪再讀]
  DB --> API[GET /market/conferences/{code}<br/>reference＝最新有重點的一場]
  API --> RT[台股／美股 AI 排程：【給讀者】寫出背書事件]
  RT --> SOC[Birch 社群貼文]
```

## 開發方法
- 來源是公開資訊觀測站舊站 `mopsov.twse.com.tw`（新站 `mops.twse.com.tw` 直接呼叫會被安全頁擋下）。表單參數 `encodeURIComponent=1&step=1&firstin=1&off=1&TYPEK=all&co_id=&year=`（民國年），請求間隔 1.5 秒。
- 「擇要訊息」常夾線上會議網址、活動碼與密碼，`public_summary` 會整句刪掉再存；簡報下載網址是 `https://mopsov.twse.com.tw/nas/STR/{檔名}`。
- 簡報重點只根據 PDF，`deck_prompt` 禁止推測股價與給建議。同一份簡報在多場券商論壇重複使用時直接沿用（`known_points`）。
- `reference` 優先選最新一場「已有重點」的法說；`resultsCall` 用擇要裡的「第 N 季／上半年／全年＋營運／財務」判斷是不是季度說明。
- 測試：`tests/market/test_investor_conferences.py`，固定檔 `tests/fixtures/mops/t100sb02_1_3081_114.html` 是 3081 民國 114 年的真實回應。
- `routines/guides/reader-post.md` 第 4 節規定【給讀者】必須寫背書事件，台股先讀這個 API；四份 `routines/market-*.md` 都讀這一份。

## 限制
- 只涵蓋上市櫃台股；日韓與美股的財報電話會議還沒有入庫，排程改用公司正式文件。
- 簡報是圖片掃描或超過 18 MB 時不會有重點，API 會回「簡報尚未整理」，排程改用季報或月營收。
- Gemini 額度用完（429）當輪停止，下一輪再補。

## 簡報重點的寫法與核對（2026-12-25）

拿 10 份已發布的重點和原始 PDF 比對，找到四種問題，全部會被 AI 分析與社群貼文引用：5388 把簡報的「約美金 $1.7 BN」寫成 1.7 億美元（差十倍）、同一則裡「億元」「百萬元」「佰萬元」「NT$ M」混用、3081 與 7765 仍列安全港聲明、5388 列產品清單與得獎。

```mermaid
flowchart TD
  P[簡報 PDF] --> G[Gemini 寫 4–8 行<br/>數字照簡報抄]
  P --> T[pypdf 取文字層]
  G --> K{數字在文字層裡？}
  T --> K
  K -->|少數不在| R[點名後重寫一次，取錯得少的]
  K -->|都在，或多數不在| C[clean_points]
  R --> C
  C --> S[存檔；讀取舊資料時也會套用]
```

- `deck_prompt`：順序改成最近一季財務、指引、需求與產能、新產品進度、具體風險；數字與單位照抄，不換算、不加註外幣；不寫產品清單、得獎、ESG；附 ✗／✓ 範例。
- `clean_points`（程式，不花 Gemini 額度）：百萬元換成億元、拿掉「（約美金…）」、「根據簡報顯示」、安全港聲明，以及模型自己的開場白與附註（「整理重點如下：」「（註：…依規定省略）」）。在 `_row` 讀取時套用，所以舊資料不必重讀簡報。
- 數字核對用 `unsupported_numbers(..., table=True)`：表格的單位寫在表頭，所以表格數字也用表頭單位比，但必須完全相等。簡報可能只把數字畫在圖裡，因此**只退回重寫一次，不刪行**；一半以上對不上代表 PDF 文字層黏在一起（6285），不處理。
- 測試：`tests/market/test_gemini_text.py`、`tests/market/test_investor_conferences.py`。改規則前，先用幾份真實簡報比一次，確認沒有把對的判成錯。
