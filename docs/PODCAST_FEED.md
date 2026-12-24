# Podcast RSS：每日市場精讀 → Spotify（2026-11-09）

Spotify **沒有**可以上傳或發佈單集的公開 API：Web API 的 Podcast 端點只能搜尋、追蹤與讀取，Spotify 開發者支援也回覆沒有開放第三方上傳的計畫。所以不是「上傳」，而是**我們公開一份 RSS feed，Spotify 訂閱一次後自己輪詢**；每天核准的精讀與語音完成後，新單集就自動出現在 feed 裡。

Feed：`https://tymultiverse.cc/podcast.xml`（前端路由代理後端 `GET /market/podcast.xml`）。

**Spotify 節目（2026-11-09 提交）：** https://open.spotify.com/show/6c674Xq9as5ugqva8aqimV 。在 Spotify for Creators 以「尋找現有節目 → Somewhere else → 貼上 RSS」提交，驗證碼寄到 feed 的擁有者信箱 `postmaster@tymultiverse.cc`（經自有郵件閘道轉寄到 Gmail）。製作地點 Taiwan、語言 Chinese、代管「其他」、類別 Business & Technology。子類別選的是 Investing／Economics／Finance，但送出瞬間頁面顯示成 Investing／Economics／**Technology**，最後存了哪一組要在 Spotify for Creators 的節目設定確認。上架需要數小時。

```mermaid
flowchart LR
    A[ChatGPT 08:30 草稿<br/>含 title + sources] --> P[(提案 pending)]
    P --> R[Claude 09:00 審核<br/>核對標題與來源]
    R -->|approved| Q[每日語音工作]
    Q --> J[Gemini 從核准中文稿翻譯日文稿與標題]
    Q --> V[依既有星期排班選主播]
    J --> T[Azure 分別合成中文與日文]
    V --> T
    T --> D[(兩份 MP3 同交易寫入)]
    D --> F["GET /market/podcast.xml<br/>只列已核准且有音檔的單集"]
    F --> X["前端 /podcast.xml（快取 5 分鐘）"]
    X -.Spotify 輪詢.-> S[Spotify for Creators<br/>訂閱一次 feed]
    D --> L[Learn 清單<br/>顯示單集標題]
    D --> E["中文 daily 與日文 daily-ja 音訊代理<br/>Content-Length + Range"]
    E -.enclosure.-> S
```

## 每集內容

| RSS 欄位 | 來源 |
|---|---|
| `title` | 提案的 `title`（草稿排程產生、審核排程核對）；舊稿沒有標題時用「每日市場精讀｜YYYY/MM/DD」 |
| `description`（show notes） | 逐字稿全文 + 回饋連結（日文集數不放，見 [FEEDBACK.md](FEEDBACK.md)）+ 「來源」清單 + 免責聲明；來源由內部引用轉成可讀文字，例如 `stock:2330:2` → 「TY Multiverse 個股分析 台積電（2330）（第 2 版）」、`macro-node:CREDIT-SPREADS:5` → 「TY Multiverse 總經分析：公司債信用利差（第 5 版）」。公司名先取產業分組的標的表，再用個股研究紀錄補（`services/company_names.py`，去掉名稱裡的代號與括號說明），都沒有才只寫代號；總經名稱在 `config/macro-node-names.json`，前端 `macroLogicGraph.json` 新增或改名節點時要一起更新，沒列到的節點只寫「總經分析」，HTTPS 網址原樣列出 |
| `enclosure` | `https://tymultiverse.cc/api/market/audio/daily/{id}/{revision}`，`length` 為 MP3 位元組數，`type=audio/mpeg` |
| `guid` | 提案 id（`isPermaLink=false`），不會因重製音檔而變 |
| `pubDate` | 音檔建立時間 |

新增的雙語單集共用同一提案、來源、發布時間與 RSS 頻道。中文保留原 GUID；日文 GUID 加上 `:ja`，標題以「【日本語】」開頭，使用 `dc:language=ja-JP`，音檔網址為 `/api/market/audio/daily-ja/{id}/{revision}`。日文說明使用同一份配音譯稿與原稿來源。歷史中文集數維持原網址與 GUID。

頻道資訊在 `config/podcast.json`（名稱「Birch Investments 每日市場精讀」、語言 `zh-tw`、分類 Business > Investing、`explicit=false`、擁有者 Email）。**擁有者 Email 會公開寫在 feed 裡**，Spotify 驗證碼也寄到這個信箱，所以用網站信箱，不用個人 Gmail。封面 `ty-multiverse-frontend/public/podcast-cover.jpg`（3000x3000）。

## 標題規則

`POST /market/daily-maya/proposals` 的 `title`：選填（過渡期，讓還沒更新提示的排程不會壞），純文字、單行、1–120 字，不含 `#*`<>[]` 或換行；缺少時補日期預設標題。草稿與審核提示都要求標題，**確認排程提示已更新並穩定後，再把它改成必填**。

## 開發方法

1. 先查實：Spotify 無上傳 API，改走 RSS 輪詢。同類串接（Apple Podcasts、YouTube Music）同樣是提交一次 RSS。
2. 先寫測試再實作（紅 -> 綠）：標題欄位與舊表格就地升級、標題規則、RSS 必要欄位與跳脫、來源可讀化、只列「已核准且有音檔」的單集、路由不把錯誤頁當成 feed。
3. 舊資料庫表以 `ALTER TABLE ... ADD COLUMN` 就地升級（`create_all` 不會改既有表），舊稿標題為 `NULL`，輸出時才補預設標題。
4. 公開資訊要使用者確認：頻道名稱、擁有者 Email（會公開）、封面、簡介與免責聲明。
5. 部署後驗證順序：`/podcast.xml` 回 200 與 `application/rss+xml` -> 用 RSS 驗證工具檢查 -> 單集音檔 `Content-Length` 與 `Range` 正常 -> 才到 Spotify for Creators 提交 feed（需要使用者本人登入、接受條款、貼上寄到擁有者信箱的 8 位驗證碼）。
6. 之後每集不需要任何動作；若 Spotify 沒出現新單集，先看 feed 是否列出該集（核准 + 音檔完成），再看 Spotify for Creators 的 feed 狀態。
7. 雙語由 `MARKET_AUDIO_JAPANESE_ENABLED` 控制，使用現有 `GEMINI_API_KEY` 和 Azure Speech Secret。譯稿檢查通過後，在同一工作內預留雙語字元，跟盤前語音共用每月 200,000 字元上限。**只有 Maya 的日子（週一、三、五）產日文版**，用 `ja-JP-NanamiNeural`；Uiobbeci 與 Duo 的日子只有中文（2026-12-08 使用者決定）。
8. 先部署前端 `daily-ja` 音檔代理，再讓後端產生雙語。兩份 TTS 成功後在同一筆資料庫交易寫入，單邊失敗依現有重試和失敗通知處理。下一份正式核准稿產生後，驗證 RSS 同時列出兩個 GUID、相同 `pubDate`，兩條 enclosure 可下載且支援 Range。

## 測試

後端：`poetry run python -m pytest tests/market/test_daily_maya_title.py tests/market/test_podcast_feed.py tests/market/test_podcast_api.py -q`。前端：`tests/market/podcastFeedRoute.test.ts`、`tests/learn/marketAudioPresentation.test.ts`。

雙語回歸測試包括 `tests/market/test_daily_maya_japanese.py`、`test_market_audio_worker.py`、`test_market_audio_azure.py` 和前端 `tests/market/dailyMayaRoutes.test.ts`。替身供應者覆蓋譯稿拒絕、失敗重試、兩份音檔同時可見、日文 SSML 與位元組範圍。

## 已知缺口

- Spotify 輪詢頻率、單集出現的延遲，官方說明沒有寫明；實際以第一次提交後的觀察為準。
- AI 合成語音在 Spotify 的標示規範沒有逐條核對；簡介與封面已註明「AI 合成語音」。
- 首頁每日精讀區塊與 Learn 清單都已顯示單集標題（首頁沒有標題或只有日期預設標題時不重複顯示）。
- 音檔代理一次把整個 MP3 讀進記憶體再回傳；一天一檔約 1 MB 沒問題，單集變長或變多時要改成串流。

- **雙人日（2026-12-08 使用者決定）**：Maya 的段落用日文。雙人日 = Uiobbeci 念中文版，Maya 另念一集日文版（`daily-ja`，Nanami）；設定是 json `duo.japaneseSpeaker: maya`、`mayaStatus: japanese`。

## 分工（2026-12-24）

2026-12-24 起，每段由負責該領域的研究員以中文唸，新集數不再另出日文版。圖與開發方法見 `MARKET_AUDIO.md`「誰的內容就誰說」。
