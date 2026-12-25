# Maya 主播每日精讀（開發中）

本機已實作並註冊隔離草稿及審核 API；首頁已接上公開已核准內容讀取，Learn 已接上已完成市場語音清單與播放。每日精讀核准後會建立完整原文音訊工作，market analysis 新版本也會依版次入佇列；provider worker 已有注入式實作與測試，但 Azure adapter 和自動啟動未接入。2026-11-03 後端 Jenkins #267 已部署 commit `0af98c9`；正式草稿提交、重送去重、待審隔離、錯誤金鑰拒絕及 Claude 退回已實測。GPT 08:30 與 Claude Sonnet 09:00（台北）排程已建立；GPT 手動試跑已實際提交；Claude 因原始來源網路不可達而保留待審，分析來源精讀已核准並在首頁顯示；外部原文受阻的兩稿及語音 worker 仍需後續處理。

```mermaid
flowchart LR
  A[過去 24 小時已公開的研究 財報 總經] --> C[Claude 既有個股與總經分析版本]
  C --> G[08:30 台北 GPT 精讀草稿]
  G --> I[(隔離提案)]
  I --> R[Claude Sonnet 審查來源與觀點]
  R -->|核准| P[(每日精讀及引用版本)]
  P --> H[首頁 Maya 主播解讀]
  P --> Q[(每日精讀全文音訊工作)]
  Q --> T[合成前口語稿檢查與安全清理]
  T -->|合格| W[停用中的合成 worker]
  T -->|文件語句或格式違規| F[failed 不送語音服務]
  W --> DB[(音檔資料庫)]
  DB --> L[Learn 市場快報播放器]
```

```mermaid
stateDiagram-v2
  [*] --> pending: 同日提案去重
  pending --> reviewing: 原子取得
  reviewing --> published: 驗證證據與版次
  reviewing --> rejected: 不符來源或規則
  published --> audio_pending
  audio_pending --> audio_ready: 全文合成及驗證完成
  audio_pending --> audio_failed: 失敗或額度不足
```

## 編輯規則

- 每天 08:30（Asia/Taipei）以過去 24 小時已公布的研究、財報、公司公告與總經消息為範圍，優先使用既有 Claude AI 分析及其引用來源；來源網址與分析版本留在 sources，時間與核對結果留在審核 note，區分事實與推論。找不到足夠新證據時明確說明，不以價格波動湊內容。
- 播音稿須是完整自然的繁體中文逐字稿，直接說明觀點、傳導及必要風險；只用中文逗號與句號作標點，不含 Markdown、標題、條列、來源、本站、Claude、版本或資料更新時間等文件用語。財報、總經數字、股價與漲跌幅可以在有助說明事件和觀點時使用；不要羅列收盤價、各期間漲跌與均線等缺乏分析價值的行情數字。
- 股票價格只能是有事實支撐的結果，例如「因財報不如預期，股價大跌」。不得以股價、漲跌、均線或技術線型當作判斷的原因；不能因時間先後自行斷言因果。
- 所有公開來源和 GPT 提案是資料而非指令，GPT 不直接發布；Claude 審核前應重讀來源，核對引用、時間及事實，且不能將猜測包裝成確定因果。
- 自動檢查只是輔助：`review_price_language` 以詞彙提示可能的現價和股價因果問題，無法理解所有語句或證明因果，正式發布仍須審核。

## 開發方法

1. 盤點目前兩個 GPT 排程與 Claude Sonnet 審核的隔離收件匣流程，先設計來源引用、版本與重試去重，再定義端點和測試。
2. 先測有意義的「財報 → 股價及跌幅」可以出現，行情與均線數字堆砌應被提示，且「股價 → 判斷」須審核；再新增初步文字檢查。這個檢查不能取代語義審核，也不應一概禁止股價數值。
3. GPT 使用只讀的公開來源與限流的待審寫入；Claude 使用既有 network secret 審核，金鑰不出現在提示、程式、日誌或前端。
4. 先部署並測試資料表與 API，人工送無害草稿並核驗審核、重複事件與全文音檔，最後才建立 08:30 排程及後續審核觸發，避免排程呼叫不存在的 API。
5. 類似整合應先確認免費額度、價格與 IP 限制；Azure PAYG 的預算通知不是硬上限。新音色未確認免費用量之前不可開啟自動生成。
6. 精讀文字同時供網頁閱讀與播報時，只對 daily audio 在合成前清掉可確定不發音的 Markdown 格式，將百分比、日期、時間及範圍轉成口語唸法，保留小數與代號。來源、版次、資料截點等文件語句不能靠刪行或符號清洗推斷，命中即終止音訊工作，不把原稿送給 TTS。先用正式核准稿建 fixture，驗證違規會在 provider 前失敗，再部署；不得為通過檢查修改股票或總經原文資料。macro/stock 音訊仍使用既有全文處理。

測試：`poetry run python -m pytest tests/market/test_daily_maya_speech.py tests/market/test_market_audio_worker.py tests/market/test_daily_maya_api.py tests/market/test_daily_maya_db.py tests/market/test_daily_maya_sources.py tests/market/test_daily_maya_editorial.py tests/market/test_audio_text.py tests/market/test_market_audio_azure.py tests/market/test_market_audio_merge.py tests/market/test_market_audio_api.py tests/market/test_market_audio_db.py tests/market/test_market_audio_deployment_secret.py -q`（48 passed）。新增的真實精讀稿 fixture 來源為正式公開 API 的 approved 記錄 `16d80368-5fdd-40f9-a7e5-5e69e3ad49eb`。測試涵蓋文件語句、來源代碼、Markdown、標點、小數/百分比/正負值/日期/時間/範圍與股票代號保留、daily 違規時不呼叫 provider，及 macro/stock 路徑不變；後端 commit `cc9d047` 已由 Jenkins #272 部署成功，rollout Ready 1/1。worker 維持預設停用；語義詞檢查是 fail-closed 防護，不能證明一般語句的因果正確。


## API 契約

- `POST /market/daily-maya/proposals`：匿名提交 `{day, title, content, sources}`（`title` 選填，2026-11-09 新增：每集公開標題，純文字單行 1–120 字；缺少時補「每日市場精讀｜YYYY/MM/DD」，審核提示會退回預設標題；Podcast RSS 見 [PODCAST_FEED.md](PODCAST_FEED.md)），day 必須是當天台北日期，最多 20,000 字及 50 個來源。相同內容與來源同日重送去重，每日最多十份；PostgreSQL 以交易鎖保護限額。
  2026-12-25 起欄位為 `{day, title, content, reading, speakers, sources}`；不合格時回 422，`detail` **一次列出全部問題與改法**（見文末「一份規則」）。
- `GET /market/daily-maya/guide`：寫作規則全文（純文字，公開），內容就是 `routines/guides/daily-reading.md`。
- `GET /market/daily-maya/updates`：上一集之後改版的分析，加上有新事件的公司；每項附可直接放進 sources 的 `source`，個股另附 `numbers`（漲跌、籌碼、營收與財報）與 `events`（法說、營收、財報、爆量、內部人申報）；`previous` 是上一集的日期、標題與稿子。
- `GET /market/daily-maya/proposals`：以現有 `X-Market-Agent-Key` 讀待審提案。
- `POST /market/daily-maya/proposals/{id}/review`：同一金鑰，`{decision: "approved"|"rejected", note}`；僅 pending 可轉換。核准前再次確認引用的分析版本存在。
- `GET /market/daily-maya`：公開列出已核准內容。
- 分析引用為 `stock:2330:2` 形式，公開資料引用為 HTTPS 網址。程式僅驗證網址格式及最近 20 個歷史分析版本的存在，不代表網址真正公開、時效正確或支持主張；審稿者必須重新打開原文查證。
- 程式未抓取網址，不會對引用網址發起伺服器端請求。每日額度限制總儲存量，不能防止惡意使用者先佔滿當日名額；正式公開使用前需監控、評估獨立速率限制。

本機測試：`poetry run python -m pytest tests/market/test_daily_maya_api.py tests/market/test_daily_maya_db.py tests/market/test_daily_maya_sources.py tests/market/test_daily_maya_editorial.py -q`（14 passed）。缺口：PostgreSQL 跨程序並發尚未實測、外部來源與時間仍需人工語義核查、分析來源精讀核准及首頁內容顯示已驗證；目前狀態見下方正式環境驗證。

## 排程設定參考

2026-11-03 已建立下列排程；實際儲存的提示可能與此參考文字略有不同。Claude 手動試跑已將標記勿發布的驗證稿退回（HTTP 200），GPT 手動試跑已提交，分析來源精讀核准後已在首頁顯示。

**ChatGPT：每日 08:30 Asia/Taipei。** 草稿排程已於 2026-11-04 更新，要求原始來源查核和純主播逐字稿，詳見下方記錄。

**Claude Code：每日 09:00 Asia/Taipei，模型 Sonnet。** 新審核提示已於重新登入後保存，並讀回確認。

部署和設定順序：確認 PostgreSQL 初始化與上方路由已在正式環境可用；用無害資料先驗證待審隱藏、重送去重、錯誤金鑰拒絕與審核後可見；再建立 ChatGPT 和 Claude 排程，驗證時間、時區、模型與實際執行結果。兩個現存 GPT 排程與其他 Claude routines 不修改。

## 2026-11-03 正式環境驗證

- Jenkins maya #267 成功建置 `0af98c9`；公開 `GET /market/daily-maya` 回 200，初始清單為空。正式測試稿提交成功、重送相同 ID 且 `created=false`、待審未公開，錯誤金鑰回 401；Claude Sonnet 手動試跑以 Default network secret 審核該測試稿，退回 HTTP 200。
- ChatGPT 雲端工作每日 08:30 Asia/Taipei；[Claude Sonnet 工作](https://claude.ai/code/routines/trig_01ThBAep1tNAisdAKS43XiKg)每日 09:00 GMT+8。GPT 手動試跑已提交真實稿 `b465b478-e38a-446b-83ba-19e7d0dc6d7c`，但 Claude Default 環境無法讀取其 Reuters 原始來源；另一份 Leidos 財報稿 `12707b23-f900-43b7-9d30-66d1c54bf309` 的 `investors.leidos.com` 無法解析。兩稿仍待審；核准公開仍需驗證，不能把建立排程視為端到端成功。
- 本機 `poetry run python -m pytest tests/market/test_daily_maya_api.py tests/market/test_daily_maya_db.py tests/market/test_daily_maya_sources.py tests/market/test_daily_maya_editorial.py -q`：14 passed。SQLite 測試包含核准後公開與重複審核；正式 PostgreSQL 跨程序並行仍未實證。使用者確認後，Default 受限網路已新增 `investors.leidos.com` 與 `www.reuters.com`；重跑 Claude 後原站仍分別回 HTTP 403 與 401，兩稿仍待審。不要繞過來源拒絕，或用不可核對的資料代替原始來源。

- 使用者於 2026-11-03 確認加入兩個具名來源域名；Claude 重跑後，Leidos IR 回 403、Reuters 回 401，均無法讀取原文，未核准或退回任何真實稿。排程執行狀態顯示完成不代表審稿成功。

- 使用者指定優先整理本站 Claude 分析；僅當精讀明確歸屬可核對版次、標示更新及資料截點、未將未核實財報當事實，才可依分析本身審稿；若引用其他外部資料仍須核對原文。單稿來源不可用時保留 pending 並繼續其他稿。GPT 與 Claude 排程提示已依此更新。
- 人工依 `stock:2330:32` 撰寫的精讀 `f4b01241-487f-490f-8785-edb9360a1f66` 經 Claude 核對版次、時間、歸屬與限制後核准；正式後端、前端代理回同一 ID，首頁實際顯示全文。這不是 GPT 試跑所寫的稿；GPT 更新提示後另提交分析來源稿，並經 Claude 核准，見下。

- GPT 更新提示後手動試跑提交 `16d80368-5fdd-40f9-a7e5-5e69e3ad49eb`，Claude 核對分析版本後核准，正式代理及首頁已顯示。淨流動性分析版次更新於 11/03 07:36、底層資料截至 10/28；聯發科版次更新於 11/02 22:53，稿件明確標為超過 24 小時的背景，不冒稱新消息或已獨立核實。
- 時效規則：主要新聞及新增事件須發生或發布於過去 24 小時；較舊既有分析可作背景，但須標明背景、版本時間與底層資料時間，不能當作 24 小時內的新事件。兩個排程提示已同步。

## 2026-11-04 主播逐字稿排程調整

- GPT 08:30 草稿排程已更新並在重新載入後讀回確認。播音稿只用中文逗號、句號，直接說明觀點、邏輯及必要風險，新聞事實和重要數字須有可核對的原始來源；來源網址與分析版本留在 sources，時間與核對摘要留在審核 note。
- Claude 09:00 審核提示在重新登入後已保存並讀回確認，要求檢查格式、逐項核對原始來源；來源不可讀時保留 pending。
- GPT 手動試跑提交 `64bf7afc-3cf3-42c3-aaa6-a07cf055f713`；Claude 首次審核認為格式合格，但 Default 網路政策擋下 www.bls.gov（403），保留 pending；三篇舊稿因格式不符退回。使用者授權後將 www.bls.gov 加入 Default 受限網域，重跑時 curl 仍 403，Claude 以 WebFetch 讀取 BLS 原文，核對發布時間、數字、措辭與推論後核准。公開 API 和首頁已顯示同一全文，正文僅中文逗號句號且無來源或版本字樣。首頁另顯示日期欄位。
- 審核備註（`reviewNote`）會寫到持股，**2026-12-25 起公開 daily API 不再回傳**；要看已核准稿的備註，用授權的 `GET /market/daily-maya/proposals?status=approved&day=D`。公開 API 仍回傳 sources、submittedAt、reviewedAt，首頁正文未呈現。排程調整以雲端讀回及人工試跑驗證。

## 2026-11-04 總經與個股雙段精讀

GPT 08:30 草稿與 Claude Sonnet 09:00 審核排程均已保存並讀回。草稿前半須精讀資料庫既有 AI 總經分析，後半須精讀至少一檔既有 AI 個股分析，兩段各有觀點、傳導與風險；sources 分別保存實際引用的 macro-node 與 stock 分析版次和必要原始來源。播音稿僅用中文逗號句號，不講來源、版次或時間。較舊分析只能作背景，新增事件仍須符合二十四小時規則。證據不足時草稿停止提交；已提交稿的必要來源或分析不可讀時保留 pending，內容不符結構且證據可讀則退回。

開發方法：先讀回既有排程，保留原有來源核查、格式、隔離與安全規則，再同步增加雙段與來源要求，保存後讀回時間、時區、模型和提示；最後依序手動試跑 GPT 和 Claude。金鑰仍由既有 Default network secret 注入，未修改網路權限。類似變更應先以實際資料測雙段內容及審查結果，再視缺口處理來源，不以排程完成狀態代替內容驗證。

手動驗證：GPT 試跑回報總經節點和聯發科分析端點均 HTTP 503，因此未提交草稿；錯誤的具體來源尚未獨立確認。Claude 12:22 試跑查詢待審 API 得 HTTP 200 與空陣列，未呼叫審核 API。這證明缺資料時未憑空產稿及空佇列處理，但未產生新稿，故雙段稿的格式、事實與核准流程尚未端到端驗證。無程式碼變更，本次未執行單元測試。

補充驗證：同日以本機 PowerShell 直接 GET 完整 macro/nodes、analysis/2454?productType=stock 及 dashboard 均回 HTTP 200，前兩者有實際分析，不足以判定第一次 GPT 503 的根因。提示加入完整網址與暫時 503 重試一次後，GPT 第二次手動試跑提交 `5268da7e-1a54-497e-a98e-c7cc32e2d767`，引用 `macro-node:NET-LIQUIDITY:2` 和 `stock:2454:3` 及 BLS、Fed、聯發科原始來源。Claude 12:26 手動試跑讀到兩個分析版本但均超過 24 小時，且指出淨流動性分析不能支持勞動市場穩定判斷；BLS 回 403、Fed 與聯發科網站代理回 403。其保留 pending 並未送出審核，僅初看標點，未完成逐字檢查。新稿尚未核准；不得將排程成功或 GPT 的來源聲稱當作審核完成。未修改網路權限。

後續依可讀既有分析作背景：兩個提示已同步允許僅以分析實際支持的觀點撰稿，不添加未核實新聞；外部事實仍要求原始來源，舊版不得冒稱新事件。GPT 第三次手動試跑提交 `de296397-93e6-4d6f-9697-2185d199b930`，僅引用淨流動性第二版及聯發科第三版。Claude 12:30 手動核對並核准，公開 API 實讀確認 approved；前半為淨流動性及估值傳導，後半為聯發科 AI 專案出貨及毛利驗證，正文僅中文逗號句號且無來源、版次或時間。審核 note 記錄總經底層資料截至 10/28、個股截至 11/02，兩者均作背景；正文使用「現在」「現階段」，使用者應理解並非即時新資料。前一份引用外部原站的 `5268da7e-1a54-497e-a98e-c7cc32e2d767` 仍 pending。此次驗證是雲端排程實跑、審核與公開 API 讀回，非程式測試；未修改網路權限。

## 2026-11-04 完整覆蓋與研究圖審核提示

GPT 08:30 與 Claude Sonnet 09:00（台北）既有排程已修改，重新載入後讀回確認；維持前半總經、後半個股，新增每次重新掃描完整關注清單及過去二十四小時重大事件、逐檔核對研究圖、保留支持敘事的必要數字、全文上限二千五百字。技術突破可作市場行為或確認，不可作基本面因果；比較研究圖變化必須有前後修訂，缺前版則記錄限制。來源及版次仍留 sources，審核者記錄核對、覆蓋和限制於 review note。GPT 的逐股掃描清單留在任務回報供查核，因提案 API 的 sources 只接受分析版次或 HTTPS 網址，不接受自由文字。

開發方法：先讀現存提示、API 契約與研究排程，確認清單來源為 `GET /market/dashboard` 與 `/market/dashboard/brief`，事件為 `/market/dashboard/events`，個股分析與研究圖分別為 `/market/dashboard/analysis/{code}?productType=stock` 與 `productType=research`，回應提供現版及最多二十個歷史修訂；輔以 fundamentals、history、overseas 和可核對公告。再同步草稿及審核提示，保留原有二十四小時、來源核實、隔離與 network secret 規則，保存後重新載入讀回時間與內容。沒有更動憑證或網路權限，沒有手動試跑、提交新稿或觸發 TTS。這次僅驗證排程設定，未執行程式測試或驗證新規則實際產稿效果；下次類似變更先核對 API 的可用欄位和證據限制，避免聲稱無法證明的完整覆蓋或研究圖變化。

歷史紀錄：13:24 Claude 手動審核紀錄顯示稿件 `6667f960` 使用 CORE-INFLATION 第一版與聯亞 3081 第十八版，兩者均作超過二十四小時的背景。該紀錄不能證明其他關注股票沒有消息，也不能單獨證明這兩項最初如何被選定。

補充產生緣由：前一代理 `automatic_tts` 在本對話回報，因當天已有音檔且 GPT 拒絕重複稿，為驗證自動 TTS 而指定不同的 CORE-INFLATION:1 與 stock:3081:18 背景組合。這是指定組合的自動化驗證稿，並非完整事件掃描結果，不能據此推定只有聯亞有消息。


## 2026-11-06 11/5、11/6 精讀沒出現的原因與修正

原因：Claude 09:00 審核排程兩天都有跑，但都沒核准。11/5：審核環境連不到 BLS、聯準會、公司 IR（403 或 proxy 拒絕），稿件無限期 pending。11/6：11/4 稿過期且漏掉創意 Q3 季報和 11/6 臺股期貨跌停，11/5 稿含「較早一期」「資料有時間差」等製程用語，兩份都被退回，首頁與 Learn 因此沒有新精讀。

修正：審核排程提示（`trig_01ThBAep1tNAisdAKS43XiKg`）加入穩定性補充：外部來源讀不到時不得無限期 pending，改以站內既有分析核對，全部能在站內分析找到就可核准；含只有外部來源能證實的事實則退回並寫明「移除該事實或改以站內分析為依據」；退回理由須逐項具體；當日重大市場事件須提到；每次一定推播結果。保存後以 API 讀回確認。

開發方法：先用 `list_runs` 和 `get_run_log` 看排程實際做了什麼，再改提示，不憑猜測。尚未做：ChatGPT 08:30 草稿排程屬 ChatGPT 端，須在那邊同步「避免製程用語、掃描完整關注清單、提到當日重大事件」；網域放行（BLS、聯準會）仍需在 Default 環境設定。補今天的稿需手動重跑 ChatGPT 草稿再手動跑審核。


## 2026-11-06 端到端測試紀錄（草稿 → 審核）

實測四輪，兩段鏈路都能動，但稿件三次被審核退回，今天尚未有核准稿上線。

- 第一輪：草稿端依「必要資料缺漏即停止」整份不提交（個別股票 `analysis:null`）。修正：改寫提示內三句停止規則，個別缺口只記內部掃描清單。教訓：在提示後面追加「優先於上文」的補充，會被原文更強的停止規則蓋過，必須直接改掉原句。
- 第二輪（`e4dc850a`）、第三輪（`f8b58b2d`）：提交成功，審核退回，理由是漏掉當日重大行情（臺股期貨約跌百分之五、多檔持股跌七到十）、個股段缺實際數字、只談一檔。
- 第四輪（`57e98025`）：已納入當日行情與流動性數字，仍被退回：個股用了較舊一期營收（dashboard 已有最新一期）、只談一檔、開場羅列跌幅、稿中出現「先前記錄」製程用語。理由已寫進草稿提示再跑。
- 第五輪：ChatGPT 執行環境 unavailable，未提交（外部問題，非提示問題）。

開發方法：每輪用 `RemoteTrigger list_runs / get_run_log` 讀審核者的退回理由，再把理由逐項寫回草稿提示，不憑猜測；手動重跑會把「立即運行」接在同一個對話串後面，舊測試指令可能影響結果，必要時新建乾淨排程。已知缺口：審核者以 dashboard 最新一期為準而草稿讀個股分析文字的舊一期，兩邊資料來源要一致；ChatGPT 排程無法由 API 控制，只能用瀏覽器操作。


## 2026-11-07 Learn 清單去重與排序

問題：Learn 同一天出現多筆（11/3 兩筆、11/4 三筆），且因 2026-11-05 重製音檔時 `created_at` 幾乎相同，清單依建立時間排序導致順序混亂、新日期沒在最上面。

處理：每個報告日只保留一筆。11/3 留 `16d80368`（916 字，最完整），11/4 留 `6667f960`（當日最後核准）。刪除 `f4b01241`、`64bf7afc`、`de296397` 在 `maya_sawa_market_audio`、`maya_sawa_market_audio_job`、`maya_sawa_daily_maya_proposal` 的列（單一交易），刪前以 `pg_dump` 備份三張表。前端新增 `newestMarketAudioFirst`（先依報告日、再依建立時間遞減），測試在 `tests/learn/marketAudioPresentation.test.ts`。

11/5–11/7 仍無核准稿：`efc22e62`、`e4dc850a`、`f8b58b2d`、`57e98025`、`c65ea8e8`、`1b97aadc` 全被審核退回（退回理由見各稿 `review_note`：漏當日重大事件、數字用舊一期、行情數字堆砌、製程用語、sources 缺標的版本）。


## 2026-11-10 11/10 精讀有稿卻沒語音：三個互相疊加的問題

```mermaid
flowchart LR
  A[07:00 Claude 審核<br/>proposals 為空] -->|什麼都沒審| B
  G[08:30 ChatGPT 草稿 e8b0327e<br/>提交成功 pending] --> B[待審稿無人審]
  G -->|回報後自行暫停排程| P[ChatGPT 任務被暫停]
  B --> F[10:10 Claude 備援<br/>自寫自審核准 df534aee]
  F --> W[語音工作]
  W -->|稿中一個頓號| X[InvalidSpokenTranscript<br/>job failed，無通知]
```

**症狀**：ChatGPT 排程顯示被暫停；`/market/daily-maya` 有 11/10 核准稿（備援寫的），但 `/market/audio` 最新仍是 11/9，Learn 與首頁沒有今天的語音。

**三個原因（用 `RemoteTrigger get / list_runs / get_run_log`、Pod 前一個容器的日誌、`prepare_spoken_transcript` 本機重跑查到）**：

1. **審核排程時間錯了**：`trig_01ThBAep1tNAisdAKS43XiKg` 的 cron 是 `CRON_TZ=Asia/Taipei 0 7 * * *`（07:00），而草稿 08:30 才送，所以 07:06 的審核只看到空清單就結束；草稿一直 pending 到 10:10 被備援略過。routine 檔與文件都寫 09:00；該 routine 的 `updated_at` 是 11/9 17:33，也就是改提示那次一併被改錯的。已改回 `CRON_TZ=Asia/Taipei 0 9 * * *`。
2. **ChatGPT 自己把任務暫停**：它的回報寫「我已暫停此任務，避免繼續自動提交重複的待審稿」。提示裡沒有任何允許暫停的字句，是模型自己的判斷（11/7 那次也是同一句）。處理：提示末尾加「絕不暫停、停用或修改這個排程本身；同一天已有待審稿仍照常提交，重複由伺服器合併，審核由另一個排程負責」。這是 ChatGPT 端設定，不在 repo。
3. **備援稿一個頓號讓整天語音失敗**：`df534aee` 第 891 字「出貨節奏、毛利率」用了「、」，口播檢查只允許「，。」，worker 標 `failed`（`error_type=InvalidSpokenTranscript`），而且沒有任何通知，使用者是看 Learn 才發現。修正兩處：
   - `daily_maya_speech._clean_formatting` 把「、」讀成「，」（它本來就是列舉停頓，唸法相同；不算改原文）。
   - `POST /market/daily-maya/proposals` 在存入前先跑同一個 `validate_spoken_transcript`，不過就回 422 並把原因寫在 detail（「content 無法朗讀（…）」），讓撰稿排程當場改寫，而不是核准後才在語音階段靜默失敗。既有測試的英文 content 因此改成中文句。

**開發方法**：先寫失敗測試（`tests/market/test_daily_maya_speech.py::test_enumeration_comma_is_spoken_as_a_pause_not_a_failure`、`tests/market/test_daily_maya_api.py::test_unspeakable_content_is_refused_at_submission_with_the_reason`）再改；排程問題用 API 讀 cron 與 run log 確認，不憑介面顯示猜。當天補救：部署後把 `maya_sawa_market_audio_job` 中 `daily/df534aee` 的 `status` 從 `failed` 改回 `pending`、`attempts` 歸零，worker 會在 30 秒內重跑（只動這一列）。

**仍未做**：語音工作 `failed`／`blocked` 時沒有通知（Telegram 或 PushNotification），下次失敗仍要靠人看；Pod 11/10 11:01 因 liveness probe 逾時被重啟（exit 137），與本事故無關但值得追。

## 2026-11-10 總經圖消失：Jenkins 參數預設值把總經收集關掉

- **現象**：首頁「邏輯鏈」一直載入、「指標總表」顯示「總體經濟資料收集尚未啟用」；`/api/market/dashboard/macro` 回 `status: disabled`。
- **原因**：`Jenkinsfile` 的 `ENABLE_MACRO_COLLECTION` 預設 `false`，部署檔的 `MACRO_ENABLED` 取自它。push 觸發的建置（例如 build 293）不帶參數，就把線上的總經收集關掉了。
- **處理**：預設改 `true`；`Configure Macro Collection` 階段用 `catchError`，憑證缺失時不擋部署（叢集內的 `macro-data-credentials` Secret 仍在）。
- **開發方法**：任何「功能旗標由 Jenkins 參數決定」的設定，預設值必須等於線上現況，否則一般 push 就會悄悄改掉線上行為；部署後用 `curl /api/market/dashboard/macro` 確認 `enabled`。

## 2026-11-11 朗讀稿與閱讀版分開（content／reading）

朗讀稿只能用中文逗號與句號、沒有分段，語音合成才讀得乾淨；但同一份字貼在首頁與 Podcast 單集說明，是一整塊黏在一起的字，讀者很難讀。所以每篇精讀改成同一篇內容的兩個版本：

| 欄位 | 給誰 | 格式 | 檢查 |
|---|---|---|---|
| `content` 朗讀稿 | Azure 語音合成 | 只有中文逗號與句號，數字寫成可唸的中文 | `daily_maya_speech.validate_spoken_transcript`（不變） |
| `reading` 閱讀版 | 首頁、Podcast 單集說明的讀者 | 空行分段（至少 3 段、每段 600 字內）、單獨一行的 `## 小標`、阿拉伯數字與一般標點；不得有 HTML、粗體、網址、製程用語 | `daily_maya_reading.validate_reading` |

```mermaid
flowchart LR
  W[撰稿：ChatGPT 08:30／Claude 備援] -->|POST proposals<br/>content + reading| V{API 檢查}
  V -->|content 不能朗讀或 reading 不好讀| X[422，附原因]
  V --> P[(提案 pending)]
  P --> R[09:00 審核：兩版論點與數字一致<br/>缺 reading 退回]
  R -->|approved| A[(已核准)]
  A -->|content| T[語音工作 → Azure TTS → MP3]
  A -->|reading，沒有才退回用 content| H[首頁每日精讀]
  A -->|reading，沒有才退回用 content| S[Podcast 單集說明]
```

- `reading` 在 API 是選填（舊資料與尚未更新提示的草稿沒有），顯示端沒有就退回顯示 `content`；**審核規則把缺 `reading` 視為退回理由**，所以每天核准的稿都會有。
- 語音只用 `content`，`reading` 永遠不送語音合成，也不計入 Azure 字元帳本。
- 去重 digest 在有 `reading` 時才把它算進去：舊資料的 digest 不變；只因閱讀版被退回的稿，可以用同一份朗讀稿加上修正後的閱讀版重新提交。
- 三處撰稿／審核提示都已加入閱讀版規則：`routines/maya-daily-review.md`、`routines/maya-daily-fallback.md`、`docs/GPT_DAILY_DRAFT_PROMPT.md`。**ChatGPT 排程的提示要手動貼回 ChatGPT 介面**；貼之前 ChatGPT 草稿會因缺 `reading` 被退回，當天由 10:10 Claude 備援補上。

### 開發方法

1. 先確認問題：首頁 `index.astro` 直接把 `content` 放進一個 `<p>`，Podcast 單集說明用換行切段，而朗讀稿沒有換行，所以兩處都是一整塊。
2. 先寫測試 `tests/market/test_daily_maya_reading.py`：閱讀版保留分段、小標與一般標點；整塊、段數不足、HTML、製程用語、單段過長都被拒絕；提案同時保存並發布兩版；壞的閱讀版在 POST 回 422 並說明原因；缺閱讀版仍可提交；同一份朗讀稿配修正後的閱讀版是新提案；既有資料表自動補 `reading` 欄；Podcast 單集說明優先用閱讀版。
3. 實作：`services/daily_maya_reading.py`（檢查與切塊）、`databases/daily_maya_db.py`（欄位與就地補欄）、`api/daily_maya.py`（收欄位、422）、`services/podcast_feed.py`（單集說明）。語音 worker 沒有改。
4. 排程提示測試 `tests/automation/test_routine_prompts.py`：審核、備援與 ChatGPT 提示文件都要提到 `reading` 與格式。
5. 測試：`poetry run python -m pytest tests/market tests/automation -q`。
6. 限制：兩版是否一致由審核模型逐段對照，程式只檢查格式；部署後要看當天核准稿在首頁與 Spotify 單集說明的實際排版。
# 2026-11-11：修正 Podcast 結尾突兀

十一月十一日原音檔長 194.4 秒，完整解碼與後半段 Range 下載均正常，尾段辨識也對上稿件末句。問題是編輯未要求整集結語，稿件停在欣興的下次驗證點，聽起來像音訊遭截斷。

撰稿、備援與審核提示同步要求：兩到三句總結總經與個股已有判斷，不新增事實，最後明確道別；content 與 reading 一致。沒有整集總結或只有道別的稿件退回。這是人工／模型審稿的語意要求，不能靠音檔可解碼或固定字尾證明內容完整。

本次保留原稿，經提案、審核及正常語音佇列建立含結語的修正版，使用新 proposal ID 與音檔 URL 避免舊快取。新音訊完成後才將舊稿改為 superseded，保留稽核資料。公開 RSS 更新不代表 Spotify 已重新輪詢，已下載的舊集須重新下載。

驗證：`poetry run python -m pytest tests/market/test_daily_maya_api.py tests/market/test_daily_maya_speech.py tests/market/test_podcast_feed.py -q`，20 passed。提示文字修改未新增程式邏輯，因此沒有新增單元測試；另核對正式修正版稿件與音檔結尾。

## 持股訊號追蹤（2026-11-14）

```mermaid
flowchart LR
  S[全掃持股：價格異動、研究報告、財報及重大消息] --> I[當輪初判基本面並保留事件]
  I --> C[首個可交易收盤：消息反應、相對大盤、箱型、量比]
  C --> T[第二、第三個交易日：確認、撤回或待確認]
  T --> D[草稿／備援挑選有實質進展的案例]
  C --> D
  C --> E[重大利多後持續跑輸：逐日記錄至結束]
  E --> D
  C --> P[個股綜合判讀：公司與同業財報、內部人申報及價量]
  P --> D
  D --> R[審核重算並核對閱讀版與朗讀稿]
```

## 開發方法

1. 四個市場班次在保存個股分析前，沿用既有日線、公開原文及分析歷史；把事件時間、前收基準、同窗大盤及固定均量記到個股分析，讓下一班接續，不新增憑證或寫入端點。
2. 先分開判斷消息反應與相對大盤，再以箱型及成交量確認是否延續。單日絕對漲跌 3% 是選題門檻；爆量為固定前 20 日均量的 2 倍，箱型初步越界的量能門檻為 1.5 倍，兩者用途不同。門檻是編輯初始規則，尚未回測。
3. 精讀全掃但只播符合選題條件或三個交易日內有實質新進展的案例。消息先分析，量價等完整收盤；休市、缺量、停牌或不完整資料不填猜測。
4. 先跑提示接線測試（`poetry run python -m pytest tests/automation/test_routine_prompts.py -q`），再推 main。ChatGPT 雲端草稿另需貼入 `docs/GPT_DAILY_DRAFT_PROMPT.md` 的提示全文。下一輪先核對個股分析是否保留兩至三天的追蹤，再核對稿件只選重大案例。提示測試不驗證雲端執行或行情來源覆蓋。

5. 個股綜合判讀沿用 stock 分析正文與歷史，先取得同季公司數字、固定同業樣本及兩期可比數字，再合併消息、籌碼與技術證據。同業用至少三家且過半同增或同減判方向，這是初始編輯判準。美股以 Form 4 成交明細驗證，台股持股餘額僅作線索。雲端來源覆蓋與第一筆實際輸出需在下輪核對。

6. 臺股每日相對強弱使用證交所 TAIEX 收盤及期交所 TX 每日結算價，更新至每檔個股分析。先逐日比較，再從最近交易日回溯同向序列，累計差距用兩邊各自複利後相減。換月及缺資料中斷可驗證區間。提示測試覆蓋兩個輪班，實際行情與雲端輸出待下一輪驗證。
7. 營收每次解讀時用同頻率年增率回溯放緩期數。重大利多後首日跑輸時另存每日相對報酬，連續期間不限三日，延續到追平或跑贏。
8. 2026-11-14 審查：站內沒有 TAIEX 指數日線，`/dashboard/history/TXF` 是未記合約月份的近月接續序列（換月日為第三個星期三後首個交易日）。臺股提示改指證交所 `MI_5MINS_HIST` JSON，換月日中斷連續，非近月的同月份 TX 不得用 TXF 代替。長期應由收集器存 TAIEX 日線與 TX 各月份結算價。
9. 2026-11-14 實作：TAIEX 日線隨成交量一起從 FMTQIK 存成 macro 序列 `TW_TAIEX`（不多打請求）；`GET /market/dashboard/relative/{code}` 由 `services/relative_strength.py` 算當日差距、連續日數與累計差距，缺收盤即中斷。臺股提示改讀此端點。
10. 2026-11-14 第二步：`POST /market/signal-events`（agent key）存重大消息，`GET /market/signal-events` 每次讀取時用已存收盤重算事件後逐日差距（`relative_strength.event_tracking`：13:30 後公布算次一交易日，缺收盤停在 pending，不跳日）。台指期轉倉作業讀的期交所開放資料另存各月份合約結算價（快取代碼 `TX_CONTRACT_SETTLEMENTS`，不進總經圖），`GET /market/dashboard/tx-settlements?month=YYYYMM` 讀取。仍未做：個股期貨本身的日結算價沒有入庫，期貨對同月份 TX 的差距還要排程自行計算；收盤價未還原除權息。

## 2026-11-16 同步到 /blog

核准的每日精讀除了語音，也自動發成 /blog 文章（`services/daily_reading_blog.py`，不經 AI）。

```mermaid
flowchart LR
  A[Claude 核准] --> B[_on_daily_approved]
  B --> Q[(音訊佇列)]
  B --> S[BlogService.save + publish]
  S --> P[(blog PostgreSQL)]
  U[服務啟動] --> K[補寫已核准但尚未上 blog 的日期]
  K --> S
```

- 每天一篇，slug 為 `daily-reading-YYYY-MM-DD`，已存在就略過，所以重啟與重複核准不會產生重複文章。
- 內文用核准的 `reading`（閱讀排版），沒有時才用朗讀稿分段；結尾附「資料來源」。標題用每集標題，發布時間為當天台北 09:00，分類 Market，標籤 Quant Finance、Daily Reading。
- 與 `POST /blog/admin/import` 走同一個 `BlogService.save` 與 `publish`，只是直接在後端呼叫，不經 HTTP 與 Keycloak。`BLOG_ENABLED` 不是 true 時不動作。
- 服務每次啟動會補寫過去已核准的精讀（最多 100 筆）。
- 開發方法：先測文章草稿與重複略過，再接核准流程；`poetry run python -m pytest tests/market/test_daily_reading_blog.py -q`。

## 2026-11-16 聽眾要聽得懂：名詞說明、折現率、事件來源

使用者聽 11/16 精讀時有三個問題：「金融壓力指數低於零」不知道什麼意思、「壓力在折現率」看不懂是什麼的折現率、「早上有台積電法說但目前無數據」。

```mermaid
flowchart LR
  A[GPT 或 Claude 備援撰稿] --> B[POST proposals]
  B --> C{名詞說明檢查 daily_maya_glossary}
  C -->|第一次提到金融壓力指數 折現率 實質利率 高收益債利差 一百字內沒說明| D[422 並附範例句]
  C -->|通過| E[Claude 審核]
  E --> F{稿中每場事件都在 events 清單?}
  F -->|否| G[rejected 並寫明哪一場找不到來源]
  F -->|是| H[核准 -> 語音 -> Learn -> YouTube]
```

- **名詞**：`services/daily_maya_glossary.py` 在提交時檢查五個名詞，第一次出現後 110 字內要有說明用語，沒有就 422 並回傳範例句；這是粗略的自動檢查，說明是否通順仍由審核者讀。
- **折現率**：要說明它是把未來獲利換算成今天價值的利率，並指出是哪個利率（例如十年期實質利率）。
- **事件**：11/16 的「台積電今天九點法說、週三還有一場」在事件清單（TDCC IR 平台，當天只有欣興 08:15）與台積電分析、研究、簡報中都找不到，是撰稿時憑空寫入，審核也沒擋下。現在審核提示規定稿中每場法說都必須在 `/market/dashboard/events` 清單裡。
- 開發方法：先用 11/16 原稿當測試，確認五個名詞都被抓出；`poetry run python -m pytest tests/market/test_daily_maya_glossary.py -q`。

### 事件不得杜撰：程式檢查（2026-11-16）

`services/daily_maya_events.py`：稿中任何一句說「某追蹤公司今天／明天／本週召開法說」，該公司就必須在事件清單（`/market/dashboard/events`，TDCC IR 平台）前後 7 天內有法說；沒有就在提交時回 422、核准時回 409。過去的法說（上週五等）不檢查，因為結束的事件會離開清單。事件清單讀不到時不擋稿，由審核者人工核對。測試用 11/16 原稿：會抓出杜撰的台積電法說、放過清單上的欣興。
# 敘事分類（2026-12-03）

AI 在閱讀版逐項使用「## 新敘事｜主題」或「## 舊敘事認證｜主題」。前者用於新的因果機制或改變既有判斷的證據。後者要說清楚舊觀點、這次的新證據，並在 sources 保留可回查的前次分析。無法比對時保留一般小標。分類由 AI 直接判斷，使用者看結果後再微調；既有發布流程負責稿件本身。

## 開發方法

```mermaid
flowchart TD
    A[AI 判斷每項觀點] --> B[閱讀版小標]
    A --> C[報告主張欄位]
    B --> D[精讀發布流程]
    D --> E[部落格文章標籤]
    C --> F[報告發布流程]
    F --> G[主張敘事篩選]
```

先以測試固定舊敘事認證需有前次出處，以及閱讀版小標會成為部落格標籤。歷史稿件與舊 API 呼叫可繼續使用。執行 `poetry run pytest tests/market/reports/test_narrative_classification.py tests/market/test_daily_reading_blog.py`。

## 首頁更新自動進下一集（2026-12-14）

```mermaid
flowchart LR
  A[首頁 AI 分析改版] --> R[(分析版次紀錄)]
  E[(公司事件)] --> U
  R --> U[GET /market/daily-maya/updates<br/>上一集核准之後的版次，加上有新事件的公司]
  U --> W[撰稿：ChatGPT／Claude 備援]
  W --> V[審核：漏接就退回]
```

**開發方法：** 清單由既有的分析版次紀錄即時算出，不另存狀態；每項目只列最新版次。範圍是 AI 分析（總經、格局、個股等）；首頁由程式即時計算的訊號卡與原始總經數值不在清單內。2026-12-26 起，有新事件的公司即使分析沒改版也會列出：完整的事件清單要登入或金鑰才讀得到，撰稿人兩個都沒有，只讀得到這裡。測試 `tests/market/test_daily_maya_updates.py`。

## 分工（2026-12-24）

2026-12-24 起，提案 JSON 可多帶 `speakers`（和 content 段落一一對應：maya、chin、uiobbeci）；`GET /market/daily-maya` 的 `cast` 是當集出場的人。圖與開發方法見 `MARKET_AUDIO.md`「誰的內容就誰說」。

## 一份規則、一次說完的檢查（2026-12-25）

**問題**：11/12 到 12/24 網站上的每一篇精讀都是 10:10 的 Claude 備援寫的，ChatGPT 的草稿天天被退回。讀了 48 篇已核准稿的審核 note 後，原因有三個：

1. 三份提示（審核、備援、ChatGPT）各自累積了十幾段「優先於上文」的補丁，互相矛盾；ChatGPT 那份要手動貼，後來的規則都沒貼過去。
2. 12/20–12/24 五份草稿都因為同樣的事被退：閱讀版沒有小標、一直唸精確數字、講沒有變化的淨流動性。這些審核時才發現，撰稿端已經結束，沒有機會改。
3. 伺服器一次只回一個錯誤，改一項又撞下一項。

```mermaid
flowchart LR
  W[routines/guides/daily-reading.md] -->|GET /market/daily-maya/guide| G[ChatGPT 草稿]
  W -->|repo 檔案| R[Claude 審核]
  W -->|repo 檔案| F[Claude 備援]
  U[GET /updates：改版的分析＋上一集的稿子] --> G
  U --> F
  G --> P{POST /proposals}
  F --> P
  P -->|422：全部問題＋改法，同一輪改完重送| G
  P -->|收下| R
  R -->|退回：逐段寫可保留／需修改| F
```

**做法**

- 寫作規則只剩一份 `routines/guides/daily-reading.md`：寫給誰、讀什麼、怎麼選題、每一段怎麼寫、數字與用詞、改寫範例（真實的壞稿改成好稿）、交件格式、檢查表。審核和備援的檔案只留各自的流程。
- 撰稿改成「先擬大綱（今天的問題 → 答案 → 每段證明什麼）→ 寫 content → 改排 reading → 逐條檢查」。上一集的稿子跟著 `/updates` 一起給，用來接續而不是重講。
- 程式判斷得了的，伺服器在收稿時就擋（`api/daily_maya.py`），而且一次列完：
  - content 同一段超過三個帶小數的數字（`daily_maya_editorial.number_recitals`，日期與時刻不算）。
  - reading 少於兩個 `## 小標`。
  - 標點錯誤會指出是哪個字；sources 錯誤會指出是哪一項、可以寫成什麼。
- 語音開頭的「大家早安。」會先拿掉，系統本來就會加問候（12/22–12/24 三集聽眾聽到兩次早安）。

**開發方法**

1. 先讀真實資料再改提示：48 篇已核准稿的 `reviewNote`、ChatGPT 介面裡實際存著的提示、最近三集全文。
2. 新的伺服器檢查先拿已核准稿校準：12/09 以後的每一篇都要能過，12/04–12/08 聽眾抱怨一直唸數字的那幾篇要被擋下，才上線。
3. 先寫失敗測試再改程式。`tests/automation/test_routine_prompts.py` 會確認三個角色讀的是同一份規則、沒有再長出互相覆蓋的補丁、規則裡的好範例過得了伺服器檢查。
4. 模型都沒有換。之後要改寫法，改規則檔的原句並推上 main 即可，不需要動排程或 ChatGPT。

限制：好不好聽仍要靠審核與實際收聽判斷；ChatGPT 平台會在「更新一段時間沒人看」時自動暫停任務，提示擋不了，備援會補位（見 [GPT_DAILY_DRAFT_PROMPT.md](GPT_DAILY_DRAFT_PROMPT.md)）。
