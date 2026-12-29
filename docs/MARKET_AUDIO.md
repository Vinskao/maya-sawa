# 市場快報語音（準備中）

> **現況更正（2026-11-09）：** 正式環境 `k8s/deployment.yaml` 目前是 `MARKET_AUDIO_AZURE_ENABLED=true`、`MARKET_AUDIO_AUTOGEN_ENABLED=true`、`MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT=50000`，只對「今天已核准的每日精讀」自動合成。下文第 3 行與「接線與成本控制實作補充」第 5 點所說的「預設關閉、月上限 0」是 2026-11-04 啟用前的狀態，保留作歷史紀錄；以部署檔為準。操作流程與診斷順序整理在 skill `daily-market-reading`。

市場語音唯讀 API 現已接入服務，Learn 頁會列出已完成的語音並播放資料庫中的完整音檔。版本佇列、Azure Speech REST provider、全文分段/MP3 合併及月字數預留閘門已實作並測試；正式環境透過 Jenkins folder credential `AZURE_SPEECH_KEY` 安全建立 Kubernetes Secret，再由 deployment 的 SecretKeyRef 注入。`MARKET_AUDIO_AZURE_ENABLED`、`MARKET_AUDIO_AUTOGEN_ENABLED` 預設仍關閉，月字數上限為 0；不會因部署 credential 而啟動自動合成。

## 預定資料流程

```mermaid
flowchart LR
    A[公開分析新版本或已審核每日精讀] --> Q[(持久化版本工作佇列)]
    J[Jenkins folder credential AZURE_SPEECH_KEY] -->|stdin / env file| K[(Kubernetes Secret azure-speech-credentials)]
    K -->|SecretKeyRef| W[注入式全文合成 worker]
    Q --> W[注入式全文合成 worker]
    W --> T[依原文段落切分至 2000 字元]
    T --> S[語音服務]
    S --> V[驗證與合併完整音訊]
    V --> D[(資料庫保存版本及完整音檔)]
    D --> API[公開清單與音訊 API]
    API --> L[Learn 市場快報播放器]
    M[已審核每日精讀 API] --> H[首頁每日精讀]
```

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> processing
    processing --> ready: 所有片段完成並驗證
    processing --> retry: 暫時失敗
    retry --> processing
    processing --> failed: 不可重試或超過限制
    processing --> blocked: 月字數上限會被超過
```

## 接線與成本控制實作補充

1. 確認用戶提供的總經評論是完整版本，而不是只轉換新增段落。新分析版及已審核每日精讀會依版本入持久化佇列；worker 對完整來源文字合成，完成後寫入完整音檔。版本 id 去重，內容雜湊不同則拒絕覆寫。
2. 先以測試固定分段不遺漏文字、百分比與小數不能在小數點切開，再實作分段。
3. Azure 資源 `ty-multiverse-speech-f0` 位於 `eastus`、F0；語音目錄選中「Xiaoyu Dragon HD Flash Latest」，voice 為 `zh-CN-Xiaoyu:DragonHDFlashLatestNeural`。Microsoft 語音目錄將此 voice 類別列為 Neural HD Flash。官方 F0 價格頁只將每月 50 萬字元免費列在 `Neural` 項下，沒有明文證實 HD Flash 可用同一免費額度；不可把 50 萬免費字元視為 HD Flash entitlement。Microsoft East US Retail Prices API 目前列 Standard Neural / Neural HD Flash 分類為 USD $15 / 百萬字元，Neural HD 為 USD $22 / 百萬字元；這是 PAYG 零售 list rate，不能證明個別 F0 訂閱會對 HD Flash 免費或實際發票費用。若無免費 entitlement，保守按 $15/M 估算，不得把本地字元 cap 宣稱為美元硬上限。Azure Portal 當前網路設定為「Selected networks」，IPv4 allowlist 僅有 OKE SSH 節點出口 `140.245.44.81`；OKE SSH 實測出口亦為同一 IP。
4. 官方 TTS REST 支援依資源區域選 regional endpoint；此資源使用 `https://eastus.tts.speech.microsoft.com/cognitiveservices/v1`、`Ocp-Apim-Subscription-Key`、SSML 和 MP3 output。公開 Selected Networks/IP allowlist 模式使用此 endpoint，不需 custom domain；Microsoft 的 custom domain 指引是 Private Endpoint/Private Link 情境，若後續改用私有端點必須改 endpoint/DNS。2026-11-04 已由 OKE node 單次合成並由 FFmpeg 解碼；DB worker 保存全文，再經公開 API 和 Learn 播放器實際播放到 188.304 秒結尾。
5. key 只由 `AZURE_SPEECH_KEY` 注入，region 由環境設定。provider 分段完整來源文字，使用 FFmpeg concat demuxer stream-copy 合併 MP3，而非直接串接 MP3 bytes；每個請求間隔保守 3.1 秒，避免超過 F0 每分鐘 20 個 synthesis request 的公開限制。單元測試用 FFmpeg 生成兩段獨立 MP3，合併後用 FFmpeg 完整解碼並用 ffprobe 核對時長。
5. `MARKET_AUDIO_AUTOGEN_ENABLED` 與 `MARKET_AUDIO_AZURE_ENABLED` 在 production deployment 都明確設為 `false`，`MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT=0`。worker 只會在兩個旗標、key、支援區域和正數月字數上限都存在時啟動。PostgreSQL advisory lock 限制整個叢集同一時間只有一個 worker，並以 3.1 秒間隔限制 F0 request 頻率。月字數在每次外部請求前以資料庫原子預留（重試也計入），超過上限時不呼叫 provider，工作標記為 `blocked`。這是本地字元 ceiling，**不是 $1 美元硬上限**；沒有經核實的實際 rate 前不得把它換算或宣稱為美元保證。Azure 預算警報同樣不保證停止消費。

測試：後端 `poetry run python -m pytest tests/market/test_market_audio_azure.py tests/market/test_market_audio_merge.py tests/market/test_market_audio_worker.py tests/market/test_market_audio_api.py tests/market/test_market_audio_db.py tests/market/test_audio_text.py tests/market/test_daily_maya_api.py tests/market/test_daily_maya_db.py tests/market/test_daily_maya_sources.py tests/market/test_daily_maya_editorial.py tests/market/test_market_audio_deployment_secret.py -q`（36 passed）。部署憑證測試固定 key 必須來自 Kubernetes Secret、worker 預設關閉且 Jenkins 要透過 stdin 建立 Secret，禁止把 key 放入命令列 literal。前端以 Codex Node 24 執行 `node_modules/vitest/vitest.mjs run tests/market/dailyMayaRoutes.test.ts tests/seo/homeSeo.test.ts`（10 passed）。真實短句 TTS 和 MP3 完整性已由 OKE 驗證；F0 免費額度對 HD Flash 的適用性及個別資源實際帳單仍需 Azure 用量/帳單核實。

## 開發方法

### 每日主播與雙人日市場稿（2026-11-05）

```mermaid
flowchart LR
  A[已核准日報與台北日期] --> B[market-presenters.json 每週排班]
  B -->|週一三五| C[Maya Xiaoqi 合成]
  B -->|週四六| D[Uiobbeci Xiaoyi 合成]
  B -->|週二日| E[Uiobbeci 先讀市場分析]
  E --> F[Maya 雙人稿 pending]
  C --> G[(音訊及聲音 metadata)]
  D --> G
  F --> G
  G --> H[API 傳回原日報日期]
  H --> I[Learn 顯示主播與 pending]
```

以 `config/market-presenters.json` 為設定來源：Maya `zh-CN-Xiaoqi:DragonHDFlashLatestNeural`，Uiobbeci `zh-CN-XiaoyiNeural`；週二、週日為 Duo，市場稿先以 Uiobbeci 發聲並記為 `duo:uiobbeci:maya-pending`，未生成 Maya 稿。已核准稿的原始日期由公開音訊 API 附上，重製時間不影響排班。先測七日排班、Duo 聲音與 pending metadata，再以 Azure 真實短句驗證 Xiaoqi；金鑰來自既有 Kubernetes Secret，不寫日誌或 Git。重製歷史稿時先備份現有完整音檔，再驗證稿件與合成，所有新音檔完成後才可在單一資料庫交易中替換；保留舊來源與新的計費字元預留，避免中途失敗讓清單空白。兩篇不符口播檢查的舊稿必須人工整理成保留不確定性與限制的摘要，保留稿件 ID 和來源，不將文件語句直接送 TTS。測試 `poetry run python -m pytest tests/market/test_market_presenters.py tests/market/test_market_audio_worker.py tests/market/test_market_audio_api.py tests/market/test_market_audio_azure.py -q`。Duo 的 Maya 片段、稿件以及雙人逐段切換仍待後續定義。

### 開場問候依星期幾加上主播名（2026-11-09）

```mermaid
flowchart LR
  A[已核准日報與台北日期] --> B[presenter_for_day 依星期挑主播]
  B --> C[presenter_greeting 產生 早安，我是主播name。]
  C --> D[問候 + 口播稿 檢查後的內容]
  D --> E[字元預留 計費含問候]
  E --> F[Azure Speech 合成]
```

- 問候語**由程式加**，AI 稿不要自己寫「早安，我是主播…」（會重複）。加在口播稿檢查**之後**、字元預留**之前**，所以問候的字數也計費，也不會被口播檢查誤擋。
- 名字取自 `config/market-presenters.json`：週一三五 Maya、週四六 Uiobbeci；週二、週日是 Duo，Maya 段尚未實作，目前由 Uiobbeci 讀，所以問候用 `Uiobbeci`，等 Maya 雙人稿做好再改成兩人。
- 只對有日期可查主播的 daily 加；總經、個股音訊和無法判斷日期的 daily 不變。資料庫存的來源稿不含問候，Learn／首頁顯示的文字也不變，只有語音有。
- 測試：`tests/market/test_market_presenters.py::test_greeting_names_the_presenter_of_that_weekday`、`tests/market/test_market_audio_worker.py::test_daily_audio_opens_with_the_weekday_presenter_greeting_and_bills_it`。

### Presenter schedule and voice selection

2026-11-05 修正：使用者提供的 Speech Studio 截圖為「曉伊」，風格為預設及 `affectionate`、`angry`、`cheerful`、`disgruntled`、`embarrassed`、`fearful`、`gentle`、`sad`、`serious`，對應標準音色 `zh-CN-XiaoyiNeural`。Uiobbeci 的唯一設定改為該音色；先前 `Xiaoxiao2` 試音並非截圖音色。先以設定測試重現錯誤，再更新 JSON、worker 和 API 測試。使用既有 Azure Secret 合成兩筆測試的 revision 2：單人使用曉伊，雙人前半使用 Maya 的 Xiaoyu、後半使用曉伊，兩段各約 10.73 秒；先鎖住音訊工作表並確認無 processing 工作，每次合成前依原有帳本預留字元。原 revision 1 保留以便追溯。兩個公開音檔 HTTP 可讀且 FFmpeg 全檔解碼成功；前端僅對 `test:` 錄音顯示最新 revision。語音依照截圖使用預設風格，截圖的「傷心」按鈕不作持續套用。測試：`poetry run python -m pytest tests/market/test_market_presenters.py tests/market/test_market_audio_worker.py tests/market/test_market_audio_api.py tests/market/test_market_audio_azure.py -q`；真實排程仍須在部署後確認新設定已生效。

```mermaid
flowchart LR
  A[核准 daily brief] --> B[依 brief 日期查 presenter 設定]
  B --> C[選擇 Maya 或 Uiobbeci voice]
  C --> D[Azure Speech SSML]
  D --> E[音訊保存 voice metadata]
  E --> F[Learn 依 voice 選同主播影片與標題]
  G[前端集中 presenter 設定] --> B
  G --> F
```

設定唯一來源：`config/market-presenters.json`（maya-sawa repo）。每週索引為星期一至星期日，預設 Maya、Uiobbeci、Maya、Uiobbeci、Maya、Uiobbeci、Maya；影片檔名與 voice 也在同一設定檔中。後端清單 API 回傳此設定供前端套用；daily worker 以已核准 proposal 的日期挑 voice，舊音訊記錄保留原有 voice metadata；沒有 voice metadata 的舊記錄依相容規則視為 Maya。Azure provider 的預設音色仍是 Maya，只有 daily worker 明確傳入排程音色時才使用新音色，個股與總經音訊不變。

先新增日期排班、voice SSML、worker 分流與前端即時設定套用測試，再接入 provider。執行前端 `node_modules/vitest/vitest.mjs run tests/learn --maxWorkers=1` 與後端 `poetry run python -m pytest tests/market/test_market_audio_azure.py tests/market/test_market_audio_worker.py tests/market/test_market_presenters.py -q`。不用把任何金鑰寫入設定或原始碼；語音 key 仍由 Jenkins Secret 注入。影片檔應分別上傳為 `reporterMaya.mp4` 和 `reporterUiobbeci.mp4`，再用公開 HEAD/GET 和瀏覽器播放確認。不要用非核准稿生成語音；今天沒有已核准稿時，應先完成提案和審稿流程，再由單次受限工作合成，並遵守既有字元預算與 F0 entitlement 限制。

### Automatic approved daily brief synthesis (2026-11-04)

```mermaid
flowchart LR
    GPT[08:30 GPT daily draft] --> P[Pending proposal API]
    P --> C[09:00 Claude review]
    C -->|approved only| A[Review API commits approval]
    A --> Q[(Deduplicated daily audio job)]
    Q --> W[Single PostgreSQL leader worker]
    W -->|today's approved ID only| S[Azure Speech REST]
    S --> D[(Complete MP3 in database)]
    D --> L[Learn list and player]
    C -->|rejected or pending| X[No synthesis]
```

```mermaid
stateDiagram-v2
    [*] --> pending: Claude proposal submitted
    pending --> approved: authenticated review API
    pending --> rejected: authenticated review API
    approved --> queued: idempotent enqueue
    queued --> processing: leader claims daily job
    processing --> ready: full audio persisted
    processing --> retry: provider failure under retry limit
    retry --> processing
    processing --> failed: retry limit or invalid spoken text
    processing --> blocked: monthly character ceiling reached
```

Production auto-generation is enabled for the current Taipei day's approved daily brief only. The worker requires the proposal ID to appear in the daily database's approved records for today's date and filters claims to those IDs; old daily jobs and stock/macro jobs remain queued. A monthly local ceiling of 50,000 billable characters is configured. At the public East US $15/M list rate this is an approximate $0.75 ceiling, before any applicable free quota; it is not an account-level USD hard stop or a guarantee about the actual invoice. Azure usage and billing for Neural HD Flash/F0 must still be checked in the subscription. For each attempt, application logs record billable characters, cumulative reserved characters, estimated list cost, and the rate used. Success, retry, permanent failure and budget blocks log only job IDs/status and exception class; they never log text, credentials, or provider error messages. Inspect `kubectl logs deployment/maya-sawa -n default` for these warnings and correlate with the Azure usage page; the logs are cost estimates, not invoice data.

Repeat this rollout by testing that macro/stock and non-current-day daily jobs remain pending when daily auto-generation is enabled, reviewing the approved-only API callback and duplicate behavior, then deploying the feature flags and a positive character ceiling together. Trigger the normal authenticated proposal/review APIs with a source-verified, non-public test proposal; verify the resulting job, complete database audio row and Learn player. Do not call `process_one` or a targeted worker as a substitute for the API flow. Failed provider attempts are recorded by exception class and count against the monthly character ledger; transient errors retry up to the configured attempt limit, so attempted text is counted even if a retry is needed.

Tests: `poetry run python -m pytest tests/market/test_market_audio_worker.py tests/market/test_market_audio_deployment_secret.py tests/market/test_daily_maya_api.py tests/market/test_market_audio_db.py -q`. API-based production verification is still required after deployment.

1. 先固定分段不切壞數值、音訊必須有完整原文等測試，再做資料庫與唯讀 API；後端啟動時用既有市場資料庫 engine 初始化音訊表並註冊路由。
2. 前端只經同源 Astro server routes 讀公開清單及音訊串流，避免把後端內網位址暴露給瀏覽器；播放器使用 `preload=none`，不會自動下載或觸發 TTS 費用。
3. Azure key 由 Speech resource 取得後只存 Jenkins `vinskao` folder Secret text credential `AZURE_SPEECH_KEY`；Jenkins 綁定時不開 shell trace，以 stdin `--from-env-file=/dev/stdin` 建立 `azure-speech-credentials` Secret，deployment 只透過 SecretKeyRef 引用。禁止把值寫進原始碼、命令列參數、建置日誌或回報。Azure 網路 allowlist 僅保留 `140.245.44.81`。自動合成仍關閉；試音使用 OKE 節點上的單次請求，先核對 SKU 免費用量和費率，不以試音成功推定後續用量免費。
4. 新分析版/已審核每日精讀會排入持久化工作，worker 有重試與失敗上限，REST provider 可注入；自動 worker 預設關閉，且只允許取得 PostgreSQL leader lock 的 pod 啟動。單次試音先從 OKE 節點送短句至 regional TTS endpoint，確認 HTTP、音訊格式和完整解碼後再人工試聽；全文驗證還要比對 source digest，經 Learn 播放到 ended。2026-11-04 已以 34 個中文字取得 41,904-byte MP3，ffprobe 驗證 6.984 秒；按公開 USD $15/M list rate 的非免費估算約 $0.00051，實際是否從 F0 免費額度扣抵尚未核實。只有確認此 voice 的免費 entitlement、訂閱費率和能接受的月字數後，才評估設定自動化旗標及上限。若需 $1 美元硬上限，先以可核對的實際費率做原子美元帳本；字數 cap 不等於美元 cap。

## 2026-11-04 新版每日精讀重製

- 核准稿 `64bf7afc-3cf3-42c3-aaa6-a07cf055f713` 已發布，來源 520 字元。正式 `maya-sawa:272` 的 `prepare_spoken_transcript` 驗證通過，清理結果只合併空白、沒有改變口播文字；計費 516 字元。手動 worker 取得 PostgreSQL advisory lock，只 claim 此一筆並限制單次 ledger ceiling 為 1,466 字元（既有 950 + 本稿 516）。中途一次因手動驗證連線池只有一個連線而在 claim 前 timeout，job 仍為 pending/0 attempts、帳本不變；擴成兩個連線後只成功呼叫 Azure 一次。部署中的兩個 worker flags 仍為 false，環境月上限仍為 0。
- DB job 現為 `ready`、attempt 1，來源 digest 與核准稿一致；voice `zh-CN-Xiaoyu:DragonHDFlashLatestNeural`，`audio/mpeg`，606,960 bytes。`ffprobe` 為 101.160 秒，FFmpeg 完整解碼成功。本機音檔：[新版 520 字每日精讀 MP3](../../.local-evidence/azure-speech-daily-64bf7afc-520char-20261104.mp3)。公開音訊 GET 回 HTTP 200、`audio/mpeg`、606,960 bytes；Learn 清單將新版列在第一筆。
- Learn 頁原生播放器已開始播放，但兩度在約 40 秒及 65 秒附近停住；最後觀察為 `paused=true`、`ended=false`、`duration=null`、`readyState=4`。因此已證實音檔可完整解碼並可由公開路由播放，**尚未證實 Learn 播放器全程到結尾**。不要將此輪寫成完整播放器試聽成功。
- 若以 East US USD $15/M list rate 估算，這次 516 字約 $0.00774，累計保留 1,466 字約 $0.02199；非實際帳單與免費額度認定。HD Flash 的 F0 50 萬免費 entitlement 及本資源實際費率仍無帳戶用量/帳單佐證，自動合成繼續關閉。

官方核對（2026-11-03）：[HD Flash voice 清單與 API 適用性](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/high-definition-voices)、[Speech TTS REST endpoint 與 request 格式](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech)、[Azure Speech 價目](https://azure.microsoft.com/en-us/pricing/details/speech/)、[East US Azure Speech 零售費率 API](https://prices.azure.com/api/retail/prices?$filter=armRegionName%20eq%20%27eastus%27%20and%20contains(productName,%27Azure%20Speech%27)、[Private Endpoint 的 custom-domain 規則](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-private-link)。官方公開額度不會顯示本資源剩餘免費量；F0 是否免費涵蓋 HD Flash 仍需帳戶用量/帳單佐證。

## 2026-11-04 正式環境即時合成驗證

- Jenkins `vinskao/maya #268` 成功部署 commit `b026d59`，OKE `maya-sawa` rollout Ready 1/1，映像標籤 `268`。Jenkins folder credential `AZURE_SPEECH_KEY` 透過不開 shell trace 的 stdin env-file stage 建立 K8s Secret `azure-speech-credentials`；Deployment 以 SecretKeyRef 注入。
- Azure 網路設定當時為 `Selected networks`，IPv4 allowlist 唯一項目 `140.245.44.81`；OKE SSH node 即時出口檢查同 IP。單次測試透過 `ssh oke-node` 在已部署的 app pod 執行 Azure Speech REST provider，臨時僅對該 Python 程序覆寫 provider opt-in。文字為 34 字元，voice `zh-CN-Xiaoyu:DragonHDFlashLatestNeural`，REST 合成成功並回傳 `audio/mpeg`，取得 41,904 bytes；`ffprobe` 顯示 MP3、6.984 秒，大小 41,904 bytes。
- 試聽檔：[Azure Speech smoke sample](../../.local-evidence/azure-speech-smoke-20261104.mp3)。因瀏覽器阻擋 `file:` URL，agent 未在瀏覽器中播放；檔案可由使用者本機開啟試聽。
- 試音按 East US Neural/Neural HD Flash 公開 list rate USD $15/M 粗估 34 字元約 USD $0.00051（以成功處理文字字元估算）。Speech API 成功不會證明 HD Flash 享有 F0 50 萬字免費額度；該額度頁只列 Neural，無 HD Flash entitlement 的明確保證；正式使用前仍須以 Azure subscription usage/billing 核對此項。沒有啟用後台排程：`MARKET_AUDIO_AZURE_ENABLED=false`、`MARKET_AUDIO_AUTOGEN_ENABLED=false`、`MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT=0`。

## 2026-11-04 已核准每日精讀全文驗證

- 在既有核准的每日精讀記錄 `16d80368-5fdd-40f9-a7e5-5e69e3ad49eb` 上，只執行一次全文合成；來源 916 個計費字元。測試程序取得 PostgreSQL worker advisory lock、只 claim 此指定工作、限制本程序月字元 ceiling 為 1,000，並以原子預留涵蓋短句 34 字及全文 916 字，合計 950/1,000；沒有啟動或修改部署中的 worker/autogen flags，也未處理另一筆 pending 工作。
- DB 音訊記錄來源雜湊及 916 字原文一致，voice 為 `zh-CN-Xiaoyu:DragonHDFlashLatestNeural`，MIME `audio/mpeg`，大小 1,129,968 bytes。`ffprobe` 顯示 188.328 秒，FFmpeg 完整解碼成功。本機副本：[核准每日精讀全文 MP3（916 字）](../../.local-evidence/azure-speech-approved-daily-916char-20261104.mp3)。按 USD $15/M list rate 粗估 916 字約 $0.01374、含短句總計 950 字約 $0.01425；不代表實際帳單或免費 entitlement，HD Flash 不可宣稱享有 F0 50 萬免費額度。
- `/api/market/daily-maya` 的最新 `items[0]` 為同一 ID、916 字且 approved；首頁實作也呈現 `items[0]`，確認全文對應目前首頁最新精讀。Learn 播放器以使用者介面實際播放到結尾：`currentTime=188.304`、`duration=188.304`、`ended=true`、`readyState=4`。公開音訊 GET 回 HTTP 200、`audio/mpeg`、1,129,968 bytes。
- Learn 曾列出文章但公開音訊 proxy 因 UUID 驗證過窄而回 404。已先新增會重現錯誤的 frontend 測試（紅），再修正 route 僅對 daily 接受格式正確 UUID；`tests/market/dailyMayaRoutes.test.ts` 3/3 通過，commit `65ca043` 部署至 frontend image `461`，rollout Ready 1/1。這是每日精讀的公開音訊 proxy 修正；不會啟動音訊自動合成。
- 確認正式 deployment `MARKET_AUDIO_AZURE_ENABLED=false`、`MARKET_AUDIO_AUTOGEN_ENABLED=false`、`MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT=0`。自動化尚未啟用；HD Flash 是否適用 F0 50 萬免費額度及實際發票費率仍未獲帳戶用量/帳單佐證。未確認 entitlement、帳單率及經授權的正數月字元 cap 前，不應啟用排程；若需要美元硬上限，需先實作按核實費率計帳的原子美元預留，而非把字元 cap 當美元上限。

## 2026-11-04 新核准每日精讀音檔

- 公開 `GET /market/daily-maya` 的最新核准稿 `de296397-93e6-4d6f-9697-2185d199b930`，前半討論淨流動性與估值傳導，後半討論聯發科 AI 專案出貨及毛利驗證。公開稿與音訊工作列來源 SHA-256 完全相同：`2adbc3255a8fc9fc840bd4d861c236167cffd18b4e833927923af202f9cdc5e4`；原文 595 字元，口播整理後 591 計費字元。
- 手動程序取得 PostgreSQL worker advisory lock，確認工作是 `pending`、0 次嘗試且沒有音檔後，只 claim 此 UUID/revision 1。一次性 ledger ceiling 為 2,057 字元（既有 1,466 + 本稿 591）；完成後帳本為 2,057。工作為 `ready`、attempt 1，沒有重試或處理其他工作。Azure opt-in 只在手動程序內暫時覆寫；正式環境 flags 維持 false/false、月 cap 0。
- DB 保存 `audio/mpeg`、719,136 bytes。公開音訊 proxy GET 為 HTTP 200、同 MIME 與大小；下載檔 `ffprobe` 為 119.856 秒，FFmpeg 全檔解碼成功。Learn 原生播放器實際播到結尾，`currentTime=119.832`、`duration=119.832`、`ended=true`、`readyState=4`、無播放錯誤。
- 按 East US Neural HD Flash 公開 USD $15/M list rate 估算，591 計費字元約 USD $0.00887；這不是實際帳單費率或免費額度證明。HD Flash 是否適用 F0 免費額度與本資源實際帳單仍未核實，不承諾免費。

## 2026-11-08 手機顯示「現場直播」與播放器影片停住

原因：前端音訊代理把後端串流原樣轉出，沒有 `Content-Length`，`Range` 請求也回 200 整檔，手機瀏覽器因此視為直播，無法顯示長度或拖曳。修正：代理先取完整音檔，回傳固定 `Content-Length`、`Accept-Ranges: bytes`，並支援 `Range`（206／416）。測試 `tests/market/dailyMayaRoutes.test.ts`。另外播放器影片加看門狗：語音播放中影片停滯約 2 秒就從頭重播（`tests/learn/marketAudioPlayback.test.ts`）。Learn 總覽頁影片改為 walking.mp4 → hiking.mp4 接續播放並淡入淡出、重複（`tests/learn/catalogVideo.test.ts`）；`hiking.mp4` 須放在 `https://tymultiverse.cc/images/people/hiking.mp4`，缺檔時自動只循環 walking.mp4。

## 2026-11-16 月字元上限調到 100,000

`MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT` 由 50,000 改為 100,000（`k8s/deployment.yaml`）。原因：精讀稿從約 1,400 字增長到約 2,000 字，每天一篇，12 月（31 天）約需 62,000，原上限約在 12/25 用完。帳本月份以 UTC 切（每月 1 日台北 08:00 歸零），預留含重試與失敗的工作。上限只是自己設的保護線，不是 Azure 的帳單上限；Azure 免費額度（官方價格頁：Neural 每月 0.5 百萬字元）是否涵蓋 HD Flash 未證實。

## 2026-11-16 旁白語氣（生氣／快樂／一般）

每日精讀的旁白語氣由**前一個交易日加權指數的漲跌幅**決定，純規則、不經 AI：

```mermaid
flowchart LR
  A[Yahoo ^TWII 日線] --> B[前一個已收盤交易日 vs 再前一日 漲跌幅]
  B -->|≤ -2%| C[angry 生氣]
  B -->|≥ +2%| D[cheerful 快樂]
  B -->|其餘或取不到| E[normal 一般]
  C --> F[SSML mstts:express-as style styledegree=1.5]
  D --> F
  E --> G[原本的 SSML 不變]
  F --> H[Azure Speech 合成 -> 資料庫]
  G --> H
```

- 判斷在 `services/voice_tone.py`（`tone_for_change`），worker 合成每日精讀前呼叫 `current_tone()`，把語氣傳給 `AzureSpeechRestProvider.synthesize(style=...)`。個股與總經語音不套用。
- Azure 做法（依官方 SSML 文件）：`<speak>` 宣告 `xmlns:mstts="https://www.w3.org/2001/mstts"`，文字用 `<mstts:express-as style="angry" styledegree="1.5">` 包住；風格值不合法時 Azure 會整段忽略並回到一般語氣，所以程式只接受 `angry`、`cheerful` 兩個值。Azure 聲音清單 API 顯示 `zh-CN-XiaoyiNeural`（Uiobbeci）與 `zh-CN-Xiaoqi:DragonHDFlashLatestNeural`（Maya）都支援這兩個風格；HD 聲音的文件備註風格在英文內容才有保證，Maya 的中文效果以試聽為準（試聽時 Maya 的 angry 與一般版長度、音量幾乎相同）。
- **只套用在新合成的集數**：已存的語音不重做；取不到指數時一律用一般語氣，不讓語音失敗。選用的語氣會記在日誌（`Market audio tone ...`），不改 `voice` 欄位（YouTube 影片的主播對應依賴它）。
- 費用：風格標籤不計字元；2026-11-16 查 Azure 成本管理，11 月累計成本 NT$0.00，資源為 F0（`ty-multiverse-speech-f0`，訂閱 Azure subscription）。
- 開發方法：先測規則門檻、SSML 內容與 worker 傳參，再接上 Azure；`poetry run python -m pytest tests/market/test_voice_tone.py -q`。

## 2026-11-16 失敗通知

語音工作結果為 `failed`（口播稿檢查或合成失敗）或 `budget_blocked`（月字元上限用完）時發 Telegram「每日精讀語音沒有產生」。重試中的工作（`retry`）不通知。YouTube 上傳失敗另有通知，見 `YOUTUBE_DAILY.md`。


## 主播陳子晴（2026-12-08）

- 陳子晴（id `chin`）接手原本 Maya 的中文日（一、三、五），用原 Maya 的中文聲音 `zh-CN-Xiaoqi:DragonHDFlashLatestNeural`；`Xiaoqi` 這個 voice 現在代表陳子晴。
- Maya 只念日文版：陳子晴的日子另產一集 `daily-ja`，由 Maya 以 `ja-JP-NanamiNeural` 開場「キャスターのMayaです」。Uiobbeci 與 Duo 日沒有日文版。
- YouTube 與 Learn 頁播 `reporter陳子晴.mp4`；檔案還不存在時，YouTube 改用 logo（`podcast-cover.jpg`）靜態畫面，Learn 頁顯示 `reporter陳子晴.png`。影片做好後用 push-people 上傳成 `reporter陳子晴.mp4` 即自動生效（已上傳的 logo 版影片不會重傳）。

- **雙人日（2026-12-08 使用者決定）**：Maya 的段落用日文。雙人日 = Uiobbeci 念中文版，Maya 另念一集日文版（`daily-ja`，Nanami）；設定是 json `duo.japaneseSpeaker: maya`、`mayaStatus: japanese`。

## 主播語助詞（2026-12-08）

```mermaid
flowchart LR
  A["撰稿 routine 寫原始逐字稿"] --> B["審核核准"]
  B --> C["語音 worker 取件"]
  C --> D["日文版：Gemini 翻譯乾淨原稿（Maya 口吻）"]
  C --> E["讀 people.personality（PeopleSystem sheet 同步）＋ speechStyle"]
  E --> F["Gemini 只插入語助詞"]
  F --> G{"原稿每字保留、順序不變、增幅≤25%、可朗讀？"}
  G -- 是 --> H["Azure 合成"]
  G -- 否 --> I["用原稿合成"]
```

- 程式：`services/daily_maya_tone.py`、`main._presenter_tone`、worker 的 `presenter_tone`。
- 原稿存在資料庫與閱讀版都不變；語助詞只進語音。撰稿與審核不要自己加。
- 新增主播：在 `config/market-presenters.json` 寫 `speechStyle`；性格以 sheet 為準。

## 三人版（星期三，2026-12-08）

星期三由 `trio` 主持：Maya 先用日文自我介紹並介紹左右兩位主播（左 陳子晴、右 Uiobbeci），說明接下來用中文解說，接著兩位主播輪流唸中文稿。

```mermaid
flowchart TD
  A["核准的中文稿"] --> B["split_turns：每段約 300 字以上，陳子晴、Uiobbeci 輪流"]
  B --> C["每段各自跑主播語助詞（各自的性格）"]
  D0["人物設定表讀 Maya 個性 + speechStyleJa"] --> D["Gemini 寫 Maya 日文開場（缺名字或失敗就用固定句）"]
  D --> E["逐段合成：開場用日文聲音，其餘用各自的中文聲音"]
  C --> E
  E --> F["ffmpeg 接成一支 MP3"]
  E --> G["依 48 kbps 算每段起點 → voice = trio:maya@0,chin@7.4,..."]
  F --> H["存 maya_sawa_market_audio"]
  G --> H
  H --> I["Learn 頁依播放秒數切換說話者影片"]
```

- 影片：`reporterTrioMaya.mp4`、`reporterTrio陳子晴.mp4`／`reporterTrio陳子晴2.mp4`（陳子晴每輪交替）、`reporterTrioUiobbeci.mp4`，封面 `reporterTrio.png`。設定在 `config/market-presenters.json` 的 `trio`。
- 時間軸放在 `voice` 欄，不另加欄位；前端 `src/scripts/learn/trioPlayback.ts` 解析。
- 三個人的個性都會讀：Maya 用在開場，陳子晴與 Uiobbeci 用在各自段落的語助詞。
- 中文主播第一次輪到時先自我介紹（2026-12-09 使用者回報聽不到）：第一位「早安，我是主播陳子晴。」，第二位「我是主播Uiobbeci。」，之後的輪次不重複。問候在語氣改寫之後由程式加，不靠 AI 稿。
- 日文聲音唸中文名會用日文漢字音（陳子晴聽不懂），所以 Maya 的日文開場用 `nameJa` 片假名（陳子晴 = `チェン・ズーチン`，接近中文發音）；預設開場和 Gemini 開場都用 `japanese_spoken_name()`。新增中文名主播要一起補 `nameJa`。
- 星期三只有三人版，不再另出 Maya 日文完整版或其他版本（`trio.japaneseSpeaker: null`）。舊的星期三集數不回頭處理。
- YouTube 影片尚未依說話者切換。
- 開發方法：`tests/test_daily_maya_trio.py`（分段、時間軸、worker 整合）、前端 `tests/learn/trioPlayback.test.ts`。

## 誰的內容就誰說（2026-12-24，取代星期排班）

三位研究員各管一個領域，每一段由負責的人唸，所以一集可能是一人、兩人或三人。12/23 以前的集數維持原樣。

| 研究員 | 領域 | 中文聲音 |
|---|---|---|
| Maya | 由上而下：大盤、期貨、槓桿、情緒、部位與風險（基金經理人） | `zh-CN-XiaomoNeural`，嚴肅、低一成、慢 8%（2026-12-27 使用者試聽後選定） |
| 陳子晴 | 總經：利率、通膨、就業、央行、流動性、信用、匯率 | `zh-CN-Xiaoqi:DragonHDFlashLatestNeural` |
| Uiobbeci | 產業與公司：資本支出、供應鏈、營收、毛利、存貨、法說 | `zh-CN-XiaoyiNeural` |

```mermaid
flowchart TD
  A[核准的 content，一段一個領域] --> B{稿件附 speakers？}
  B -- 有 --> D[照撰稿者指定]
  B -- 沒有 --> C[依段落用詞分派<br/>daily_maya_cast.infer_speakers]
  C --> D
  D --> E[相鄰同一人合併成一輪<br/>各自加語助詞、第一次開口報名字與領域]
  E --> F[逐輪合成、接成一支 MP3]
  F --> G{幾個人}
  G -- 一人 --> H[voice＝這位研究員的聲音]
  G -- 兩人 --> I["cast:chin@0.0,uiobbeci@70.2"]
  G -- 三人 --> J["trio:maya@0.0,chin@…"]
  H & I & J --> K[Learn 頁與 YouTube 依秒數切到說話的人]
```

- 分工寫在 `config/market-presenters.json` 的 `role`、`covers`、`leavesToOthers`；起始日 `contentOwnersFrom`；影片組合 `castClips`（三人同框、Maya＋Uiobbeci 同框，其他組合切到各自的單人片）。
- 開頭與結尾段把各領域收在一起，屬於 Maya；但當天沒有大盤或部位的內容時，交給相鄰段落的人，Maya 不出場。
- Maya 改講中文，所以新集數不再另出日文版。日文程式與舊日文集數保留。
- 盤前重點（Telegram 語音）屬於大盤，由 Maya 唸。
- YouTube：`build_turns` 先把每支短片做成正播加反播、同一畫面規格，再依秒數接起來直接封裝，不必整集重新編碼。

### 開發方法

- 先寫測試：`tests/test_daily_maya_cast.py`（分派、人數、每個字都要唸到、真的用 ffmpeg 檢查第幾秒換人）。
- 清稿 `prepare_spoken_transcript` 會合併段落，所以一定先分段再清稿。
- 改分派用詞後，拿 `/market/daily-maya` 最近十幾篇真稿看每段分給誰，再決定要不要留。
- 換聲音：改 json 的 `voice`，舊的移到 `formerVoices`（舊集數才認得是誰），固定的語氣、音高、語速寫在 `delivery`；前端 `presenterSchedule.ts` 的 `MAYA_VOICES` 同一次改。
- 有 `delivery` 的人不受大盤漲跌語氣影響：Maya 冷靜嚴肅，大漲大跌都一樣。
- 先錄 3 秒試聽給使用者選，選定才換；台灣口音只有 `zh-TW-HsiaoChenNeural`、`zh-TW-HsiaoYuNeural` 和曉臻新版，都沒有「嚴肅」這類語氣。

## 開場把 Maya 唸成「馬」（2026-12-28）

原因：中文聲音處理英文名不穩，「Maya」放在句尾時第二個音會被吞掉（12/25 到 12/28 四集都有，換聲音前後都一樣）。做法：`azure_speech_rest.pin_pronunciation` 送出前把 Maya 換成「瑪雅」，只影響語音，文字稿不變。開發方法：把成品用本機 faster-whisper 轉回文字，和 `spoken_text` 轉成拼音逐音比對，找出缺的音；再用同一個聲音合成前後兩版確認。比對結果只有名字每集都缺；數字與內容都有唸到。

## 七個人都出聲（2026-12-28 決定，2026-12-29 那集開始）

助理說明查到的研究，所屬研究員接著統整，Maya 開場和收尾。

```mermaid
flowchart LR
  M1[Maya 開場] --> K[Kagura 台灣總經] & H[Shuan 美國總經] --> C[陳子晴 統整]
  C --> Y[Yui 美國產業] & D[Doire 台灣產業] --> U[Uiobbeci 統整] --> M2[Maya 結語]
```

- 伺服器收稿時檢查（`daily_maya_cast.team_problem`）：每集至少一位助理，助理說完後面一定有所屬研究員的一段；當天沒有新內容的助理不必出場。
- **用到誰的技能，那個人就要出來講**（使用者 2026-12-29，`daily_maya_cast.skill_problem`）：稿子提到只屬於某位助理的內容（用詞表 `_SKILLS`），卻沒有一段由那位助理說明，就退回並指名是哪一句。不要求七人到齊。起因：第一集把雲端業者資本支出放在陳子晴的段落，Yui 沒有出場。用詞表用之前十四集校準；改用詞先補 `tests/test_daily_maya_cast.py` 的例子。
- 聲音（使用者 2026-12-28 選定，都要像 20–30 歲、語氣偏兇）：Kagura 曉辰、Shuan 曉柔、Yui 曉涵、Doire 曉雨（用內建的 `angry` 語氣）。成熟型聲音再調低、放慢會顯老，所以改用年輕聲音、快一點、大聲一點。音高、語速、音量在 `market-presenters.json` 的 `delivery`。七個聲音不可重複，因為語氣是依聲音查的（`tests/test_seven_voices.py`）。換聲音後要量聲紋，不只看名稱：同一人念兩句的相似度要明顯高於任何另外六人。
- 英文名一律換成中文字才送去唸（`azure_speech_rest.SPOKEN_NAMES`），文字稿不變。
- 潤稿用的個性：助理只用設定檔的版本，不讀人物表（表裡是私人的角色描寫）。
- 畫面（2026-12-28 使用者決定）：棚內三位用同框影片（`reporterTrio…`），輪到助理就切到棚外的單人影片，說完切回棚內；沒有助理的舊集數照原本的組合。
- 取景（2026-12-28 影片到齊）：助理的影片是直式全身（480×832），訪客只看第 116–416 列，也就是頭到腰，仍不超過上半部。YouTube 是 `youtube_daily.OUTSIDE_VIEW`，Learn 是 `learn.css` 的 `[data-outside]`，兩邊數字要一起改。頭要落在這個範圍內，新影片先對過再上傳。
- 不露腹部（使用者 2026-12-29）：YouTube 一律等於沒有完整權限的人看到的畫面。衣服露出腹部的人要拉近，範圍寫在 `market-presenters.json` 的 `publicRows`（Doire 120–324、Kagura 186–382；下緣要落在上衣中間，切在領口會看起來像沒穿），YouTube 由 `youtube_daily.clip_view` 換算，Learn 在 `learn.css` 的 `[data-speaker]`，兩邊數字相同。新影片每一格都要看過；加了 `publicRows` 的人出現的集數版本會變，最新三集自動重傳，舊影片由使用者在 Studio 刪。
- Shuan、Doire 各有兩支（檔名加 `2`），登記在 `castClips.solo` 與前端 `trioPlayback.ts` 的 `SOLO`。
- 影片：`reporter{名字}.mp4` 上傳後自動改用。還沒有影片時，輪到助理就顯示只有頭部的圖（前端 `public/assets/reporter-<id>.webp`），Learn 頁和 YouTube 一樣。
- 邀請函仍只列三位講者，助理的段落算在所屬研究員名下。
- 開發方法：先改 `market-presenters.json`，再改 `routines/guides/daily-reading.md` 第 4 節；測試在 `tests/test_daily_maya_cast.py`。前端名單在 `trioPlayback.ts`、`dailyReading.ts`、`researchers.json`。
